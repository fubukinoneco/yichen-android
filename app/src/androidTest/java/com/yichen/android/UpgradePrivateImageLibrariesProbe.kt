package com.yichen.android

import android.app.Instrumentation
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.lang.reflect.Method
import java.lang.reflect.Proxy
import java.security.MessageDigest
import java.util.Base64
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Test-APK-only inheritance probe. Every image and catalog belongs to this run's synthetic root. */
internal object UpgradePrivateImageLibrariesProbe {
    private data class Library(val namespace: String, val method: String, val prefix: String, val python: String,
        val store: String, val catalog: String)
    private val libraries = listOf(
        Library("memes", "memeCallJson", "meme.storage.", "mobile_meme_library", "NativeMemeStore", "MobileMemeLibrary"),
        Library("framework_stickers", "frameworkStickerCallJson", "sticker.storage.", "mobile_framework_stickers", "NativeStickerStore", "FrameworkStickerLibrary"))

    fun run(instrumentation: Instrumentation, target: Context, mode: String, run: File, nonce: String,
        repeatVerify: Boolean = false): JSONObject {
        check(mode in setOf("seed", "verify") && (!repeatVerify || mode == "verify") &&
            nonce.matches(Regex("[0-9a-f]{32,64}"))) {
            "upgrade_probe.private_library_arguments_invalid"
        }
        val runtime = File(run, "private-image-library-runtime").absoluteFile
        val baselineFile = File(run, "android-private-image-libraries.json").absoluteFile
        check(run == run.canonicalFile && runtime == runtime.canonicalFile && baselineFile == baselineFile.canonicalFile &&
            runtime.parentFile == run && baselineFile.parentFile == run &&
            runtime.toPath().startsWith(target.filesDir.canonicalFile.toPath())) {
            "upgrade_probe.private_library_path_invalid"
        }
        val baseline = if (mode == "seed") {
            check(!runtime.exists() && !baselineFile.exists() && runtime.mkdir()) {
                "upgrade_probe.private_library_seed_not_pristine"
            }
            JSONObject().put("schema_version", 1).put("nonce", nonce).put("runtime_root", runtime.path)
                .put("libraries", JSONObject())
        } else {
            check(runtime.isDirectory && baselineFile.isFile && baselineFile.length() in 1..262144) {
                "upgrade_probe.private_library_baseline_missing"
            }
            JSONObject(baselineFile.readText(Charsets.UTF_8)).also {
                check(it.optInt("schema_version") == 1 && it.optString("nonce") == nonce &&
                    it.optString("runtime_root") == runtime.path &&
                    it.getJSONObject("libraries").keys().asSequence().toSet() == libraries.map { library -> library.namespace }.toSet()) {
                    "upgrade_probe.private_library_baseline_invalid"
                }
            }
        }
        check(!File(runtime, "workspace_storage_binding.json").exists() &&
            !File(runtime, "workspace_storage_binding.json.bak").exists()) {
            "upgrade_probe.private_library_saf_binding_forbidden"
        }
        val session = "LABELLED-upgrade-private-library-$nonce"
        val port = createPort(instrumentation, target, runtime, session)
        val result = JSONObject()
        var nativeTransactions = 0
        try {
            for ((index, library) in libraries.withIndex()) {
                val initial = native(port, library, session, "status")
                ready(initial, library)
                val binding = initial.getString("binding_id")
                val entry = if (mode == "seed") {
                    check(paths(native(port, library, session, "list", bound(binding))).isEmpty()) {
                        "upgrade_probe.private_library_not_empty"
                    }
                    val receipt = receipt(runtime, library, binding)
                    val image = png(index, false)
                    val imageMetadata = imageMetadata(image)
                    val catalog = seedCatalog(library.namespace, imageMetadata)
                    transaction(port, library, session, binding, imageMetadata.getString("path"), image, catalog, null)
                    nativeTransactions++
                    check(canonical(receipt(runtime, library, binding)) == canonical(receipt)) {
                        "upgrade_probe.private_library_seed_receipt_changed"
                    }
                    JSONObject().put("binding_id", binding).put("catalog_base64", encoded(catalog))
                        .put("image_base64", encoded(image)).put("image_path", imageMetadata.getString("path"))
                        .put("catalog_sha256", digest(catalog)).put("image_sha256", digest(image))
                        .put("migration_receipt", receipt).put("migration_receipt_sha256", digest(canonical(receipt).toByteArray(Charsets.UTF_8)))
                        .put("paths", JSONArray(listOf("catalog.json", imageMetadata.getString("path")).sorted()))
                        .also { baseline.getJSONObject("libraries").put(library.namespace, it) }
                } else baseline.getJSONObject("libraries").getJSONObject(library.namespace)
                val originalCatalog = decoded(entry.getString("catalog_base64"))
                val originalImage = decoded(entry.getString("image_base64"))
                val originalPath = "blobs/${digest(originalImage)}.png"
                check(binding == entry.getString("binding_id") && entry.getString("image_path") == originalPath &&
                    digest(originalCatalog) == entry.getString("catalog_sha256") && digest(originalImage) == entry.getString("image_sha256")) {
                    "upgrade_probe.private_library_binding_or_baseline_changed"
                }
                val addedImage = if (mode == "verify") png(index, true) else null
                val addedPath = addedImage?.let { "blobs/${digest(it)}.png" }
                val updatedCatalog = addedImage?.let {
                    JSONObject(String(originalCatalog, Charsets.UTF_8)).put("revision", 2).also { next ->
                        next.getJSONArray("items").put(item(library.namespace, imageMetadata(it), 1))
                    }.toString().toByteArray(Charsets.UTF_8)
                }
                val originalPaths = (0 until entry.getJSONArray("paths").length()).map { entry.getJSONArray("paths").getString(it) }
                check(originalPaths == listOf("catalog.json", originalPath).sorted()) {
                    "upgrade_probe.private_library_baseline_paths_invalid"
                }
                val updatedPaths = if (mode == "verify") listOf("catalog.json", originalPath, addedPath!!).sorted() else originalPaths
                check(read(port, library, session, binding, "catalog.json").contentEquals(if (repeatVerify) updatedCatalog!! else originalCatalog) &&
                    read(port, library, session, binding, originalPath).contentEquals(originalImage) &&
                    paths(native(port, library, session, "list", bound(binding))) ==
                        (if (repeatVerify) updatedPaths else originalPaths)) {
                    "upgrade_probe.private_library_native_retention_mismatch"
                }
                verifyImage(originalImage)
                val currentReceipt = receipt(runtime, library, binding)
                check(canonical(currentReceipt) == canonical(entry.getJSONObject("migration_receipt")) &&
                    digest(canonical(currentReceipt).toByteArray(Charsets.UTF_8)) == entry.getString("migration_receipt_sha256")) {
                    "upgrade_probe.private_library_migration_receipt_changed"
                }
                businessCatalog(port, library, session, if (repeatVerify) 2 else 1, if (repeatVerify) 2 else 1)
                if (mode == "verify" && !repeatVerify) {
                    transaction(port, library, session, binding, addedPath!!, addedImage!!, updatedCatalog!!,
                        entry.getString("catalog_sha256"))
                    nativeTransactions++
                }
                if (mode == "verify") {
                    check(read(port, library, session, binding, "catalog.json").contentEquals(updatedCatalog!!) &&
                        read(port, library, session, binding, addedPath!!).contentEquals(addedImage!!) &&
                        read(port, library, session, binding, originalPath).contentEquals(originalImage) &&
                        paths(native(port, library, session, "list", bound(binding))) == updatedPaths) {
                        "upgrade_probe.private_library_new_transaction_mismatch"
                    }
                    businessCatalog(port, library, session, 2, 2)
                }
                val settled = native(port, library, session, "status")
                ready(settled, library)
                check(settled.getString("binding_id") == binding &&
                    canonical(receipt(runtime, library, binding)) == canonical(entry.getJSONObject("migration_receipt"))) {
                    "upgrade_probe.private_library_post_transaction_receipt_changed"
                }
                val libraryResult = JSONObject().put("passed", true).put("binding_id", binding)
                    .put("catalog_sha256", entry.getString("catalog_sha256"))
                    .put("image_sha256", entry.getString("image_sha256"))
                    .put("migration_receipt_sha256", entry.getString("migration_receipt_sha256"))
                    .put("native_status_read_list_verified", true).put("business_catalog_loaded", true)
                    .put("migration_receipt_unchanged", true).put("native_transaction_verified", true)
                    .put("retention_verified", mode == "verify").put("post_transaction_revision", if (mode == "verify") 2 else 1)
                    .put("post_transaction_item_count", if (mode == "verify") 2 else 1)
                if (mode == "verify") libraryResult.put("added_image_sha256", digest(addedImage!!))
                    .put("post_transaction_catalog_sha256", digest(updatedCatalog!!))
                    .put("post_transaction_paths", JSONArray(updatedPaths))
                result.put(library.namespace, libraryResult)
            }
            if (mode == "seed") {
                check(baselineFile.createNewFile()) { "upgrade_probe.private_library_baseline_exists" }
                baselineFile.writeText(baseline.toString(), Charsets.UTF_8)
            }
            val completion = if (mode == "verify") completionReceipt(run, nonce, runtime, baselineFile,
                result, repeatVerify, target.packageName) else null
            check(!repeatVerify || nativeTransactions == 0) { "upgrade_probe.private_library_repeat_mutated" }
            return JSONObject().put("passed", true).put("applicable", true).put("mode", mode)
                .put("synthetic_only", true).put("target_apk_native_port", true)
                .put("baseline_file", baselineFile.path).put("baseline_sha256", digest(baselineFile.readBytes()))
                .put("libraries", result).put("repeat_verification", repeatVerify)
                .put("business_read_only", repeatVerify).put("native_transactions_performed", nativeTransactions)
                .put("completed_transaction_receipt_verified", completion != null)
                .put("completion_receipt", completion ?: JSONObject.NULL)
        } finally {
            onMain(instrumentation) { method(port, "close", 0).invoke(port) }
        }
    }

