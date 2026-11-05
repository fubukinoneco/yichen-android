package com.yichen.android

import android.content.Context
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Rect
import android.net.Uri
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Base64
import android.view.View
import android.webkit.GeolocationPermissions
import android.webkit.JsPromptResult
import android.webkit.JsResult
import android.webkit.PermissionRequest
import android.webkit.RenderProcessGoneDetail
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.webkit.WebViewAssetLoader
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import org.json.JSONTokener
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.OutputStream
import java.security.MessageDigest
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.roundToInt

/** A fixed, data-only APK renderer. Attachment persistence remains with its Python owner. */
internal class MobileChartRenderer(context: Context, private val authenticated: () -> Boolean,
    private val identitySession: () -> String) {
    private data class Scope(val session: String, val generation: Long, val epoch: Long)
    private data class Outcome(val bitmap: Bitmap?, val error: String?)
    private class PageResult {
        val done = CountDownLatch(1)
        val outcome = AtomicReference<Outcome?>()
    }
    private class Job(val scope: Scope, val registration: String) {
        @Volatile var result = PageResult()
        val cancelled = AtomicBoolean(false)
        val workerFinished = AtomicBoolean(false)
        val destroyed = AtomicBoolean(false)
        val deadline = SystemClock.uptimeMillis() + TIMEOUT_MS
        var view: WebView? = null
        var loaded = false
        var width = 0
        var height = 0
        var plot: Rect? = null
        var pageIndex = 0
        var pageCount = 1
        var fileSplit = false
        @Volatile var issues: JSONArray? = null
        @Volatile var diagnostic: JSONObject? = null
    }
    private val context = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val sequence = AtomicLong()
    private val active = AtomicReference<Job?>()
    @Volatile private var scope: Scope? = null
    @Volatile private var closed = false
    @Volatile private var lastGeometry: JSONObject? = null

    fun bind(session: String, generation: Long) {
        val previous = scope
        val valid = !closed && session.isNotBlank() && generation > 0 && authenticated() && identitySession() == session
        if (valid && previous != null && previous.session == session && previous.generation == generation) return
        lastGeometry = null
        scope = if (valid) Scope(session, generation, sequence.incrementAndGet()) else null
        active.get()?.let { job -> main.post { finish(job, error = "mobile.chart.scope_changed") } }
    }

    fun invalidate() = bind("", 0)
    fun close() { closed = true; invalidate() }

    fun renderJson(session: String, generation: Long, registrationJson: String,
        cancellation: CancellationSignal? = null): String {
        var owned: Bitmap? = null
        var current: Job? = null
        try {
            check(Looper.myLooper() != Looper.getMainLooper()) { "mobile.chart.worker_required" }
            val bound = scope
            check(bound != null && bound.session == session && bound.generation == generation && isCurrent(bound)) {
                "mobile.chart.scope_changed"
            }
            check(cancellation?.isCanceled != true) { "mobile.chart.cancelled" }
            val registration = registration(registrationJson)
            val job = Job(bound, registration.toString())
            check(active.compareAndSet(null, job)) { "mobile.chart.busy" }
            current = job
            cancellation?.setOnCancelListener {
                job.cancelled.set(true)
                main.post { finish(job, error = "mobile.chart.cancelled") }
            }
            main.postAtTime({ start(job) }, job, SystemClock.uptimeMillis())
            val pages = JSONArray()
            while (true) {
                val pending = job.result
                val remaining = job.deadline - SystemClock.uptimeMillis()
                if (remaining <= 0 || !pending.done.await(remaining, TimeUnit.MILLISECONDS)) abortFromWorker(job, "mobile.chart.timeout")
                val outcome = checkNotNull(pending.outcome.get()) { "mobile.chart.render_failed" }
                outcome.error?.let { error(it) }
                val bitmap = checkNotNull(outcome.bitmap) { "mobile.chart.render_failed" }
                owned = bitmap
                check(isCurrent(bound)) { "mobile.chart.scope_changed" }
                check(cancellation?.isCanceled != true) { "mobile.chart.cancelled" }
                verifyPlotPixels(bitmap, checkNotNull(job.plot) { "mobile.chart.geometry_invalid" }, job)
                val output = BoundedPngOutput()
                try {
                    check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, output)) { "mobile.chart.encode_failed" }
                } catch (error: Exception) {
                    if (error.message == "mobile.chart.output_limit" && job.pageCount == 2) throw IllegalStateException("mobile.chart.page_limit")
                    if (error.message != "mobile.chart.output_limit" || job.pageCount != 1 || job.fileSplit ||
                        registration.getString("type") !in setOf("text_reading", "table")) throw error
                    bitmap.recycle()
                    owned = null
                    job.fileSplit = true
                    job.result = PageResult()
                    main.post { selectPage(job, 0, fileLimit = true) }
                    continue
                }
                val bytes = output.bytes()
                check(bytes.isNotEmpty() && bytes.size <= MAX_PNG_BYTES) { "mobile.chart.output_limit" }
                val digest = MessageDigest.getInstance("SHA-256").digest(bytes)
                    .joinToString("") { "%02x".format(it.toInt() and 0xff) }
                pages.put(JSONObject().put("mime_type", "image/png")
                    .put("content_base64", Base64.encodeToString(bytes, Base64.NO_WRAP))
                    .put("width", bitmap.width).put("height", bitmap.height)
                    .put("size_bytes", bytes.size).put("sha256", digest))
                // Never hold two full-size Android bitmaps at once.
                bitmap.recycle()
                owned = null
                check(isCurrent(bound)) { "mobile.chart.scope_changed" }
                check(cancellation?.isCanceled != true) { "mobile.chart.cancelled" }
                check(SystemClock.uptimeMillis() < job.deadline) { "mobile.chart.timeout" }
                if (pages.length() == job.pageCount) break
                check(!job.destroyed.get()) { "mobile.chart.renderer_closed" }
                job.result = PageResult()
                main.post { selectPage(job, pages.length()) }
            }
            return JSONObject().put("ok", true).put("data",
                if (pages.length() == 1) pages.getJSONObject(0) else JSONObject().put("pages", pages)).toString()
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            current?.let { abortFromWorker(it, "mobile.chart.cancelled") }
            return failure("mobile.chart.cancelled", current?.diagnostic, current?.issues)
        } catch (_: JSONException) {
            return failure("mobile.chart.registration_invalid", current?.diagnostic, current?.issues)
        } catch (_: StackOverflowError) {
            return failure("mobile.chart.registration_invalid", current?.diagnostic, current?.issues)
        } catch (_: OutOfMemoryError) {
            return failure("mobile.chart.memory_limit", current?.diagnostic, current?.issues)
        } catch (error: Exception) {
            return failure(error.message?.takeIf { it.matches(Regex("mobile\\.chart\\.[a-z_]+")) }
                ?: "mobile.chart.render_failed", current?.diagnostic, current?.issues)
        } finally {
            cancellation?.setOnCancelListener(null)
            owned?.recycle()
            current?.let { job ->
                job.cancelled.set(true)
                val result = job.result.outcome.get()?.bitmap
                if (result != null && !result.isRecycled) result.recycle()
                job.workerFinished.set(true)
                main.post { destroy(job) }
                if (job.destroyed.get()) active.compareAndSet(job, null)
            }
        }
    }

    private fun isCurrent(value: Scope) = !closed && scope == value && authenticated() && identitySession() == value.session
    private fun valid(job: Job) = active.get() === job && !job.cancelled.get() && job.result.outcome.get() == null && !job.destroyed.get() && isCurrent(job.scope)

    private fun start(job: Job) {
        if (!valid(job)) { finish(job, error = "mobile.chart.scope_changed"); return }
        main.postAtTime({ finish(job, error = "mobile.chart.timeout") }, job, job.deadline)
        try {
            // Font scale is isolated here; Chromium's actual CSS/device ratio is established below, not inferred from Context density.
            val configuration = Configuration(context.resources.configuration).apply {
                fontScale = 1f
            }
            val assetLoader = WebViewAssetLoader.Builder().setDomain(DOMAIN)
                .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(context)).build()
            val view = WebView(context.createConfigurationContext(configuration))
            job.view = view
            view.isSaveEnabled = false
            view.setBackgroundColor(Color.WHITE)
            view.setLayerType(View.LAYER_TYPE_SOFTWARE, null)
            view.setInitialScale(100)
            view.setPadding(0, 0, 0, 0)
            view.isVerticalScrollBarEnabled = false
            view.isHorizontalScrollBarEnabled = false
            view.overScrollMode = View.OVER_SCROLL_NEVER
            view.settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = false
                databaseEnabled = false
                blockNetworkLoads = true
                blockNetworkImage = true
                allowFileAccess = false
                allowContentAccess = false
                @Suppress("DEPRECATION")
                allowFileAccessFromFileURLs = false
                @Suppress("DEPRECATION")
                allowUniversalAccessFromFileURLs = false
                mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                javaScriptCanOpenWindowsAutomatically = false
                setSupportMultipleWindows(false)
                setGeolocationEnabled(false)
                setSupportZoom(false)
                useWideViewPort = true
                loadWithOverviewMode = false
                textZoom = 100
                cacheMode = WebSettings.LOAD_NO_CACHE
            }
            view.webChromeClient = object : WebChromeClient() {
                override fun onPermissionRequest(request: PermissionRequest) = request.deny()
                override fun onGeolocationPermissionsShowPrompt(origin: String, callback: GeolocationPermissions.Callback) =
                    callback.invoke(origin, false, false)
                override fun onJsAlert(view: WebView, url: String, message: String, result: JsResult): Boolean {
                    result.cancel(); return true
                }
                override fun onJsConfirm(view: WebView, url: String, message: String, result: JsResult): Boolean {
                    result.cancel(); return true
                }
                override fun onJsPrompt(view: WebView, url: String, message: String, defaultValue: String,
                    result: JsPromptResult): Boolean { result.cancel(); return true }
                override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>,
                    parameters: FileChooserParams): Boolean { callback.onReceiveValue(null); return true }
            }
            view.webViewClient = object : WebViewClient() {
                override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse {
                    val uri = request.url
                    if (!isCurrent(job.scope) || request.method != "GET" || uri.scheme != "https" ||
                        uri.authority != DOMAIN || uri.query != null || uri.fragment != null ||
                        uri.encodedPath != uri.path || uri.path !in ASSET_PATHS) return denied()
                    return assetLoader.shouldInterceptRequest(uri) ?: denied()
                }
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
                override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                    if (request.isForMainFrame) finish(job, error = "mobile.chart.asset_unavailable")
                }
                override fun onPageFinished(view: WebView, url: String) {
                    if (url != PAGE_URL || !valid(job) || job.loaded) return
                    job.loaded = true
                    val quoted = JSONObject.quote(job.registration)
                    view.evaluateJavascript("""
                        (function(){
                          window.__yichenNativeChart={state:'pending'};
                          Promise.resolve().then(function(){
                            var viewport=JSON.parse(${viewportConfiguration(MAX_WIDTH, 256)});
                            if(!viewport.valid){var error=new Error('Invalid fixed viewport');error.code='native/viewport';throw error;}
                            return window.yichenChart.render(JSON.parse($quoted));
                          }).then(function(size){
                            window.__yichenNativeChart={state:'ready',width:size.width,height:size.height,pageCount:size.page_count||1};
                          }).catch(function(error){
                            var code=error&&error.code;
                            window.__yichenNativeChart={state:'failed',code:code==='render/size'?'mobile.chart.pixel_limit':
                              code==='presentation/page-limit'?'mobile.chart.page_limit':
                              code==='presentation/overflow'?'mobile.chart.text_overflow':
                              code==='render/geometry'||code==='native/viewport'?'mobile.chart.geometry_invalid':'mobile.chart.registration_rejected',
                              browserCode:typeof code==='string'?code:'',issues:error&&error.details&&error.details.issues};
                          });
                          return true;
                        })()
                    """.trimIndent(), null)
                    poll(job)
                }
                override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                    finish(job, error = "mobile.chart.renderer_closed"); return true
                }
            }
            layout(view, MAX_WIDTH, 256)
            view.loadUrl(PAGE_URL)
        } catch (_: OutOfMemoryError) { finish(job, error = "mobile.chart.memory_limit") }
        catch (_: Exception) { finish(job, error = "mobile.chart.renderer_unavailable") }
    }

    private fun poll(job: Job) {
        if (!valid(job)) { finish(job, error = "mobile.chart.scope_changed"); return }
        job.view?.evaluateJavascript("JSON.stringify(window.__yichenNativeChart||{state:'pending'})") { raw ->
            if (!valid(job)) { finish(job, error = "mobile.chart.scope_changed"); return@evaluateJavascript }
            try {
                val value = decode(raw)
                when (value.getString("state")) {
                    "failed" -> {
                        job.issues = publicIssues(value.optJSONArray("issues"))
                        val browserCode = value.optString("browserCode").takeIf { it.matches(Regex("[a-z][a-z0-9/_-]{0,79}")) }
                        diagnostic(job, "browser_render", browserCode ?: "unspecified", JSONObject())
                        finish(job, error = value.optString("code").takeIf {
                            it in setOf("mobile.chart.pixel_limit", "mobile.chart.geometry_invalid", "mobile.chart.page_limit", "mobile.chart.text_overflow")
                        } ?: "mobile.chart.registration_rejected")
                    }
                    "ready" -> {
                        val count = dimension(value, "pageCount", 2)
                        require(count == 1 || JSONObject(job.registration).getString("type") in setOf("text_reading", "table")) {
                            "mobile.chart.registration_rejected"
                        }
                        require(job.pageIndex == 0 || count == job.pageCount) { "mobile.chart.geometry_invalid" }
                        job.pageCount = count
                        job.width = dimension(value, "width", MAX_WIDTH)
                        job.height = dimension(value, "height", MAX_HEIGHT)
                        require(job.width.toLong() * job.height <= MAX_PIXELS) { "mobile.chart.pixel_limit" }
                        val view = checkNotNull(job.view)
                        layout(view, job.width, job.height)
                        view.scrollTo(0, 0)
                        view.evaluateJavascript(viewportConfiguration(job.width, job.height)) viewport@ { raw ->
                            if (!valid(job)) { finish(job, error = "mobile.chart.scope_changed"); return@viewport }
                            try {
                                val configured = decode(raw)
                                diagnostic(job, "viewport_configuration", "configuration", configured)
                                require(configured.opt("valid") == true) { "mobile.chart.geometry_invalid" }
                                // No rAF contract exists for an unattached WebView; verify measured browser mapping before any draw.
                                main.postAtTime({ capture(job) }, job, SystemClock.uptimeMillis() + 150)
                            } catch (_: Exception) { finish(job, error = "mobile.chart.geometry_invalid") }
                        }
                    }
                    else -> main.postAtTime({ poll(job) }, job, SystemClock.uptimeMillis() + 50)
                }
            } catch (error: Exception) {
                finish(job, error = error.message?.takeIf { it.startsWith("mobile.chart.") } ?: "mobile.chart.geometry_invalid")
            }
        }
    }

    private fun selectPage(job: Job, index: Int, fileLimit: Boolean = false) {
        if (!valid(job)) { finish(job, error = "mobile.chart.scope_changed"); return }
        job.pageIndex = index
        job.view?.evaluateJavascript("""
            (function(){window.__yichenNativeChart={state:'pending'};
            try{var size=${if (fileLimit) "window.yichenChart.splitForFileLimit()" else "window.yichenChart.page($index)"};
            window.__yichenNativeChart={state:'ready',width:size.width,height:size.height,pageCount:size.page_count||${job.pageCount}};
            }catch(error){window.__yichenNativeChart={state:'failed',code:error&&error.code==='presentation/page-limit'?'mobile.chart.page_limit':'mobile.chart.geometry_invalid',browserCode:error&&error.code||''};}
            return true;})()
        """.trimIndent()) { poll(job) }
    }

    private fun capture(job: Job) {
        if (!valid(job)) { finish(job, error = "mobile.chart.scope_changed"); return }
        val view = checkNotNull(job.view)
        view.evaluateJavascript("""
            (function(){var e=document.getElementById('chart-capture'),p=document.getElementById('chart-content');
            if(!e||!p)return JSON.stringify({});var r=e.getBoundingClientRect(),q=p.getBoundingClientRect();
            var v=window.visualViewport,a=document.getElementById('static-artifact');
            return JSON.stringify({x:r.x,y:r.y,width:r.width,height:r.height,scrollWidth:e.scrollWidth,
            scrollHeight:e.scrollHeight,viewport:window.innerWidth,plotX:q.x,plotY:q.y,
            plotWidth:q.width,plotHeight:q.height,viewportHeight:window.innerHeight,dpr:window.devicePixelRatio,
            visualWidth:v&&v.width,visualHeight:v&&v.height,visualScale:v&&v.scale,
            documentWidth:document.documentElement.clientWidth,documentScrollWidth:document.documentElement.scrollWidth,
            articleWidth:a&&a.getBoundingClientRect().width,articleScrollWidth:a&&a.scrollWidth});})()
        """.trimIndent()) { raw ->
            if (!valid(job)) { finish(job, error = "mobile.chart.scope_changed"); return@evaluateJavascript }
            var bitmap: Bitmap? = null
            var geometry = JSONObject()
            var guard = "decode"
            try {
                geometry = decode(raw)
                guard = "root_bounds"
                require(abs(geometry.getDouble("x")) <= 0.5 && abs(geometry.getDouble("y")) <= 0.5 &&
                    abs(geometry.getDouble("width") - job.width) <= 0.5 &&
                    abs(geometry.getDouble("height") - job.height) <= 0.5 &&
                    geometry.getInt("scrollWidth") <= job.width + 1 && geometry.getInt("scrollHeight") <= job.height + 1) {
                    "mobile.chart.geometry_invalid"
                }
                guard = "pixel_mapping"
                val mapping = rasterMapping(geometry, job.width, job.height)
                mapping.keys().forEach { key -> if (mapping.get(key) is Number) geometry.put(key, mapping.get(key)) }
                require(mapping.getBoolean("accepted") && view.width == job.width && view.height == job.height) {
                    "mobile.chart.geometry_invalid"
                }
                val rasterScale = mapping.getDouble("rasterScale")
                guard = "plot_bounds"
                val x = geometry.getDouble("plotX")
                val y = geometry.getDouble("plotY")
                val width = geometry.getDouble("plotWidth")
                val height = geometry.getDouble("plotHeight")
                require(listOf(x, y, width, height).all { it.isFinite() } && x >= 0 && y >= 0 && width >= 1 && height >= 1 &&
                    x + width <= job.width + 0.5 && y + height <= job.height + 0.5) { "mobile.chart.geometry_invalid" }
                job.plot = Rect(floor(x * rasterScale).toInt(), floor(y * rasterScale).toInt(),
                    minOf(job.width, ceil((x + width) * rasterScale).toInt()),
                    minOf(job.height, ceil((y + height) * rasterScale).toInt()))
                guard = "draw"
                bitmap = Bitmap.createBitmap(job.width, job.height, Bitmap.Config.ARGB_8888)
                val canvas = Canvas(bitmap)
                canvas.drawColor(Color.WHITE)
                view.draw(canvas)
                check(valid(job)) { "mobile.chart.scope_changed" }
                diagnostic(job, "capture", "accepted", geometry)
                val result = job.result
                check(result.outcome.compareAndSet(null, Outcome(bitmap, null))) { "mobile.chart.capture_failed" }
                result.done.countDown()
                bitmap = null
            } catch (_: OutOfMemoryError) {
                diagnostic(job, "capture", guard, geometry)
                finish(job, error = "mobile.chart.memory_limit")
            }
            catch (error: Exception) {
                diagnostic(job, "capture", guard, geometry)
                finish(job, error = error.message?.takeIf { it.startsWith("mobile.chart.") } ?: "mobile.chart.capture_failed")
            } finally { bitmap?.recycle() }
        }
    }

    private fun finish(job: Job, bitmap: Bitmap? = null, error: String? = null) {
        check(Looper.myLooper() == Looper.getMainLooper())
        val result = job.result
        if (result.outcome.get() != null) { bitmap?.recycle(); destroy(job); return }
        val destroyed = destroy(job)
        val outcome = if (destroyed) Outcome(bitmap, error) else Outcome(null, "mobile.chart.cleanup_failed")
        if (!result.outcome.compareAndSet(null, outcome) || !destroyed) bitmap?.recycle()
        result.done.countDown()
    }
    private fun abortFromWorker(job: Job, code: String) {
        job.cancelled.set(true)
        val result = job.result
        if (result.outcome.compareAndSet(null, Outcome(null, code))) result.done.countDown()
        main.post { destroy(job) }
    }
    private fun destroy(job: Job): Boolean {
        check(Looper.myLooper() == Looper.getMainLooper())
        main.removeCallbacksAndMessages(job)
        job.view?.let { view ->
            runCatching { view.stopLoading() }
            if (runCatching { view.destroy() }.isFailure) return false
            job.view = null
        }
        job.destroyed.set(true)
        if (job.workerFinished.get()) active.compareAndSet(job, null)
        return true
    }
    private fun layout(view: WebView, width: Int, height: Int) {
        view.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY))
        view.layout(0, 0, width, height)
    }
    private fun dimension(value: JSONObject, key: String, maximum: Int): Int {
        val number = value.get(key)
        require(number is Number && number.toDouble().isFinite() && number.toDouble() == number.toInt().toDouble() &&
            number.toInt() in 1..maximum) { "mobile.chart.pixel_limit" }
        return number.toInt()
    }
    private fun verifyPlotPixels(bitmap: Bitmap, plot: Rect, job: Job) {
        require(plot.width() > 0 && plot.height() > 0) { "mobile.chart.geometry_invalid" }
        val stepX = maxOf(1, plot.width() / 160)
        val stepY = maxOf(1, plot.height() / 160)
        var ink = 0
        var samples = 0
        val colors = mutableSetOf<Int>()
        for (y in plot.top until plot.bottom step stepY) for (x in plot.left until plot.right step stepX) {
            val pixel = bitmap.getPixel(x, y)
            samples++
            if (Color.alpha(pixel) > 200 && minOf(Color.red(pixel), Color.green(pixel), Color.blue(pixel)) < 210) ink++
            colors.add(pixel and 0x00f0f0f0)
        }
        val accepted = ink >= maxOf(24, samples / 1000) && colors.size >= 4
        val observed = JSONObject(job.diagnostic?.toString() ?: "{}")
            .put("plot_pixel_samples", samples).put("plot_pixel_ink", ink).put("plot_pixel_colors", colors.size)
        if (!accepted) observed.put("guard", "plot_pixels")
        publishDiagnostic(job, observed)
        check(accepted) { "mobile.chart.blank_capture" }
    }
    private fun viewportConfiguration(width: Int, height: Int) = """
        (function(){var ratio=Number(window.devicePixelRatio),meta=document.querySelector('meta[name="viewport"]');
        if(!meta||!Number.isFinite(ratio)||ratio<0.5||ratio>8)return JSON.stringify({valid:false,dpr:ratio});
        var scale=1/ratio;
        meta.setAttribute('content','width=$width,height=$height,initial-scale='+scale+
          ',minimum-scale='+scale+',maximum-scale='+scale+',user-scalable=no');
        return JSON.stringify({valid:true,dpr:ratio,requestedScale:scale});})()
    """.trimIndent()

    private fun diagnostic(job: Job, stage: String, guard: String, geometry: JSONObject) {
        val observed = JSONObject()
        for (key in GEOMETRY_FIELDS) {
            val number = geometry.opt(key)
            if (number is Number && number.toDouble().isFinite()) observed.put(key, number)
        }
        val view = job.view
        @Suppress("DEPRECATION")
        val nativeScale = view?.scale
        val value = JSONObject().put("stage", stage).put("guard", guard)
            .put("expected_width", job.width).put("expected_height", job.height)
            .put("native_width", view?.width ?: 0).put("native_height", view?.height ?: 0)
            .put("native_scale", nativeScale ?: JSONObject.NULL)
            .put("context_density", view?.resources?.displayMetrics?.density ?: JSONObject.NULL)
            .put("observed", observed)
        publishDiagnostic(job, value)
    }
    private fun publishDiagnostic(job: Job, value: JSONObject) {
        job.diagnostic = value
        if (isCurrent(job.scope)) lastGeometry = value
    }
    private fun decode(raw: String): JSONObject = JSONObject(JSONTokener(raw).nextValue() as String)
    private fun registration(raw: String): JSONObject {
        require(raw.length <= MAX_REQUEST_BYTES && raw.toByteArray(Charsets.UTF_8).size <= MAX_REQUEST_BYTES) {
            "mobile.chart.input_limit"
        }
        val parser = JSONTokener(raw)
        val value = parser.nextValue()
        require(value is JSONObject && parser.nextClean() == 0.toChar()) { "mobile.chart.registration_invalid" }
        require(value.opt("type") is String && value.getString("type") in TYPES && value.opt("data") is JSONObject) {
            "mobile.chart.registration_invalid"
        }
        for (name in listOf("id", "title", "prototype", "purpose", "limits")) require(
            value.opt(name) is String && value.getString(name).isNotBlank()) { "mobile.chart.registration_invalid" }
        val pending = ArrayDeque<Pair<Any, Int>>()
        pending.add(value to 0)
        var count = 0
        while (pending.isNotEmpty()) {
            val (item, depth) = pending.removeLast()
            require(depth <= 32 && ++count <= 20_000) { "mobile.chart.input_limit" }
            when (item) {
                is JSONObject -> item.keys().forEach { key ->
                    require(key.length <= 256 && key != "__proto__") { "mobile.chart.registration_invalid" }
                    pending.add(item.get(key) to depth + 1)
                }
                is JSONArray -> for (index in 0 until item.length()) pending.add(item.get(index) to depth + 1)
                is Number -> require(item.toDouble().isFinite()) { "mobile.chart.registration_invalid" }
            }
        }
        return value
    }
    private fun publicIssues(value: JSONArray?): JSONArray? {
        if (value == null) return null
        require(value.toString().toByteArray(Charsets.UTF_8).size <= 16 * 1024) { "mobile.chart.diagnostic_limit" }
        val result = JSONArray()
        for (index in 0 until value.length()) {
            val item = value.optJSONObject(index) ?: continue
            val path = item.opt("path") as? String ?: continue
            val rule = item.opt("rule") as? String ?: continue
            if (path.length <= 1000 && rule.length <= 1000) result.put(JSONObject().put("path", path).put("rule", rule))
        }
        return result
    }
    private fun failure(code: String, diagnostic: JSONObject? = null, issues: JSONArray? = null) = JSONObject().put("ok", false).put("error_code", code)
        .put("error", JSONObject().put("code", code).put("known_no_effect", true).put("outcome_unknown", false).also {
            if (diagnostic != null) it.put("diagnostic", diagnostic)
            if (issues != null) it.put("issues", issues)
        }).toString()
    private fun denied() = WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden",
        mapOf("Cache-Control" to "no-store"), ByteArrayInputStream(ByteArray(0)))
    private class BoundedPngOutput : OutputStream() {
        private val output = ByteArrayOutputStream()
        override fun write(value: Int) {
            check(output.size() < MAX_PNG_BYTES) { "mobile.chart.output_limit" }; output.write(value)
        }
        override fun write(bytes: ByteArray, offset: Int, count: Int) {
            check(count >= 0 && output.size().toLong() + count <= MAX_PNG_BYTES) { "mobile.chart.output_limit" }
            output.write(bytes, offset, count)
        }
        fun bytes(): ByteArray = output.toByteArray()
    }
    companion object {
        const val MAX_REQUEST_BYTES = 512 * 1024
        const val MAX_PNG_BYTES = 8 * 1024 * 1024
        const val MAX_WIDTH = 3200
        const val MAX_HEIGHT = 12000
        const val MAX_PIXELS = 8_000_000L
        const val TIMEOUT_MS = 20_000L
        private const val DOMAIN = "chart-renderer.yichen.invalid"
        private const val PAGE_URL = "https://$DOMAIN/assets/chart_renderer/index.html"
        private val GEOMETRY_FIELDS = setOf("x", "y", "width", "height", "scrollWidth", "scrollHeight", "viewport",
            "viewportHeight", "plotX", "plotY", "plotWidth", "plotHeight", "dpr", "visualWidth", "visualHeight", "visualScale",
            "documentWidth", "documentScrollWidth", "articleWidth", "articleScrollWidth", "requestedScale", "rasterScale",
            "leftError", "topError", "rightError", "bottomError", "visualRasterWidth", "visualRasterHeight",
            "dipViewportWidth", "dipViewportHeight", "maxRasterViewportWidth", "maxRasterViewportHeight",
            "minLayoutViewportWidth", "minLayoutViewportHeight", "maxLayoutViewportWidth", "maxLayoutViewportHeight",
            "rasterEdgesValid", "layoutMetadataValid", "documentMetadataValid", "visualMetadataValid")

        /** Chart edges have a subpixel budget; viewport metadata follows Android's integer DIP grid. */
        internal fun rasterMapping(value: JSONObject, width: Int, height: Int): JSONObject {
            val dpr = value.getDouble("dpr")
            val visualScale = value.getDouble("visualScale")
            val visualWidth = value.getDouble("visualWidth")
            val visualHeight = value.getDouble("visualHeight")
            require(width > 0 && height > 0 && dpr.isFinite() && dpr in 0.5..8.0 &&
                listOf(visualScale, visualWidth, visualHeight).all { it.isFinite() && it > 0 }) {
                "mobile.chart.geometry_invalid"
            }
            val scale = dpr * visualScale
            require(scale.isFinite() && scale > 0) { "mobile.chart.geometry_invalid" }
            val leftError = value.getDouble("x") * scale
            val topError = value.getDouble("y") * scale
            val rightError = (value.getDouble("x") + value.getDouble("width")) * scale - width
            val bottomError = (value.getDouble("y") + value.getDouble("height")) * scale - height
            val visualRasterWidth = visualWidth * scale
            val visualRasterHeight = visualHeight * scale
            val layoutWidth = value.getInt("viewport")
            val layoutHeight = value.getInt("viewportHeight")
            val rootFitsRaster = listOf(leftError, topError, rightError, bottomError).all { it.isFinite() && abs(it) < 0.5 }
            // ViewAndroid ceils px/dpr into DIP; Blink ceils that DIP size back into device pixels.
            // This bounds viewport metadata only, never the chart's stricter output-edge budget.
            val dipWidth = ceil(width / dpr)
            val dipHeight = ceil(height / dpr)
            val maxRasterWidth = ceil(dipWidth * dpr).toInt()
            val maxRasterHeight = ceil(dipHeight * dpr).toInt()
            val minLayoutWidth = floor(width / scale).toInt()
            val minLayoutHeight = floor(height / scale).toInt()
            val maxLayoutWidth = ceil(maxRasterWidth / scale).toInt()
            val maxLayoutHeight = ceil(maxRasterHeight / scale).toInt()
            val layoutRounded = layoutWidth in minLayoutWidth..maxLayoutWidth && layoutHeight in minLayoutHeight..maxLayoutHeight
            val documentWidth = value.getInt("documentWidth")
            val documentRounded = documentWidth in minLayoutWidth..maxLayoutWidth &&
                value.getInt("documentScrollWidth") in documentWidth..maxLayoutWidth
            val visualRounded = abs(visualWidth - layoutWidth) < 1.0 && abs(visualHeight - layoutHeight) < 1.0 &&
                visualRasterWidth.isFinite() && visualRasterHeight.isFinite() &&
                visualRasterWidth.roundToInt() in width..maxRasterWidth && visualRasterHeight.roundToInt() in height..maxRasterHeight
            return JSONObject().put("accepted", rootFitsRaster && layoutRounded && documentRounded && visualRounded).put("rasterScale", scale)
                .put("leftError", leftError).put("topError", topError).put("rightError", rightError).put("bottomError", bottomError)
                .put("visualRasterWidth", visualRasterWidth).put("visualRasterHeight", visualRasterHeight)
                .put("dipViewportWidth", dipWidth).put("dipViewportHeight", dipHeight)
                .put("maxRasterViewportWidth", maxRasterWidth).put("maxRasterViewportHeight", maxRasterHeight)
                .put("minLayoutViewportWidth", minLayoutWidth).put("minLayoutViewportHeight", minLayoutHeight)
                .put("maxLayoutViewportWidth", maxLayoutWidth).put("maxLayoutViewportHeight", maxLayoutHeight)
                .put("rasterEdgesValid", if (rootFitsRaster) 1 else 0).put("layoutMetadataValid", if (layoutRounded) 1 else 0)
                .put("documentMetadataValid", if (documentRounded) 1 else 0).put("visualMetadataValid", if (visualRounded) 1 else 0)
        }
        val TYPES = setOf("bar", "line", "pie", "waterfall", "timeline", "tree", "mindmap", "workflow",
            "architecture", "dataflow", "sequence", "class", "erd", "lifecycle", "text_custom", "text_reading", "table")
        private val ASSET_PATHS = setOf("index.html", "renderer.js", "vega.min.js", "vega-lite.min.js", "vega-embed.min.js")
            .mapTo(mutableSetOf()) { "/assets/chart_renderer/$it" }
    }
}
