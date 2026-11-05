package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.graphics.BitmapFactory
import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Base64
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.lang.reflect.InvocationTargetException
import java.lang.reflect.Method
import java.lang.reflect.Modifier
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.ceil

/** Test APK only: real bundled WebView and original Python tools in an explicitly synthetic install. */
class ChartRendererInstrumentation : Instrumentation() {
    private var arguments = Bundle()
    private val completed = AtomicBoolean(false)
    private val report = JSONObject().put("passed", false).put("test_only", true)
        .put("scope", "synthetic_offline_chart_native_and_original_tool_chain")
        .put("model_calls", 0).put("network_calls", 0).put("gallery_writes", 0)
    private val checks = JSONArray()
    private var output: File? = null
    private var port: MobileDeviceReadPort? = null
    @Volatile private var phase = "created"

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        this.arguments = arguments ?: Bundle()
        start()
    }

    override fun onStart() {
        val watchdog = Executors.newSingleThreadScheduledExecutor { task ->
            Thread(task, "chart-fixture-watchdog").apply { isDaemon = true }
        }
        watchdog.schedule({
            runCatching { port?.let(::closeNative) }
            complete(false, "chart_fixture.timeout")
        }, 360, TimeUnit.SECONDS)
        var passed = false
        var failure: String? = null
        try {
            check(arguments.keySet() == setOf("synthetic_install") && arguments.getString("synthetic_install") == "true") {
                "chart_fixture.requires_explicit_synthetic_install"
            }
            check(Looper.myLooper() != Looper.getMainLooper())
            val run = UUID.randomUUID().toString()
            output = File(requireNotNull(targetContext.getExternalFilesDir(null)), "chart-validation/$run").canonicalFile
                .apply { check(mkdirs()) }
            val root = File(targetContext.filesDir, "chart-validation/$run/runtime").canonicalFile
            check(root.toPath().startsWith(targetContext.filesDir.canonicalFile.toPath()) && !root.exists() && root.mkdirs())
            val session = AtomicReference("chart-fixture-$run")
            val active = AtomicBoolean(true)
            val native = MobileDeviceReadPort(targetContext, authenticated = { active.get() }, identitySession = { session.get() })
            port = native
            report.put("native_internal_abi", JSONObject().put("port_class", native.javaClass.name)
                .put("bind_method", nativeBindingMethod(native).name)
                .put("invalidate_method", targetInternalMethod(native, "invalidate", java.lang.Void.TYPE).name)
                .put("close_method", targetInternalMethod(native, "close", java.lang.Void.TYPE).name))
            runOnMainSync { bindNative(native, root, session.get(), 1) }
            val info = targetContext.packageManager.getPackageInfo(targetContext.packageName, 0)
            report.put("target_version", info.versionName).put("target_version_code", info.longVersionCode)
                .put("evidence_directory", output!!.path).put("private_fixture_root", root.path)
                .put("checks", checks).put("display_density", targetContext.resources.displayMetrics.density)
                .put("font_scale", targetContext.resources.configuration.fontScale)
                .put("boundaries", JSONArray(listOf(
                    "No real identity, model request, user conversation, network, shared-file picker or gallery operation",
                    "Native PNGs are generated in memory; test-only evidence copies remain in this synthetic install",
                    "Pixel checks detect blank transport, not chart semantic accuracy or visual approval",
                    "The Python probe must generate references without delivery, then explicitly send through existing attachment admission"
                )))
            phase = "native_private_library_initialization"
            awaitPrivateLibraries(native, root, session.get())
            phase = "raster_mapping_numeric_contract"
            verifyRasterMapping()
            phase = "all_fourteen_native_renderers"
            val fixtures = context.assets.list("charts/examples")!!.filter { it.endsWith(".json") }
                .associateBy { it.removeSuffix(".json") }
            check(fixtures.keys == MobileChartRenderer.TYPES) { "chart_fixture.type_inventory_mismatch" }
            val rendered = JSONArray()
            val renderCases = JSONArray()
            var renderFailures = 0
            report.put("rendered", rendered).put("render_cases", renderCases)
            for (type in MobileChartRenderer.TYPES) {
                phase = "render_$type"
                val before = root.listFiles()?.map { it.name }?.sorted().orEmpty()
                val started = SystemClock.elapsedRealtime()
                val result = JSONObject().put("type", type)
                var acceptedGeometry: JSONObject? = null
                try {
                    val registration = context.assets.open("charts/examples/${fixtures.getValue(type)}").bufferedReader().use { it.readText() }
                    val answer = JSONObject(native.chartRenderJson(session.get(), 1, registration))
                    if (!answer.optBoolean("ok")) {
                        result.put("native_failure", answer)
                        if (!report.has("native_failure")) report.put("native_failure", answer)
                        error("chart_fixture.$type:${answer.optString("error_code")}")
                    }
                    val geometry = nativeGeometry(native)
                    acceptedGeometry = geometry
                    check(geometry.getString("stage") == "capture" && geometry.getString("guard") == "accepted") {
                        "chart_fixture.$type:accepted_geometry_missing"
                    }
                    val data = answer.getJSONObject("data")
                    val bytes = Base64.decode(data.getString("content_base64"), Base64.NO_WRAP)
                    check(data.getString("mime_type") == "image/png" && bytes.size in 1..MobileChartRenderer.MAX_PNG_BYTES &&
                        data.getInt("size_bytes") == bytes.size && digest(bytes) == data.getString("sha256")) {
                        "chart_fixture.$type:png_metadata_mismatch"
                    }
                    val bitmap = requireNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size))
                    val pixels = JSONObject()
                    try {
                        check(bitmap.width == data.getInt("width") && bitmap.height == data.getInt("height") &&
                            bitmap.width in 1..MobileChartRenderer.MAX_WIDTH && bitmap.height in 1..MobileChartRenderer.MAX_HEIGHT &&
                            bitmap.width.toLong() * bitmap.height <= MobileChartRenderer.MAX_PIXELS)
                        var ink = 0
                        var lowerInk = 0
                        val colors = mutableSetOf<Int>()
                        val stepX = maxOf(1, bitmap.width / 240)
                        val stepY = maxOf(1, bitmap.height / 240)
                        for (y in 0 until bitmap.height step stepY) for (x in 0 until bitmap.width step stepX) {
                            val pixel = bitmap.getPixel(x, y)
                            if (Color.alpha(pixel) > 200 && minOf(Color.red(pixel), Color.green(pixel), Color.blue(pixel)) < 215) {
                                ink++
                                if (y > bitmap.height / 3) lowerInk++
                            }
                            colors.add(pixel and 0x00f0f0f0)
                        }
                        check(ink > 100 && lowerInk > 50 && colors.size >= 4) { "chart_fixture.$type:blank_capture" }
                        pixels.put("sampled_ink", ink).put("sampled_lower_ink", lowerInk).put("quantized_colors", colors.size)
                    } finally { bitmap.recycle() }
                    val after = root.listFiles()?.map { it.name }?.sorted().orEmpty()
                    if (after != before) report.put("native_file_mutation", JSONObject().put("type", type)
                        .put("before", JSONArray(before)).put("after", JSONArray(after)))
                    check(after == before) { "chart_fixture.native_wrote_fixture_files" }
                    File(output, "$type.png").writeBytes(bytes)
                    rendered.put(JSONObject().put("type", type).put("width", data.getInt("width"))
                        .put("height", data.getInt("height")).put("size_bytes", bytes.size).put("sha256", data.getString("sha256"))
                        .put("elapsed_ms", SystemClock.elapsedRealtime() - started).put("pixel_check", pixels).put("geometry", geometry))
                    result.put("passed", true)
                } catch (error: Throwable) {
                    renderFailures++
                    result.put("passed", false).put("error_type", error.javaClass.simpleName)
                        .put("error", error.message.orEmpty().take(400))
                    acceptedGeometry?.let { result.put("geometry", it) }
                    val after = root.listFiles()?.map { it.name }?.sorted().orEmpty()
                    if (after != before) result.put("file_mutation", JSONObject()
                        .put("before", JSONArray(before)).put("after", JSONArray(after)))
                } finally {
                    result.put("elapsed_ms", SystemClock.elapsedRealtime() - started)
                    renderCases.put(result)
                }
            }
            phase = "independent_render_summary"
            report.put("render_failed_count", renderFailures)
            check(renderCases.length() == MobileChartRenderer.TYPES.size && renderFailures == 0) {
                "chart_fixture.independent_render_cases_failed:$renderFailures"
            }
            checks.put("all_fourteen_real_webview_png_metadata_geometry_and_nonblank")
            val sample = context.assets.open("charts/examples/bar.json").bufferedReader().use { it.readText() }
            phase = "native_refusals_and_lifecycle"
            verifyRefusals(native, root, session.get(), sample)
            phase = "original_python_tool_protocol_and_attachment_chain"
            if (!Python.isStarted()) Python.start(AndroidPlatform(targetContext))
            val python = Python.getInstance()
            val namespace = python.getModule("builtins").callAttr("dict")
            val code = context.assets.open("chart_protocol_probe.py").bufferedReader().use { it.readText() }
            python.getModule("builtins").callAttr("exec", code, namespace)
            val publisherLibrary = File(targetContext.applicationInfo.nativeLibraryDir, "libyichen_identity_bridge.so").canonicalFile
            check(publisherLibrary.isFile) { "chart_fixture.publisher_library_missing" }
            val result = JSONObject(namespace.callAttr("get", "run_json").callAttr("__call__",
                root.path, native, session.get(), 1, publisherLibrary.path).toString())
            report.put("original_tool_chain", result)
            check(result.optBoolean("passed")) { "chart_fixture.original_tool_chain_failed" }
            checks.put("original_executor_sequence_three_stage_ref_then_explicit_send_and_managed_attachment")
            phase = "close"
            active.set(false)
            closeNative(native)
            refusal(native.chartRenderJson(session.get(), 1, sample), "mobile.chart.scope_changed")
            checks.put("closed_owner_refuses_render")
            passed = true
        } catch (error: Throwable) {
            failure = "${error.javaClass.simpleName}:${error.message.orEmpty().take(400)}"
        } finally {
            runCatching { port?.let(::closeNative) }.onFailure { error ->
                passed = false
                failure = failure ?: "${error.javaClass.simpleName}:chart_fixture.native_cleanup_failed"
            }
            runOnMainSync { }
            watchdog.shutdownNow()
        }
        complete(passed, failure)
    }

    private fun awaitPrivateLibraries(native: MobileDeviceReadPort, root: File, session: String) {
        fun ready(name: String, path: String, raw: String): JSONObject {
            val result = JSONObject(raw)
            if (!result.optBoolean("ok")) report.put("native_library_initialization_failure", result)
            check(result.opt("ok") == true) { "chart_fixture.${name}_initialization_failed" }
            val state = result.getJSONObject("data")
            check(state.optString("state") == "ready" && state.optString("storage") == "internal" &&
                state.optString("relative_path") == path && state.optString("migration_phase") == "complete" &&
                listOf("migration_work_pending", "migration_cleanup_pending", "cleanup_pending").all { state.opt(it) == false }) {
                "chart_fixture.${name}_initialization_not_complete"
            }
            return state
        }
        // Both synchronous status calls are queued after bindRoot's initialize on the same storage owner worker.
        val memes = ready("memes", "image_libraries/memes",
            native.memeCallJson(session, 1, "meme.storage.status", "{}"))
        val stickers = ready("stickers", "image_libraries/framework_stickers",
            native.frameworkStickerCallJson(session, 1, "sticker.storage.status", "{}"))
        val names = root.listFiles()?.map { it.name }?.sorted() ?: error("chart_fixture.initialized_root_unavailable")
        check(names == listOf("image_libraries")) { "chart_fixture.unexpected_initialization_files" }
        report.put("native_private_library_initialization", JSONObject().put("memes", memes).put("stickers", stickers)
            .put("baseline_relative_names", JSONArray(names)))
        checks.put("existing_private_library_status_barrier_complete_before_renderer_file_baseline")
    }

    private fun verifyRasterMapping() {
        val native = requireNotNull(port)
        val renderer = native.javaClass.getDeclaredField("charts").apply { isAccessible = true }.get(native)
        val companion = requireNotNull(renderer.javaClass.getDeclaredField("Companion").get(null))
        val mapping = targetInternalMethod(companion, "rasterMapping", JSONObject::class.java,
            JSONObject::class.java, java.lang.Integer.TYPE, java.lang.Integer.TYPE)
        report.getJSONObject("native_internal_abi").put("raster_class", companion.javaClass.name).put("raster_method", mapping.name)
        fun exact(scale: Double = 1.0, width: Int = 1280, height: Int = 1155, dpr: Double = 1.0) =
            JSONObject().put("x", 0).put("y", 0).put("width", width).put("height", height)
                .put("dpr", dpr).put("visualScale", scale / dpr).put("visualWidth", width / scale).put("visualHeight", height / scale)
                .put("viewport", width).put("viewportHeight", height).put("documentWidth", width).put("documentScrollWidth", width)
        val cases = JSONArray()
        fun verify(name: String, input: JSONObject, accepted: Boolean, record: Boolean = true) {
            val result = invokeTarget(mapping, companion, input, input.getInt("width"), input.getInt("height")) as JSONObject
            if (record || result.getBoolean("accepted") != accepted)
                cases.put(JSONObject().put("case", name).put("expected_accepted", accepted).put("observed", result))
            check(result.getBoolean("accepted") == accepted) { "chart_fixture.pixel_mapping_$name" }
        }
        report.put("raster_mapping_numeric_contract", cases)
        verify("exact_one_to_one", exact(), true)
        // Actual r02 WebView: CSS bounds are correct, while integer layout width is rounded up by one.
        verify("actual_r02_fractional_dpr_and_layout_ceil", exact().put("dpr", 2.625)
            .put("visualScale", 0.38102319836616516).put("visualWidth", 1280.761962890625)
            .put("visualHeight", 1154.785400390625).put("viewport", 1281).put("documentScrollWidth", 1281), true)
        verify("actual_r04_dip_height_ceil_plus_two", exact(height = 1230).put("dpr", 2.625)
            .put("visualScale", 0.38102319836616516).put("visualWidth", 1280.761962890625)
            .put("visualHeight", 1231.77099609375).put("viewport", 1281).put("viewportHeight", 1232)
            .put("documentScrollWidth", 1281), true)
        val actualR05 = JSONObject("""
            {"x":0,"y":0,"width":1348,"height":725,"scrollWidth":1348,"scrollHeight":725,
             "viewport":1349,"viewportHeight":728,"plotX":40,"plotY":282.3511962890625,
             "plotWidth":1268,"plotHeight":361,"dpr":2.625,"visualWidth":1349.7142333984375,
             "visualHeight":727.845947265625,"visualScale":0.3810330331325531,
             "documentWidth":1349,"documentScrollWidth":1349,"articleWidth":1348,"articleScrollWidth":1348}
        """.trimIndent())
        verify("actual_r05_non_1280_full_dom_geometry", actualR05, true)
        verify("document_client_beyond_dip_grid_rejected", JSONObject(actualR05.toString())
            .put("documentWidth", 1351).put("documentScrollWidth", 1351), false)
        verify("document_scroll_below_client_rejected", JSONObject(actualR05.toString())
            .put("documentWidth", 1350).put("documentScrollWidth", 1349), false)
        verify("metadata_integer_floor_within_raster_model", exact(1.0 + 0.49 / 1280).put("documentWidth", 1279), true)
        verify("all_edges_below_half_pixel", exact().put("x", 0.49).put("y", 0.49), true)
        verify("exact_half_pixel_origin_rejected", exact().put("x", 0.5), false)
        verify("scale_causing_over_half_pixel_edge_rejected", exact(1.0 + 0.51 / 1280), false)
        verify("mdpi_extra_viewport_pixel_rejected", exact().put("viewport", 1281).put("visualWidth", 1281)
            .put("documentScrollWidth", 1281), false)
        verify("visual_viewport_cannot_cover_root_rejected", exact().put("visualWidth", 1278), false)
        verify("wrong_document_client_width_rejected", exact().put("documentWidth", 1279), false)
        val densities = listOf(0.75, 1.0, 1.5, 2.625, 3.0, 4.0, 8.0)
        val dimensions = listOf(1284 to 1230, 1281 to 1231, 321 to 319)
        var gridCases = 0
        for (dpr in densities) for ((width, height) in dimensions) {
            val maximumWidth = ceil(ceil(width / dpr) * dpr).toInt()
            val maximumHeight = ceil(ceil(height / dpr) * dpr).toInt()
            check(maximumWidth - width in 0..ceil(dpr).toInt() && maximumHeight - height in 0..ceil(dpr).toInt())
            val scale = dpr * (1.0 / dpr)
            val layoutWidth = ceil(maximumWidth / scale).toInt()
            val layoutHeight = ceil(maximumHeight / scale).toInt()
            val geometry = exact(width = width, height = height, dpr = dpr)
                .put("visualWidth", maximumWidth / scale).put("visualHeight", maximumHeight / scale)
                .put("viewport", layoutWidth).put("viewportHeight", layoutHeight)
                .put("documentWidth", layoutWidth).put("documentScrollWidth", layoutWidth)
            val name = "density_${dpr}_${width}x$height"
            verify("${name}_dip_grid_bound", geometry, true, record = false)
            gridCases++
            val beyond = (maximumWidth + 1) / scale
            verify("${name}_beyond_dip_grid_rejected", JSONObject(geometry.toString()).put("visualWidth", beyond)
                .put("viewport", ceil(beyond).toInt()).put("documentScrollWidth", ceil(beyond).toInt()), false, record = false)
            gridCases++
            verify("${name}_document_beyond_dip_grid_rejected", JSONObject(geometry.toString())
                .put("documentWidth", layoutWidth + 1).put("documentScrollWidth", layoutWidth + 1), false, record = false)
            gridCases++
        }
        report.put("raster_mapping_density_grid", JSONObject().put("densities", JSONArray(densities))
            .put("dimensions", JSONArray(dimensions.map { (width, height) -> JSONObject().put("width", width).put("height", height) }))
            .put("cases", gridCases).put("passed", true))
        checks.put("actual_r02_r04_r05_and_dip_metadata_grid_accepted_but_half_pixel_edges_and_beyond_grid_overflow_rejected")
    }

    private fun verifyRefusals(native: MobileDeviceReadPort, root: File, session: String, sample: String) {
        refusal(native.chartRenderJson("$session-other", 1, sample), "mobile.chart.scope_changed")
        refusal(native.chartRenderJson(session, 2, sample), "mobile.chart.scope_changed")
        refusal(native.chartRenderJson(session, 1, "{}"), "mobile.chart.registration_invalid")
        refusal(native.chartRenderJson(session, 1, "{"))
        refusal(native.chartRenderJson(session, 1, " ".repeat(MobileChartRenderer.MAX_REQUEST_BYTES + 1)), "mobile.chart.input_limit")
        val onMainResult = AtomicReference<String>()
        runOnMainSync { onMainResult.set(native.chartRenderJson(session, 1, sample)) }
        refusal(onMainResult.get(), "mobile.chart.worker_required")
        val cancelled = native.newChartCancellation().apply { cancel() }
        refusal(native.chartRenderJson(session, 1, sample, cancelled), "mobile.chart.cancelled")
        checks.put("wrong_session_generation_invalid_json_byte_budget_main_thread_and_precancel_denied")

        val main = Handler(Looper.getMainLooper())
        val cancellation = native.newChartCancellation()
        val cancelledJob = AtomicReference<Any?>()
        val cancel = Runnable {
            cancelledJob.set(currentJob(native))
            cancellation.cancel()
        }
        main.postDelayed(cancel, 50)
        try {
            refusal(native.chartRenderJson(session, 1, sample, cancellation), "mobile.chart.cancelled")
            val job = requireNotNull(cancelledJob.get()) { "chart_fixture.cancel_was_not_inflight" }
            runOnMainSync { assertDestroyed(job) }
            check(currentJob(native) == null)
        } finally { main.removeCallbacks(cancel); cancellation.cancel() }
        checks.put("inflight_cancellation_destroys_real_webview_and_releases_slot")

        val firstCancellation = native.newChartCancellation()
        val firstResult = AtomicReference<String?>()
        val firstError = AtomicReference<Throwable?>()
        val ready = CountDownLatch(1)
        val first = Thread({
            try { firstResult.set(native.chartRenderJson(session, 1, sample, firstCancellation)) }
            catch (error: Throwable) { firstError.set(error) }
        }, "chart-fixture-serialization")
        first.start()
        main.postDelayed({ ready.countDown() }, 50)
        try {
            check(ready.await(5, TimeUnit.SECONDS) && currentJob(native) != null) { "chart_fixture.concurrent_job_missing" }
            refusal(native.chartRenderJson(session, 1, sample), "mobile.chart.busy")
        } finally {
            firstCancellation.cancel()
            first.join(MobileChartRenderer.TIMEOUT_MS + 1000)
        }
        check(!first.isAlive && firstError.get() == null && firstResult.get() != null) { "chart_fixture.concurrent_worker_leaked" }
        runOnMainSync { }
        check(currentJob(native) == null)
        checks.put("concurrent_render_explicitly_refused_without_second_webview")

        val reboundJob = AtomicReference<Any?>()
        val rebind = Runnable {
            reboundJob.set(currentJob(native))
            bindNative(native, root, session, 2)
        }
        main.postDelayed(rebind, 50)
        try {
            refusal(native.chartRenderJson(session, 1, sample), "mobile.chart.scope_changed")
            val job = requireNotNull(reboundJob.get()) { "chart_fixture.rebind_was_not_inflight" }
            runOnMainSync { assertDestroyed(job) }
            refusal(native.chartRenderJson(session, 1, sample), "mobile.chart.scope_changed")
        } finally {
            main.removeCallbacks(rebind)
            runOnMainSync { bindNative(native, root, session, 1) }
        }
        invokeTarget(targetInternalMethod(native, "invalidate", java.lang.Void.TYPE), native)
        refusal(native.chartRenderJson(session, 1, sample), "mobile.chart.scope_changed")
        runOnMainSync { bindNative(native, root, session, 1) }
        checks.put("generation_change_and_owner_invalidation_revoke_live_and_old_requests")
    }

    /** Kotlin internal member names contain the target module suffix; test and installed variants may differ. */
    private fun targetInternalMethod(receiver: Any, logicalName: String, returnType: Class<*>,
        vararg parameterTypes: Class<*>): Method {
        val matches = receiver.javaClass.declaredMethods.filter { method ->
            method.name.substringBefore('$') == logicalName && method.returnType == returnType &&
                method.parameterTypes.contentEquals(parameterTypes) && !Modifier.isStatic(method.modifiers)
        }
        check(matches.size == 1) { "chart_fixture.target_abi_ambiguous:${receiver.javaClass.name}.$logicalName" }
        return matches.single().apply { isAccessible = true }
    }

    private fun invokeTarget(method: Method, receiver: Any, vararg arguments: Any?): Any? =
        try { method.invoke(receiver, *arguments) }
        catch (error: InvocationTargetException) { throw error.targetException }

    private fun nativeBindingMethod(native: MobileDeviceReadPort) = targetInternalMethod(native, "bindPrivateUploadRoot",
        java.lang.Void.TYPE, File::class.java, String::class.java, java.lang.Long.TYPE)

    private fun bindNative(native: MobileDeviceReadPort, root: File, session: String, generation: Long) {
        invokeTarget(nativeBindingMethod(native), native, root, session, generation)
    }

    private fun closeNative(native: MobileDeviceReadPort) {
        invokeTarget(targetInternalMethod(native, "close", java.lang.Void.TYPE), native)
    }

    private fun currentJob(native: MobileDeviceReadPort): Any? {
        val charts = native.javaClass.getDeclaredField("charts").apply { isAccessible = true }.get(native)
        val active = charts.javaClass.getDeclaredField("active").apply { isAccessible = true }.get(charts) as AtomicReference<*>
        return active.get()
    }

    private fun nativeGeometry(native: MobileDeviceReadPort): JSONObject {
        val charts = native.javaClass.getDeclaredField("charts").apply { isAccessible = true }.get(native)
        val value = charts.javaClass.getDeclaredField("lastGeometry").apply { isAccessible = true }.get(charts) as? JSONObject
        return JSONObject(requireNotNull(value) { "chart_fixture.native_geometry_missing" }.toString())
    }

    private fun assertDestroyed(job: Any) {
        check(job.javaClass.getDeclaredField("view").apply { isAccessible = true }.get(job) == null) {
            "chart_fixture.webview_not_destroyed"
        }
    }

    private fun refusal(raw: String, expected: String? = null) {
        val value = JSONObject(raw)
        check(value.opt("ok") == false && !value.has("data")) { "chart_fixture.native_refusal_required" }
        val error = value.getJSONObject("error")
        check(error.opt("known_no_effect") == true && error.opt("outcome_unknown") == false &&
            error.getString("code") == value.getString("error_code")) { "chart_fixture.refusal_contract_invalid" }
        if (expected != null) check(value.getString("error_code") == expected) {
            "chart_fixture.expected_$expected:actual_${value.getString("error_code")}"
        }
    }

    private fun digest(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { "%02x".format(it.toInt() and 0xff) }

    private fun complete(passed: Boolean, failure: String?) {
        if (!completed.compareAndSet(false, true)) return
        report.put("passed", passed).put("phase", phase).put("error", failure ?: JSONObject.NULL)
        output?.let { directory -> runCatching { File(directory, "result.json").writeText(report.toString(2)) } }
        finish(if (passed) Activity.RESULT_OK else Activity.RESULT_CANCELED,
            Bundle().apply { putString("chart_renderer_result", report.toString()) })
    }
}