    /** Only the labelled test receipt may be created on repeat; library files and the seed remain untouched. */
    internal fun completionReceipt(run: File, nonce: String, runtime: File, baseline: File, result: JSONObject,
        repeatVerify: Boolean, targetPackage: String): JSONObject {
        val file = File(run, "android-private-image-libraries-verified.json").absoluteFile
        check(run == run.canonicalFile && file == file.canonicalFile && file.parentFile == run &&
            baseline == baseline.canonicalFile && baseline.parentFile == run &&
            runtime == runtime.canonicalFile && runtime.parentFile == run &&
            result.keys().asSequence().toSet() == libraries.map { it.namespace }.toSet()) {
            "upgrade_probe.private_library_completion_path_invalid"
        }
        val expected = JSONObject().put("schema_version", 1).put("phase", "complete").put("nonce", nonce)
            .put("runtime_root", runtime.path).put("baseline_file", baseline.path)
            .put("baseline_sha256", digest(baseline.readBytes())).put("libraries", result)
        fun priorReport(reportFile: File): JSONObject {
            check(reportFile == reportFile.canonicalFile && reportFile.parentFile == run && reportFile.isFile &&
                reportFile.name.matches(Regex("report-verify-[0-9a-f-]{36}\\.json")) && reportFile.length() in 1..4194304) {
                "upgrade_probe.private_library_prior_report_invalid"
            }
            val report = JSONObject(reportFile.readText(Charsets.UTF_8))
            val previous = report.getJSONObject("private_image_libraries")
            check(report.opt("passed") == true && report.optString("mode") == "verify" &&
                report.optString("attempt_id") == reportFile.name.removePrefix("report-verify-").removeSuffix(".json") &&
                report.optString("target_package") == targetPackage &&
                previous.opt("passed") == true && previous.optString("mode") == "verify" &&
                previous.opt("applicable") == true && previous.opt("synthetic_only") == true &&
                previous.opt("target_apk_native_port") == true && previous.optString("baseline_file") == baseline.path &&
                previous.optString("baseline_sha256") == expected.getString("baseline_sha256") &&
                previous.getJSONObject("libraries").keys().asSequence().toSet() == libraries.map { it.namespace }.toSet()) {
                "upgrade_probe.private_library_prior_report_mismatch"
            }
            for (library in libraries) {
                val old = previous.getJSONObject("libraries").getJSONObject(library.namespace)
                val current = result.getJSONObject(library.namespace)
                check(listOf("passed", "native_status_read_list_verified", "business_catalog_loaded",
                    "migration_receipt_unchanged", "native_transaction_verified", "retention_verified").all { old.opt(it) == true } &&
                    listOf("binding_id", "catalog_sha256", "image_sha256", "migration_receipt_sha256").all {
                        old.getString(it) == current.getString(it) } &&
                    old.optInt("post_transaction_revision") == 2 && old.optInt("post_transaction_item_count") == 2) {
                    "upgrade_probe.private_library_prior_transaction_unproven"
                }
            }
            return JSONObject().put("kind", "prior_success_report").put("report_file", reportFile.name)
                .put("report_sha256", digest(reportFile.readBytes()))
        }
        var bootstrapped = false
        if (!file.exists()) {
            val proof = if (!repeatVerify) JSONObject().put("kind", "initial_native_verify")
                .put("native_transactions_performed", libraries.size) else {
                val candidates = run.listFiles { candidate -> candidate.name.matches(Regex("report-verify-[0-9a-f-]{36}\\.json")) }
                    ?.sortedBy { it.name }.orEmpty()
                check(candidates.size in 1..64) { "upgrade_probe.private_library_prior_success_missing" }
                candidates.firstNotNullOfOrNull { candidate -> runCatching { priorReport(candidate) }.getOrNull() }
                    ?.also { bootstrapped = true } ?: error("upgrade_probe.private_library_prior_success_missing")
            }
            check(file.createNewFile()) { "upgrade_probe.private_library_completion_exists" }
            val bytes = JSONObject().put("verification", expected).put("proof", proof).toString().toByteArray(Charsets.UTF_8)
            FileOutputStream(file).use { output -> output.write(bytes); output.fd.sync() }
            check(file.readBytes().contentEquals(bytes)) { "upgrade_probe.private_library_completion_write_failed" }
        } else check(repeatVerify) { "upgrade_probe.private_library_initial_verify_already_completed" }
        check(file.isFile && file.length() in 1..262144) { "upgrade_probe.private_library_completion_missing" }
        val completed = JSONObject(file.readText(Charsets.UTF_8))
        check(canonical(completed.getJSONObject("verification")) == canonical(expected)) {
            "upgrade_probe.private_library_completion_changed"
        }
        val proof = completed.getJSONObject("proof")
        when (proof.optString("kind")) {
            "initial_native_verify" -> check(proof.optInt("native_transactions_performed") == libraries.size) {
                "upgrade_probe.private_library_completed_transaction_unproven"
            }
            "prior_success_report" -> check(canonical(proof) == canonical(priorReport(File(run, proof.getString("report_file"))))) {
                "upgrade_probe.private_library_prior_success_changed"
            }
            else -> error("upgrade_probe.private_library_completed_transaction_unproven")
        }
        return JSONObject().put("path", file.path).put("sha256", digest(file.readBytes()))
            .put("source", proof.getString("kind")).put("bootstrapped_from_prior_success", bootstrapped)
    }

