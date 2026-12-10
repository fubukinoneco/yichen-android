package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.MutableContextWrapper
import android.graphics.Color
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.webkit.JsResult
import android.webkit.PermissionRequest
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.webkit.WebMessageCompat
import androidx.webkit.WebViewAssetLoader
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.security.MessageDigest
import java.time.LocalDate
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import kotlin.math.roundToInt

/** A local presentation surface. Identity, credentials and business ownership stay native. */
internal class ComponentWebSurface(
    context: Context,
    val module: String,
    displayPercent: Int,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val onFailure: (String) -> Unit,
    private val mode: String = "page",
    private val currentScope: () -> String? = { null },
    private val onPlanningActive: () -> Unit = {},
    private val authoredPage: ComponentPageSource? = null,
) {
    private val main = Handler(Looper.getMainLooper())
    private val wrappedContext = MutableContextWrapper(context.applicationContext)
    private val applicationContext = context.applicationContext
    private val pageOrigin = authoredPage?.origin ?: ORIGIN
    private val pending = mutableSetOf<String>()
    private val journalImages = JournalImageTickets()
    private var activity: Activity? = null
    private var closed = false
    private var destroyed = false
    private var percent = displayPercent
    private var epoch = 0L
    private var planningTarget: JSONObject? = null
    private var planningChange: PlanningChange? = null
    private var appForeground = false
    private var planningActive = false
    private var sidebarHeight: Int? = null
    private var sidebarHeightListener: ((Int) -> Unit)? = null
    private var planningHeader: JSONObject? = null
    private var inspirationHeader: JSONObject? = null
    private var inspirationHeaderScope: String? = null
    private var weatherRange: Pair<LocalDate, LocalDate>? = null
    private var colorDialog: AlertDialog? = null
    private class BackRequest(val epoch: Long, val scope: String?, val host: Activity?, val reply: (Boolean) -> Unit) {
        var timeout: Runnable? = null
        var recovering = false
    }
    private var backRequest: BackRequest? = null
    private var backDialog: AlertDialog? = null
    private val assetLoader = WebViewAssetLoader.Builder()
        .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(applicationContext)).build()
    val view: WebView = WebView(wrappedContext)
    val isClosed: Boolean get() = closed

    init {
        require(if (authoredPage == null) module in setOf("inspiration", "planning")
            else module == authoredPage.componentId && mode == "page")
        require(mode in setOf("page", "sidebar"))
        require(displayPercent in DISPLAY_LEVELS)
        view.setBackgroundColor(Color.WHITE)
        view.isSaveEnabled = false
        view.addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(view: View) { syncPlanningPresentation(); syncComponentPresentation() }
            override fun onViewDetachedFromWindow(view: View) { cancelBack(); syncPlanningPresentation(); syncComponentPresentation() }
        })
        if (mode == "sidebar") view.setOnTouchListener { touched, event ->
            when (event.actionMasked) {
                android.view.MotionEvent.ACTION_DOWN -> touched.parent?.requestDisallowInterceptTouchEvent(true)
                android.view.MotionEvent.ACTION_UP, android.view.MotionEvent.ACTION_CANCEL -> touched.parent?.requestDisallowInterceptTouchEvent(false)
            }
            false
        }
        view.settings.apply {
            javaScriptEnabled = true
            // Original planning view preferences are workspace-scoped, not credentials.
            domStorageEnabled = true
            if (authoredPage != null) blockNetworkLoads = true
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
            cacheMode = WebSettings.LOAD_NO_CACHE
            textZoom = systemTextZoom()
        }
        view.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView, url: String) {
                setDisplayPercent(percent)
                syncPlanningTimeZone()
                syncPlanningPresentation()
                syncComponentPresentation()
                syncPlanningWeather()
                planningHeader?.let { (activity as? MainActivity)?.updatePlanningHeader(it) }
                planningTarget?.let { openPlanningTarget(it) }
            }
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse {
                val uri = request.url
                if (authoredPage != null) {
                    if (currentScope() != authoredPage.scopeKey || request.method != "GET" ||
                        !isLocal(uri) || uri.query != null || uri.fragment != null) return denied()
                    if (authoredPage.journalReader && !request.isForMainFrame && uri.encodedPath.orEmpty().startsWith("/journal-image/"))
                        return journalImages.take(uri.encodedPath.orEmpty()) ?: denied()
                    if (uri.encodedPath == "/host/bridge.js") return runCatching {
                        WebResourceResponse("text/javascript", "UTF-8", 200, "OK",
                            mapOf("Cache-Control" to "no-store", "X-Content-Type-Options" to "nosniff"),
                            applicationContext.assets.open("components/page-host.js"))
                    }.getOrElse { denied() }
                    return authoredPage.resource(uri.encodedPath.orEmpty()) ?: denied()
                }
                if (request.method != "GET" || !isLocal(uri) || !uri.path.orEmpty().startsWith("/assets/components/")) {
                    return denied()
                }
                return assetLoader.shouldInterceptRequest(uri) ?: denied()
            }

            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
                !request.isForMainFrame || request.url.toString() != pageUrl()

            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                cancelBack()
                sidebarHeightListener = null
                closed = true
                epoch++
                pending.clear()
                (view.parent as? ViewGroup)?.removeView(view)
                view.destroy()
                destroyed = true
                onFailure("component.renderer.closed")
                return true
            }
        }
        view.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(request: PermissionRequest) { request.deny() }

            override fun onJsConfirm(view: WebView, url: String, message: String, result: JsResult): Boolean {
                val host = activity
                if (closed || host == null || host.isFinishing || !isLocal(Uri.parse(url))) {
                    result.cancel()
                    return true
                }
                AlertDialog.Builder(host).setMessage(message.take(4096))
                    .setNegativeButton(android.R.string.cancel) { _, _ -> result.cancel() }
                    .setPositiveButton(android.R.string.ok) { _, _ -> result.confirm() }
                    .setOnCancelListener { result.cancel() }.show()
                return true
            }
        }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            WebViewCompat.addWebMessageListener(view, "YichenComponentHost", setOf(pageOrigin)) {
                    _, message, origin, isMainFrame, reply ->
                if (closed || !isMainFrame || origin.toString().trimEnd('/') != pageOrigin ||
                    authoredPage != null && currentScope() != authoredPage.scopeKey ||
                    message.type != WebMessageCompat.TYPE_STRING) return@addWebMessageListener
                val text = message.data ?: return@addWebMessageListener
                if (text.length > 8 * 1024 * 1024) return@addWebMessageListener
                val request = try { JSONObject(text) } catch (_: Exception) { return@addWebMessageListener }
                val id = request.optString("id")
                val operation = request.optString("operation")
                val payload = request.optJSONObject("payload")
                if (request.keys().asSequence().toSet() != setOf("id", "operation", "payload") ||
                    !CALL_ID.matches(id) || !OPERATION.matches(operation) || payload == null ||
                    pending.size >= 32 || !pending.add(id)) return@addWebMessageListener
                val requestEpoch = epoch
                val requestScope = currentScope()
                fun postResponse(encode: () -> String) {
                    main.post {
                        if (closed || requestEpoch != epoch || !pending.remove(id)) return@post
                        if (requestScope != currentScope()) {
                            // End the live planning view's wait without exposing a result from the old scope.
                            if (module == "planning" && (operation == "presentation.change_snapshot" ||
                                operation == "presentation.sidebar" || operation == "presentation.open")) {
                                reply.postMessage(errorResponse(id, "component.scope_changed"))
                            }
                            return@post
                        }
                        reply.postMessage(encode())
                    }
                }
                try {
                    dispatch(operation, payload) { result, error ->
                        if (module == "inspiration" && operation == "file_picker.select_images" && result != null) {
                            try {
                                imageReplyExecutor.execute {
                                    val serialized = encodeResponse(id, result, error)
                                    postResponse { serialized }
                                }
                            } catch (_: RejectedExecutionException) {
                                postResponse { errorResponse(id, "component.host.operation_failed") }
                            }
                        } else {
                            postResponse { encodeResponse(id, result, error) }
                        }
                    }
                } catch (_: Exception) {
                    pending.remove(id)
                    reply.postMessage(errorResponse(id, "component.host.operation_failed"))
                }
            }
            view.loadUrl(pageUrl())
        } else {
            closed = true
            onFailure("component.webview.update_required")
        }
    }

    fun attach(host: Activity) {
        if (closed) return
        if (activity !== host) cancelBack()
        activity = host
        wrappedContext.baseContext = host
        view.onResume()
        syncSystemTextZoom()
        syncPlanningTimeZone()
        syncPlanningPresentation()
        syncComponentPresentation()
        syncPlanningWeather()
        if (mode == "page") planningHeader?.let { (host as? MainActivity)?.updatePlanningHeader(it) }
    }

    fun detach() {
        journalImages.clear()
        cancelBack()
        colorDialog?.dismiss(); colorDialog = null
        sidebarHeightListener = null
        activity = null
        wrappedContext.baseContext = applicationContext
        syncPlanningPresentation()
        syncComponentPresentation()
        if (!closed) view.onPause()
    }

    fun publishJournalImage(bytes: ByteArray, mime: String): String? {
        if (authoredPage?.journalReader != true || currentScope() != authoredPage.scopeKey ||
            closed || !appForeground || activity?.isFinishing != false || !view.isShown || !view.isAttachedToWindow) return null
        return journalImages.put(bytes, mime)
    }

    fun setDisplayPercent(value: Int) {
        require(value in DISPLAY_LEVELS)
        percent = value
        syncSystemTextZoom()
        if (!closed) view.evaluateJavascript("window.yichenDisplayPercent=$value; window.yichenComponent?.setDisplayPercent($value)", null)
    }

    fun handleBack(onResult: (Boolean) -> Unit): Boolean {
        if (closed || (module != "planning" && authoredPage?.journalReader != true) || mode != "page") return false
        if (backRequest != null) return true
        val request = BackRequest(epoch, currentScope(), activity, onResult)
        backRequest = request
        if (!backCurrent(request)) { finishBack(request, true); return true }
        request.timeout = Runnable { if (backRequest === request) recoverBack(request) }
        main.postDelayed(checkNotNull(request.timeout), BACK_TIMEOUT_MS)
        try { view.evaluateJavascript("""
            (() => {
              try {
                const port = window.yichenComponent;
                if (!port || typeof port.handleBack !== 'function') return {state:'unknown'};
                const handled = port.handleBack();
                return {state:handled === true ? 'handled' : handled === false ? 'empty' : 'unknown'};
              } catch (_) { return {state:'unknown'}; }
            })()
        """.trimIndent()) { raw ->
            if (backRequest !== request) return@evaluateJavascript
            if (request.recovering) return@evaluateJavascript
            if (!backCurrent(request)) { finishBack(request, true); return@evaluateJavascript }
            when (try { JSONObject(raw).optString("state") } catch (_: Exception) { "unknown" }) {
                "handled" -> finishBack(request, true)
                "empty" -> finishBack(request, false)
                else -> recoverBack(request)
            }
        } } catch (_: Exception) { recoverBack(request) }
        return true
    }

    private fun backCurrent(request: BackRequest) = !closed && request.epoch == epoch &&
        request.scope == currentScope() && request.host === activity && appForeground &&
        activity?.isFinishing == false && view.isAttachedToWindow && view.isShown

    private fun recoverBack(request: BackRequest) {
        if (backRequest !== request) return
        request.recovering = true
        request.timeout?.let(main::removeCallbacks); request.timeout = null
        if (!backCurrent(request)) { finishBack(request, true); return }
        if (backDialog != null) return
        val host = activity ?: run { finishBack(request, true); return }
        val dialog = AlertDialog.Builder(host).setMessage(R.string.ui_b_back_unknown)
            .setNegativeButton(R.string.ui_b_back_stay) { _, _ -> finishBack(request, true) }
            .setPositiveButton(R.string.ui_b_back_leave) { _, _ -> finishBack(request, !backCurrent(request)) }
            .setOnCancelListener { finishBack(request, true) }.create()
        backDialog = dialog
        dialog.setOnDismissListener { if (backRequest === request) finishBack(request, true) }
        dialog.show()
    }

    private fun finishBack(request: BackRequest, handled: Boolean) {
        if (backRequest !== request) return
        backRequest = null
        request.timeout?.let(main::removeCallbacks)
        val dialog = backDialog; backDialog = null; dialog?.dismiss()
        request.reply(handled)
    }

    private fun cancelBack() { backRequest?.let { finishBack(it, true) } }

    private fun systemTextZoom(): Int {
        val scale = view.resources.configuration.fontScale
        return if (scale.isFinite() && scale > 0f) (scale * 100).roundToInt().coerceAtLeast(1) else 100
    }

    private fun syncSystemTextZoom() { if (!closed) view.settings.textZoom = systemTextZoom() }

    private fun dispatch(operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
        if (authoredPage != null) {
            if (currentScope() != authoredPage.scopeKey || operation !in authoredPage.apis) {
                reply(null, "component.page.api_not_declared"); return
            }
            if (operation.startsWith("journal.") && (authoredPage.componentId != "user.journal" ||
                !appForeground || activity?.isFinishing != false || !view.isAttachedToWindow || !view.isShown)) {
                reply(null, "component.page.journal_foreground_required"); return
            }
            if (operation == "journal.reader.fullscreen" && authoredPage.journalReader) {
                if (payload.keys().asSequence().toSet() != setOf("active") || payload.opt("active") !is Boolean) {
                    reply(null, "component.invalid_payload"); return
                }
                val host = activity as? MainActivity
                if (host?.journalVisible() != true) { reply(null, "component.scope_changed"); return }
                host.expandJournalReader(payload.getBoolean("active")); reply(JSONObject(), null); return
            }
            invoke(operation, payload, reply)
            return
        }
        if (operation == "presentation.header" && module == "inspiration") {
            val host = activity as? MainActivity
            val scope = currentScope()
            if (mode != "page" || host == null || scope == null || !appForeground ||
                !view.isAttachedToWindow || !view.isShown) {
                reply(null, "component.invalid_projection_surface"); return
            }
            val stages = payload.optJSONArray("stages")
            val expected = listOf("setup" to "模板设置", "results" to "中间结果", "combine" to "组合")
            if (payload.keys().asSequence().toSet() != setOf("selectedStage", "stages") ||
                payload.optString("selectedStage") !in expected.map { it.first } || stages?.length() != 3 ||
                expected.withIndex().any { (index, stage) ->
                    val item = stages?.optJSONObject(index)
                    item == null || item.keys().asSequence().toSet() != setOf("id", "label", "enabled") ||
                        item.optString("id") != stage.first || item.optString("label") != stage.second ||
                        item.opt("enabled") !is Boolean || index < 2 && !item.optBoolean("enabled")
                }) {
                reply(null, "component.invalid_payload"); return
            }
            inspirationHeader = JSONObject(payload.toString()); inspirationHeaderScope = scope
            host.updateInspirationHeader(payload)
            reply(JSONObject(), null)
            return
        }
        if (operation in setOf("presentation.header", "presentation.pick_color", "presentation.weather_snapshot",
                "presentation.weather_refresh", "presentation.weather_calendar_open")) {
            val host = activity as? MainActivity
            if (module != "planning" || host == null || currentScope() == null || !planningActive ||
                operation !in setOf("presentation.weather_snapshot", "presentation.weather_refresh") && mode != "page") {
                reply(null, "component.invalid_projection_surface"); return
            }
            when (operation) {
                "presentation.header" -> {
                    if (payload.keys().asSequence().toSet() != setOf("view", "newKind", "title") ||
                        payload.optString("view") !in setOf("calendar", "tasks", "plans", "finance", "archive") ||
                        payload.optString("newKind") !in setOf("event", "task", "record", "budget") ||
                        payload.opt("title") !is String || payload.getString("title").length !in 1..40) {
                        reply(null, "component.invalid_payload"); return
                    }
                    planningHeader = JSONObject(payload.toString()); host.updatePlanningHeader(payload)
                    reply(JSONObject(), null)
                }
                "presentation.weather_snapshot", "presentation.weather_refresh", "presentation.weather_calendar_open" -> {
                    val range = planningWeatherRange(payload)
                    if (range == null) { reply(null, "component.invalid_payload"); return }
                    weatherRange = range
                    host.loadPlanningWeatherRange(range.first, range.second)
                    if (operation == "presentation.weather_refresh") host.refreshPlanningWeather()
                    if (operation == "presentation.weather_calendar_open") host.openCalendarWeather()
                    reply(host.planningWeatherSnapshot(range.first, range.second), null)
                }
                "presentation.pick_color" -> {
                    val color = MobileColorPicker.parse(payload.opt("color") as? String)
                    if (payload.keys().asSequence().toSet() != setOf("color") || color == null) {
                        reply(null, "component.invalid_payload"); return
                    }
                    if (colorDialog != null) { reply(null, "component.presentation_busy"); return }
                    val source = currentScope(); val ticket = epoch
                    colorDialog = host.pickPlanningColor(color, {
                        !closed && ticket == epoch && source == currentScope() && planningActive && activity === host
                    }) { selected ->
                        colorDialog = null
                        val hex = selected?.let { String.format(java.util.Locale.ROOT, "#%06X", it) }
                        reply(JSONObject().put("color", hex ?: JSONObject.NULL), null)
                    }
                }
            }
        } else if (operation == "presentation.analysis" &&
            (module != "planning" || mode != "page" || !planningActive || currentScope() == null)) {
            reply(null, "planning.analysis_unavailable")
        } else if (mode == "sidebar" && module == "planning" && operation == "presentation.sidebar_height") {
            val height = sidebarProjectionHeightPixels(payload.opt("height"), view.resources.displayMetrics.density)
            if (payload.keys().asSequence().toSet() != setOf("height") || height == null) {
                reply(null, "component.invalid_projection_height"); return
            }
            if (height != sidebarHeight) {
                sidebarHeight = height
                sidebarHeightListener?.invoke(height)
            }
            reply(JSONObject(), null)
        } else if (operation == "presentation.sidebar_height") {
            reply(null, "component.invalid_projection_surface")
        } else if (mode == "sidebar" && operation == "presentation.scroll_intercept") {
            if (payload.keys().asSequence().toSet() != setOf("disallow") || payload.opt("disallow") !is Boolean) {
                reply(null, "component.invalid_gesture"); return
            }
            // Presentation-only gesture handoff; no identity, storage or business operation.
            view.parent?.requestDisallowInterceptTouchEvent(payload.getBoolean("disallow"))
            reply(JSONObject(), null)
        } else invoke(operation, payload, reply)
    }

    fun refresh() {
        syncPlanningTimeZone()
        syncPlanningWeather()
        if (!closed) view.evaluateJavascript("window.yichenComponent?.refresh?.()", null)
    }

    fun setSidebarHeightListener(listener: ((Int) -> Unit)?) {
        require(module == "planning" && mode == "sidebar")
        sidebarHeightListener = if (closed) null else listener
        sidebarHeight?.let { sidebarHeightListener?.invoke(it) }
    }

    fun setForeground(value: Boolean) {
        if (!value) journalImages.clear()
        if (!value) cancelBack()
        appForeground = value
        syncPlanningPresentation()
        syncComponentPresentation()
    }

    fun planningChanged(value: PlanningChange) {
        if (closed || module != "planning" || value.scopeKey != currentScope()) return
        if (value.changeCursor <= (planningChange?.changeCursor ?: -1L)) return
        planningChange = value
        syncPlanningPresentation()
    }

    private fun syncPlanningPresentation() {
        if (closed || module != "planning") return
        val active = appForeground && activity != null && view.isAttachedToWindow && view.isShown && currentScope() != null
        val becameActive = active && !planningActive
        planningActive = active
        if (!active) { colorDialog?.dismiss(); colorDialog = null }
        val change = planningChange?.takeIf { it.scopeKey == currentScope() }
        val event = change?.presentationValue()?.toString() ?: "undefined"
        // The same runtime receives real host cursors; neither the root nor editor drafts are replaced.
        view.evaluateJavascript("window.yichenPlanningForeground=$active; window.yichenComponent?.setForeground?.($active); " +
            "window.yichenPlanningChange=$event; if($active && window.yichenPlanningChange) " +
            "window.yichenComponent?.planningChanged?.(window.yichenPlanningChange)", null)
        if (becameActive) {
            onPlanningActive()
            refresh()
        }
    }

    fun syncPlanningTimeZone() {
        if (closed || module != "planning") return
        val zone = JSONObject.quote(java.util.TimeZone.getDefault().id)
        view.evaluateJavascript("window.yichenPlanningTimeZone=$zone; window.yichenComponent?.setTimeZone?.($zone)", null)
    }

    fun openPlanningView(value: String) {
        require(module == "planning" && mode == "page" && value in setOf("calendar", "tasks", "plans", "finance", "archive"))
        openPlanningTarget(JSONObject().put("view", value))
    }

    fun createPlanningItem() {
        if (!closed && module == "planning" && mode == "page" && planningActive && currentScope() != null)
            view.evaluateJavascript("window.yichenComponent?.createPlanningItem?.()", null)
    }

    fun visibilityChanged() {
        if (!view.isShown) journalImages.clear()
        syncPlanningPresentation(); syncPlanningWeather(); syncComponentPresentation()
    }

    fun openInspirationStage(stage: String) {
        require(authoredPage == null && module == "inspiration" && mode == "page" && stage in setOf("setup", "results", "combine"))
        if (closed || !appForeground || activity == null || currentScope() == null ||
            !view.isAttachedToWindow || !view.isShown) return
        // The view owns selection and business guards; the host never saves a second stage.
        view.evaluateJavascript("window.yichenComponent?.setStage?.(${JSONObject.quote(stage)})", null)
    }

    private fun syncComponentPresentation() {
        if (closed || module == "planning") return
        val active = appForeground && activity != null && view.isAttachedToWindow && view.isShown && currentScope() != null
        // This notification changes rendering subscriptions, never task ownership.
        view.evaluateJavascript("window.yichenComponentForeground=$active; window.yichenComponent?.setForeground?.($active)", null)
        if (active && module == "inspiration" && authoredPage == null && mode == "page" &&
            inspirationHeaderScope == currentScope()) {
            inspirationHeader?.let { (activity as? MainActivity)?.updateInspirationHeader(it) }
        }
    }

    fun weatherChanged() {
        if (closed || module != "planning") return
        syncPlanningWeather()
    }

    private fun syncPlanningWeather() {
        if (closed || module != "planning" || !planningActive) return
        val host = activity as? MainActivity ?: return
        val range = weatherRange ?: (LocalDate.now().let { it to it.plusDays(7) })
        host.loadPlanningWeatherRange(range.first, range.second)
        val value = host.planningWeatherSnapshot(range.first, range.second)
        view.evaluateJavascript("window.yichenPlanningWeather=$value; window.yichenComponent?.setWeather?.(window.yichenPlanningWeather)", null)
    }

    fun openPlanningTarget(value: JSONObject) {
        require(module == "planning" && mode == "page")
        planningTarget = PlanningNavigation.normalizeLegacyTarget(value)
        if (!closed) view.evaluateJavascript("window.yichenPlanningTarget=$planningTarget; window.yichenComponent?.openPlanningTarget?.(window.yichenPlanningTarget)", null)
    }

    fun dispose() {
        journalImages.clear()
        if (destroyed) return
        cancelBack()
        colorDialog?.dismiss(); colorDialog = null
        sidebarHeightListener = null
        epoch++
        pending.clear()
        closed = true
        activity = null
        wrappedContext.baseContext = applicationContext
        (view.parent as? ViewGroup)?.removeView(view)
        view.destroy()
        destroyed = true
    }

    private fun pageUrl(): String = authoredPage?.let { "${it.origin}/page/${it.entry}" }
        ?: "$ORIGIN/assets/components/index.html?module=$module&display=$percent&mode=$mode"

    private fun isLocal(uri: Uri): Boolean = uri.scheme == "https" && uri.host == Uri.parse(pageOrigin).host &&
        uri.port == -1 && uri.userInfo == null

    private fun denied(): WebResourceResponse = WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden",
        mapOf("Cache-Control" to "no-store"), ByteArrayInputStream(ByteArray(0)))

    private fun errorResponse(id: String, code: String): String =
        JSONObject().put("id", id).put("ok", false).put("error", code).toString()

    private fun encodeResponse(id: String, result: JSONObject?, error: String?): String {
        if (error != null || result == null) return errorResponse(id,
            error?.takeIf { ERROR_CODE.matches(it) } ?: "component.host.operation_failed")
        val serialized = JSONObject().put("id", id).put("ok", true).put("result", result).toString()
            ?: return errorResponse(id, "component.host.operation_failed")
        return if (serialized.length <= 8 * 1024 * 1024) serialized
            else errorResponse(id, "component.host.response_too_large")
    }

    companion object {
        private const val ORIGIN = "https://appassets.androidplatform.net"
        private const val BACK_TIMEOUT_MS = 2500L
        private val DISPLAY_LEVELS = setOf(50, 75, 100, 125, 150)
        private val CALL_ID = Regex("call-[1-9][0-9]{0,15}")
        private val OPERATION = Regex("[a-z][a-z0-9_.]{1,95}")
        private val ERROR_CODE = Regex("[A-Za-z0-9_.-]{1,120}")
        private val imageReplyExecutor = ThreadPoolExecutor(0, 1, 30L, TimeUnit.SECONDS,
            ArrayBlockingQueue(32), { task -> Thread(task, "yichen-component-image-reply") })
    }
}