    private fun createPort(instrumentation: Instrumentation, target: Context, root: File, session: String): Any {
        val result = AtomicReference<Any>()
        onMain(instrumentation) {
            val loader = target.classLoader
            val type = Class.forName("com.yichen.android.MobileDeviceReadPort", true, loader)
            val matched = type.declaredConstructors.filter { !it.isSynthetic && it.parameterTypes.map { parameter -> parameter.name } ==
                listOf("android.content.Context", "kotlin.jvm.functions.Function0", "kotlin.jvm.functions.Function0",
                    "kotlin.jvm.functions.Function1", "kotlin.jvm.functions.Function0") }
            check(matched.size == 1) { "upgrade_probe.private_port_constructor_changed" }
            val constructor = matched[0]
            val types = constructor.parameterTypes
            check(types[1].name == "kotlin.jvm.functions.Function0" && types[2] == types[1] &&
                types[3].name == "kotlin.jvm.functions.Function1" && types[4] == types[1]) {
                "upgrade_probe.private_port_constructor_changed"
            }
            fun callback(index: Int, value: Any?): Any = Proxy.newProxyInstance(loader, arrayOf(types[index])) { proxy, called, args ->
                when (called.name) {
                    "invoke" -> value
                    "toString" -> "LABELLED upgrade library callback"
                    "hashCode" -> System.identityHashCode(proxy)
                    "equals" -> proxy === args?.firstOrNull()
                    else -> error("upgrade_probe.private_port_callback_changed")
                }
            }
            val port = constructor.apply { isAccessible = true }.newInstance(target,
                callback(1, true), callback(2, session), callback(3, null), callback(4, true))
            method(port, "bindPrivateUploadRoot", 3).invoke(port, root, session, 1L)
            result.set(port)
        }
        return result.get()
    }

    private fun onMain(instrumentation: Instrumentation, action: () -> Unit) {
        val failure = AtomicReference<Throwable>()
        instrumentation.runOnMainSync {
            try { action() } catch (error: Throwable) { failure.set(error) }
        }
        failure.get()?.let { throw IllegalStateException("upgrade_probe.private_library_main_operation_failed", it) }
    }

    private fun method(port: Any, name: String, arguments: Int): Method {
        val matched = port.javaClass.methods.filter { it.name.substringBefore('$') == name && it.parameterTypes.size == arguments }
        check(matched.size == 1) { "upgrade_probe.private_port_method_signature_changed" }
        return matched[0]
    }

    private fun native(port: Any, library: Library, session: String, action: String, arguments: JSONObject = JSONObject()): JSONObject {
        val raw = method(port, library.method, 4).invoke(port, session, 1L, library.prefix + action, arguments.toString()).toString()
        val result = JSONObject(raw)
        check(result.optBoolean("ok") && !result.optBoolean("outcome_unknown")) { "upgrade_probe.private_library_native_call_failed" }
        return result.getJSONObject("data")
    }

    private fun bound(binding: String) = JSONObject().put("binding_id", binding)
    private fun read(port: Any, library: Library, session: String, binding: String, path: String): ByteArray {
        val value = native(port, library, session, "read", bound(binding).put("path", path))
        check(value.optBoolean("exists")) { "upgrade_probe.private_library_read_missing" }
        val bytes = decoded(value.getString("content_base64"))
        if (path == "catalog.json") check(value.getString("sha256") == digest(bytes)) {
            "upgrade_probe.private_library_catalog_hash_mismatch"
        }
        return bytes
    }