/** Frozen bytes supplied by the authenticated native store, never by page JavaScript. */
internal class ComponentPageSource private constructor(
    val componentId: String,
    val scopeKey: String,
    val publicationRef: String,
    val entry: String,
    val apis: Set<String>,
    val origin: String,
    val journalReader: Boolean,
    private val files: Map<String, ByteArray>,
) {
    fun resource(encodedPath: String): WebResourceResponse? {
        if (!encodedPath.startsWith("/page/")) return null
        val name = encodedPath.removePrefix("/page/")
        if (!PATH.matches(name)) return null
        val bytes = files[name] ?: return null
        val mime = when (name.substringAfterLast('.')) {
            "html" -> "text/html"
            "css" -> "text/css"
            "js" -> "text/javascript"
            else -> return null
        }
        return WebResourceResponse(mime, "UTF-8", 200, "OK", mapOf(
            "Cache-Control" to "no-store", "X-Content-Type-Options" to "nosniff",
            "Content-Security-Policy" to "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
                "connect-src 'none'; img-src " + (if (journalReader) "'self'" else "'none'") +
                "; font-src 'none'; worker-src 'none'; frame-src 'none'; " +
                "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        ), ByteArrayInputStream(bytes))
    }

    companion object {
        private val ID = Regex("user\\.[a-z][a-z0-9_]{0,47}(?:\\.[a-z][a-z0-9_]{0,47}){0,3}")
        private val PATH = Regex("[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*\\.(?:html|css|js)")
        private val APIS = setOf("workbench.task.submit", "workbench.task.get", "workbench.task.cancel",
            "workbench.terminal_report.pull", "workbench.terminal_report.ack")
        private val JOURNAL_APIS = setOf("journal.storage.status", "journal.storage.choose", "journal.entries.list",
            "journal.entries.open", "journal.entries.save", "journal.entries.delete", "journal.entries.recover",
            "journal.entries.read_page", "journal.sources.pick", "journal.sources.discard", "journal.sources.order",
            "journal.sources.image", "journal.entries.organize", "journal.reader.fullscreen")
        private val LOAD_ERROR = Regex("component\\.page\\.[a-z][a-z0-9_]{0,48}")

        fun loadError(value: JSONObject): String? {
            if (!value.has("_host_error")) return null
            val code = value.optJSONObject("_host_error")?.opt("code") as? String
            return code?.takeIf(LOAD_ERROR::matches) ?: "component.page.source_invalid"
        }

        fun fromJson(value: JSONObject, scopeKey: String): ComponentPageSource {
            require(scopeKey.isNotBlank())
            val requiredKeys = setOf("component_id", "publication_ref", "manifest", "files")
            require(value.keys().asSequence().toSet() in setOf(requiredKeys, requiredKeys + "journal_reader"))
            val journalReader = value.opt("journal_reader") == true && value.optString("component_id") == "user.journal"
            val id = value.getString("component_id")
            val publication = value.getString("publication_ref")
            require(ID.matches(id) && Regex("page:[0-9a-f]{64}").matches(publication))
            val manifest = value.getJSONObject("manifest")
            val manifestKeys = manifest.keys().asSequence().toSet()
            val required = setOf("schema_version", "component_id", "title", "entry", "apis")
            require(manifestKeys.containsAll(required) && (manifestKeys - required - "icon").isEmpty())
            if (manifest.has("icon")) require(manifest.opt("icon") is String && manifest.getString("icon") in
                setOf("file", "notebook", "lightbulb", "calendar", "check", "layers"))
            require(manifest.opt("schema_version") == 1 && manifest.getString("component_id") == id)
            val title = manifest.getString("title")
            require(title.codePointCount(0, title.length) in 1..64 && title == title.trim() &&
                title.none { it.code < 32 || it.code in 127..159 })
            val list = manifest.getJSONArray("apis")
            val apis = (0 until list.length()).map { list.getString(it) }
            require(apis.size == apis.toSet().size && (APIS + if (id == "user.journal") JOURNAL_APIS else emptySet()).containsAll(apis))
            val source = value.getJSONObject("files")
            require(source.length() in 1..16)
            var total = 0
            val names = mutableSetOf<String>()
            val files = source.keys().asSequence().associateWith { name ->
                require(name.length <= 160 && PATH.matches(name) && names.add(name.lowercase(java.util.Locale.ROOT)))
                require(source.opt(name) is String)
                val content = source.getString(name)
                require(!content.contains('\u0000'))
                val bytes = content.toByteArray(Charsets.UTF_8)
                require(bytes.size <= 256 * 1024)
                total += bytes.size
                require(total <= 1024 * 1024)
                bytes
            }
            val entry = manifest.getString("entry")
            require(entry.endsWith(".html") && files.containsKey(entry))
            val key = "$scopeKey\u0000$id\u0000$publication".toByteArray(Charsets.UTF_8)
            val digest = MessageDigest.getInstance("SHA-256").digest(key).joinToString("") { "%02x".format(it) }
            val origin = "https://page-${digest.take(32)}.${digest.drop(32)}.components.yichen.invalid"
            return ComponentPageSource(id, scopeKey, publication, entry, apis.toSet(), origin, journalReader, files)
        }
    }
}

internal fun sidebarProjectionHeightPixels(value: Any?, density: Float): Int? {
    val height = (value as? Number)?.toDouble() ?: return null
    if (!height.isFinite() || height <= 0 || height > 4096 || !density.isFinite() || density <= 0) return null
    return kotlin.math.ceil(height * density).toInt()
}

internal fun planningWeatherRange(value: JSONObject): Pair<LocalDate, LocalDate>? = runCatching {
    if (value.length() == 0) return@runCatching LocalDate.now().let { it to it.plusDays(7) }
    require(value.keys().asSequence().toSet() == setOf("from", "through"))
    require(value.opt("from") is String && value.opt("through") is String)
    val from = LocalDate.parse(value.getString("from")); val through = LocalDate.parse(value.getString("through"))
    MobileWeatherStore.requireRange(from, through)
    from to through
}.getOrNull()