    private fun paths(value: JSONObject): List<String> = value.getJSONArray("paths").let { rows ->
        (0 until rows.length()).map { rows.getString(it) }.sorted().also {
            check(it.distinct().size == it.size) { "upgrade_probe.private_library_duplicate_paths" }
        }
    }

    private fun transaction(port: Any, library: Library, session: String, binding: String, imagePath: String,
        image: ByteArray, catalog: ByteArray, expectedCatalog: String?) {
        val id = UUID.randomUUID().toString().replace("-", "")
        check(native(port, library, session, "begin", bound(binding).put("operation_id", id)).getString("operation_id") == id) {
            "upgrade_probe.private_library_begin_mismatch"
        }
        for ((path, bytes) in listOf(imagePath to image, "catalog.json" to catalog)) {
            val result = native(port, library, session, "write", bound(binding).put("transaction_id", id).put("path", path)
                .put("content_base64", encoded(bytes)).put("expected_sha256", if (path == "catalog.json") expectedCatalog ?: JSONObject.NULL else JSONObject.NULL))
            check(result.optBoolean("written")) { "upgrade_probe.private_library_write_unconfirmed" }
            if (path == "catalog.json") check(result.getString("sha256") == digest(bytes)) {
                "upgrade_probe.private_library_write_hash_mismatch"
            }
        }
        val done = native(port, library, session, "finish", bound(binding).put("operation_id", id))
        check(done.optBoolean("finished") && !done.optBoolean("cleanup_pending")) {
            "upgrade_probe.private_library_transaction_unsettled"
        }
    }

    private fun ready(value: JSONObject, library: Library) {
        check(value.optString("state") == "ready" && value.optString("storage") == "internal" &&
            value.optBoolean("transactional") && value.optString("relative_path") == "image_libraries/${library.namespace}" &&
            value.optString("migration_phase") == "complete" && value.optString("binding_id").isNotBlank() &&
            listOf("migration_work_pending", "migration_access_required", "migration_cleanup_pending", "cleanup_pending").all { value.opt(it) == false }) {
            "upgrade_probe.private_library_not_ready"
        }
    }

    private fun receipt(root: File, library: Library, binding: String): JSONObject {
        val file = File(root, "image_libraries/${library.namespace}/state.json").absoluteFile
        check(file == file.canonicalFile && file.isFile && file.length() in 1..262144) {
            "upgrade_probe.private_library_receipt_missing"
        }
        val state = JSONObject(file.readText(Charsets.UTF_8))
        check(state.optInt("schema_version") == 1 && state.optString("namespace") == library.namespace &&
            state.optString("binding_id") == binding && state.getJSONArray("operations").length() == 0) {
            "upgrade_probe.private_library_receipt_invalid"
        }
        return JSONObject(state.getJSONObject("migration").toString()).also {
            check(it.optString("phase") == "complete") { "upgrade_probe.private_library_receipt_not_complete" }
        }
    }

    private fun businessCatalog(port: Any, library: Library, session: String, revision: Int, count: Int) {
        val python = Python.getInstance()
        val module = python.getModule(library.python)
        val store = module.callAttr(library.store, port, session, 1L)
        val catalog = module.callAttr(library.catalog, store)
        val json = python.getModule("json")
        val head = JSONObject(json.callAttr("dumps", catalog.callAttr("catalog", true)).toString())
        val rows = JSONObject(json.callAttr("dumps", catalog.callAttr("query")).toString())
        check(head.getInt("revision") == revision && rows.getInt("revision") == revision &&
            rows.getInt("total") == count && rows.getJSONArray("items").length() == count) {
            "upgrade_probe.private_library_business_catalog_failed"
        }
    }

    internal fun seedCatalog(namespace: String, image: JSONObject): ByteArray = JSONObject().put("schema_version", 1)
        .put("revision", 1).put("items", JSONArray().put(item(namespace, image, 0))).also {
            check(namespace in setOf("memes", "framework_stickers")) { "upgrade_probe.private_library_namespace_invalid" }
            if (namespace == "memes") it.put("categories", JSONArray().put(JSONObject().put("id", "upgrade-category")
                .put("name", "LABELLED upgrade category").put("enabled", true)))
                .put("tags", JSONArray().put(JSONObject().put("id", "upgrade-tag").put("name", "LABELLED upgrade tag").put("enabled", true)))
                .put("command_profile", JSONObject().put("prefix", "/meme").put("category", "category")
                    .put("tags", "tags").put("id", "id").put("separator", ";"))
        }.toString().toByteArray(Charsets.UTF_8)

    private fun item(namespace: String, image: JSONObject, index: Int): JSONObject = JSONObject()
        .put("id", (if (namespace == "memes") "m_" else "st_") + index.toString(16).padStart(32, '0'))
        .put("original", JSONObject(image.toString())).put("small", JSONObject(image.toString())).put("small_error", JSONObject.NULL).also {
            if (namespace == "memes") it.put("name", "LABELLED upgrade meme $index").put("category_id", "upgrade-category")
                .put("tag_ids", JSONArray(listOf("upgrade-tag"))).put("enabled", true).put("deleted", false)
            else it.put("tags", JSONArray(listOf("LABELLED upgrade sticker")))
        }

    private fun png(library: Int, appended: Boolean): ByteArray {
        val bitmap = Bitmap.createBitmap(3, 2, Bitmap.Config.ARGB_8888)
        try {
            bitmap.eraseColor(if (library == 0) 0xffd94d62.toInt() else 0xff2b9b86.toInt())
            if (appended) bitmap.setPixel(0, 0, 0xfff0c544.toInt())
            return ByteArrayOutputStream().also { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) {
                "upgrade_probe.private_library_png_failed"
            } }.toByteArray().also(::verifyImage)
        } finally { bitmap.recycle() }
    }

    private fun verifyImage(bytes: ByteArray) {
        val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
            ?: error("upgrade_probe.private_library_png_invalid")
        try { check(bitmap.width == 3 && bitmap.height == 2) { "upgrade_probe.private_library_png_dimensions" } }
        finally { bitmap.recycle() }
    }

    private fun imageMetadata(bytes: ByteArray) = JSONObject().put("path", "blobs/${digest(bytes)}.png")
        .put("sha256", digest(bytes)).put("size_bytes", bytes.size).put("mime_type", "image/png")
        .put("width", 3).put("height", 2).put("frames", 1)

    private fun canonical(value: Any?): String = when (value) {
        null, JSONObject.NULL -> "null"
        is JSONObject -> value.keys().asSequence().toList().sorted().joinToString(",", "{", "}") {
            JSONObject.quote(it) + ":" + canonical(value.get(it)) }
        is JSONArray -> (0 until value.length()).joinToString(",", "[", "]") { canonical(value.get(it)) }
        is String -> JSONObject.quote(value)
        else -> value.toString()
    }
    private fun encoded(bytes: ByteArray) = Base64.getEncoder().encodeToString(bytes)
    private fun decoded(value: String): ByteArray = Base64.getDecoder().decode(value).also {
        check(it.size in 1..65536) { "upgrade_probe.private_library_baseline_size_invalid" }
    }
    private fun digest(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { "%02x".format(it.toInt() and 255) }
}
