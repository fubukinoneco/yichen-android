package com.yichen.android

import android.app.Instrumentation
import android.app.UiAutomation
import android.graphics.Bitmap
import android.graphics.Rect
import android.os.SystemClock
import android.view.ViewGroup
import android.view.WindowInsets
import android.webkit.WebView
import android.widget.FrameLayout
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.io.File
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/** Actual production WebView/source/SDK, isolated materials and a synthetic native transport only. */
internal object AuthoredComponentPageProbe {
    private const val COMPONENT = "user.authored_page_probe"
    private const val GET = "workbench.task.get"
    private const val TASK = "TEST_ONLY_NOT_A_REAL_WORKBENCH_EXECUTION"
    private const val NEGATIVE_OBSERVATION_MS = 600L

    private data class NativeCall(val operation: String, val payload: JSONObject)

    fun verify(activity: MaintenanceFixtureActivity, instrumentation: Instrumentation,
        report: JSONObject, evidence: File) {
        fun <T> main(block: () -> T): T {
            val value = AtomicReference<T>()
            val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync {
                try { value.set(block()) } catch (error: Throwable) { failure.set(error) }
            }
            failure.get()?.let { throw it }
            return value.get()
        }
        fun js(view: WebView, code: String): Any? {
            val ready = CountDownLatch(1)
            val answer = AtomicReference<String>()
            main { view.evaluateJavascript(code) { answer.set(it); ready.countDown() } }
            check(ready.await(8, TimeUnit.SECONDS)) { "fixture_authored_javascript_timeout" }
            val value = JSONTokener(answer.get() ?: "null").nextValue()
            return if (value == JSONObject.NULL) null else value
        }
        fun await(code: String, condition: () -> Boolean) {
            val deadline = SystemClock.elapsedRealtime() + 15_000L
            while (!condition()) {
                check(SystemClock.elapsedRealtime() < deadline) { "fixture_authored_$code" }
                SystemClock.sleep(80)
            }
        }

        val result = JSONObject().put("passed", false).put("paid_calls", 0)
            .put("registered_identity_opened", false).put("user_content_read", false)
            .put("business_task_owner_called", false).put("synthetic_native_transport", true)
            .put("synthetic_scope_and_publication", true)
            .put("coverage", "actual_production_webview_and_sdk_not_workbench_business_completion")
            .put("surface_class", ComponentWebSurface::class.java.name)
            .put("source_class", ComponentPageSource::class.java.name)
            .put("production_source", "app/src/main/java/com/yichen/android/ComponentWebSurface.kt")
        report.put("authored_component_pages", result)
        val originalScope = "TEST_ONLY_AUTHORED_PAGE:${UUID.randomUUID()}:epoch-1"
        val scope = AtomicReference<String?>(originalScope)
        val source = ComponentPageSource.fromJson(materials(), originalScope)
        val calls = mutableListOf<NativeCall>()
        val failures = mutableListOf<String>()
        var heldReply: ((JSONObject?, String?) -> Unit)? = null
        val container = main { activity.findViewById<ViewGroup>(android.R.id.content) }
        val original = main { (0 until container.childCount).map {
            container.getChildAt(it) to container.getChildAt(it).layoutParams } }
        val holder = main {
            FrameLayout(activity).apply {
                setOnApplyWindowInsetsListener { host, insets ->
                    val safe = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                    host.setPadding(safe.left, safe.top, safe.right, safe.bottom)
                    insets
                }
                container.removeAllViews()
                container.addView(this, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT))
                requestApplyInsets()
            }
        }
        var surface: ComponentWebSurface? = null
        try {
            val active = main {
                ComponentWebSurface(activity, COMPONENT, 100, { operation, payload, reply ->
                    // Copy the original payload before any synthetic response. No owner, bridge,
                    // credentials or real execution port is constructed by this fixture.
                    calls.add(NativeCall(operation, JSONObject(payload.toString())))
                    when {
                        operation != GET -> reply(null, "component.probe.unexpected_native_operation")
                        payload.optString("marker") == "held" -> heldReply = reply
                        payload.optString("marker") == "boot" -> reply(JSONObject()
                            .put("synthetic_transport", true).put("echo", JSONObject(payload.toString())), null)
                        else -> reply(null, "component.probe.unexpected_native_payload")
                    }
                }, { failures.add(it) }, currentScope = { scope.get() }, authoredPage = source).also {
                    surface = it
                    check(!it.isClosed && failures.isEmpty()) { "fixture_authored_surface_unavailable" }
                    check(it.view.settings.blockNetworkLoads && !it.view.settings.allowFileAccess &&
                        !it.view.settings.allowContentAccess) { "fixture_authored_network_prevention_missing" }
                    it.attach(activity)
                    holder.addView(it.view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT))
                    it.setForeground(true)
                    it.visibilityChanged()
                }
            }
            val web = active.view
            fun snapshot(): JSONObject = js(web, "window.authoredProbe?.snapshot()") as? JSONObject ?: JSONObject()
            await("page_or_actual_sdk_not_loaded") { snapshot().optBoolean("ready") }
            check(main { failures.isEmpty() && calls.size == 1 && calls.single().operation == GET }) {
                "fixture_authored_boot_transport_invalid"
            }
            val originalPayload = main { calls.single().payload }
            check(originalPayload.keys().asSequence().toSet() == setOf("execution_ref", "marker", "opaque", "values") &&
                originalPayload.getString("execution_ref") == TASK && originalPayload.getString("marker") == "boot" &&
                originalPayload.getJSONObject("opaque").getString("text") == "original-page-payload" &&
                originalPayload.getJSONObject("opaque").getInt("n") == 7 &&
                originalPayload.getJSONArray("values").getInt(0) == 3 &&
                originalPayload.getJSONArray("values").getInt(1) == 1) { "fixture_authored_original_payload_changed" }
            val rendered = js(web, "window.authoredProbe.rendered()") as JSONObject
            check(rendered.optBoolean("readable") && rendered.optBoolean("local_style_loaded") &&
                rendered.optBoolean("actual_sdk_reply") && rendered.optBoolean("same_origin")) {
                "fixture_authored_resource_or_readable_render_missing"
            }
            result.put("resource_and_render", rendered).put("network_prevented_before_attempts", true)
                .put("real_webmessage_original_payload", JSONObject(originalPayload.toString()))
            val frame = MaintenanceNativeFrames.await(instrumentation, web, "authored-component-loaded")
            result.put("frame", frame).put("screenshot", capture(instrumentation,
                main { val point = IntArray(2); web.getLocationOnScreen(point)
                    Rect(point[0], point[1], point[0] + web.width, point[1] + web.height) },
                File(evidence, "authored-component-loaded.png")))

            check(js(web, "window.authoredProbe.attemptBlockedOperations(); true") == true)
            await("csp_or_undeclared_api_not_rejected") {
                val security = snapshot().optJSONObject("security") ?: JSONObject()
                security.optString("fetch") == "rejected" && security.optString("script") == "rejected" &&
                    security.optString("undeclared") == "component.page.api_not_declared" &&
                    security.optBoolean("connect_violation") && security.optBoolean("script_violation") &&
                    security.optBoolean("frame_violation")
            }
            val blocked = snapshot().getJSONObject("security")
            check(!blocked.optBoolean("inline_executed") && !blocked.optBoolean("frame_executed") &&
                main { calls.size == 1 }) { "fixture_authored_forbidden_operation_reached_transport" }
            result.put("actual_csp_and_undeclared_api", blocked)

            check(js(web, "window.authoredProbe.keepDraft(); true") == true)
            val beforeHide = main { calls.size }
            main { active.setForeground(false) }
            await("hidden_foreground_notification_missing") { snapshot().optString("foreground") == "false" }
            main {
                active.detach()
                holder.removeView(web)
            }
            instrumentation.waitForIdleSync()
            check(main { !web.isAttachedToWindow && calls.size == beforeHide && !active.isClosed }) {
                "fixture_authored_hide_cancelled_or_disposed"
            }
            main {
                active.attach(activity)
                holder.addView(web, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT))
                active.setForeground(true)
                active.visibilityChanged()
            }
            MaintenanceNativeFrames.await(instrumentation, web, "authored-component-remounted")
            await("same_surface_draft_or_foreground_not_restored") {
                val state = snapshot()
                state.optBoolean("same_draft_node") && state.optString("draft") == "synthetic unsaved draft" &&
                    state.optString("foreground") == "true"
            }
            check(main { active.view === web && calls.size == beforeHide && !active.isClosed }) {
                "fixture_authored_remount_reloaded_or_cancelled"
            }
            result.put("same_surface_remounted", true).put("same_dom_and_unsaved_draft", true)
                .put("hide_did_not_cancel_or_submit", true).put("foreground_events", snapshot().getJSONArray("foreground_events"))

            check(js(web, "window.authoredProbe.requestHeldReply(); true") == true)
            await("held_actual_bridge_call_missing") { main { heldReply != null && calls.size == 2 } }
            main {
                scope.set("TEST_ONLY_AUTHORED_PAGE_REVOKED:${UUID.randomUUID()}:epoch-2")
                checkNotNull(heldReply).invoke(JSONObject().put("synthetic_transport", true)
                    .put("late_response_must_not_reach_page", true), null)
                heldReply = null
            }
            check(js(web, "window.authoredProbe.requestAfterScopeChange(); true") == true)
            await("scope_attempt_fence_missing") { snapshot().optBoolean("scope_attempt_fence") }
            val quietDeadline = SystemClock.elapsedRealtime() + NEGATIVE_OBSERVATION_MS
            while (SystemClock.elapsedRealtime() < quietDeadline) {
                instrumentation.waitForIdleSync()
                val state = snapshot()
                check(state.optString("held_reply") == "pending" && state.optString("after_scope") == "pending" &&
                    main { calls.size == 2 && failures.isEmpty() }) { "fixture_authored_scope_or_late_reply_leaked" }
                SystemClock.sleep(80)
            }
            val afterScope = snapshot()
            check(afterScope.optInt("scope_attempts") == 1) { "fixture_authored_scope_attempt_not_executed" }
            result.put("old_scope_message_dropped", true).put("late_old_scope_reply_dropped", true)
                .put("negative_observation_ms", NEGATIVE_OBSERVATION_MS)
                .put("scope_rejection_state", afterScope)
                .put("native_calls", main { JSONArray().also { rows -> calls.forEach { call ->
                    rows.put(JSONObject().put("operation", call.operation).put("payload", call.payload)) } } })
                .put("native_cancel_calls", main { calls.count { it.operation == "workbench.task.cancel" } })
                .put("passed", true)
        } finally {
            main {
                heldReply = null
                scope.set(null)
                surface?.dispose()
                container.removeAllViews()
                original.forEach { (view, params) -> container.addView(view, params) }
            }
        }
    }

    private fun capture(instrumentation: Instrumentation, bounds: Rect, destination: File): JSONObject {
        check(bounds.width() > 0 && bounds.height() > 0) { "fixture_authored_capture_unavailable" }
        val bitmap = checkNotNull(instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
            .takeScreenshot()) { "fixture_authored_screenshot_missing" }
        try {
            check(bounds.intersect(0, 0, bitmap.width, bitmap.height)) { "fixture_authored_capture_outside_window" }
            val colors = HashSet<Int>()
            var nonWhite = 0
            for (y in bounds.top until bounds.bottom step 3) for (x in bounds.left until bounds.right step 3) {
                val color = bitmap.getPixel(x, y)
                colors.add(color)
                if ((color and 0x00ffffff) != 0x00ffffff) nonWhite++
            }
            check(colors.size > 6 && nonWhite > 64) { "fixture_authored_webview_pixels_blank" }
            destination.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
            return JSONObject().put("file", destination.name).put("webview_sampled_colors", colors.size)
                .put("webview_nonwhite_samples", nonWhite).put("pixel_scope", "actual_webview_screen_bounds")
        } finally { bitmap.recycle() }
    }

    private fun materials(): JSONObject {
        val html = """<!doctype html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
            <title>Authored Page Fixture</title><link rel="stylesheet" href="styles.css"></head>
            <body><main id="probe"><h1>Authored Page Fixture</h1><p id="status">Loading local material.</p>
            <label for="draft">Synthetic draft</label><input id="draft" value="fixture input">
            <p>Isolated WebView evidence. No real task or model.</p></main><script type="module" src="main.js"></script></body></html>""".trimIndent()
        val style = """:root { --probe-local-style: loaded; color-scheme: light; }
            * { box-sizing: border-box; } body { margin:0; background:#fff; color:#202523; font:16px/1.5 sans-serif; }
            main { width:100%; max-width:720px; padding:20px; border-top:5px solid #176b83; }
            h1 { margin:0 0 14px; color:#174d38; font-size:24px; } p { margin:12px 0; }
            label { display:block; } input { display:block; width:100%; min-height:48px; padding:10px; font:inherit; }
            iframe { width:1px; height:1px; border:0; }""".trimIndent()
        val script = """import { invokeHost, onForegroundChange } from '/host/bridge.js';
            const state = { ready:false, foreground:false, foreground_events:[], held_reply:'not_requested',
              after_scope:'not_requested', scope_attempts:0, scope_attempt_fence:false,
              security:{ fetch:'not_attempted', script:'not_attempted', undeclared:'not_attempted',
                inline_executed:false, frame_executed:false, events:[] } };
            const draft = document.getElementById('draft');
            let originalDraft = null;
            document.addEventListener('securitypolicyviolation', event => {
              state.security.events.push({directive:event.effectiveDirective, blocked:event.blockedURI});
            });
            onForegroundChange(active => { state.foreground=active; state.foreground_events.push(active); });
            const payload = {execution_ref:'TEST_ONLY_NOT_A_REAL_WORKBENCH_EXECUTION',marker:'boot',
              opaque:{text:'original-page-payload',n:7},values:[3,1]};
            window.authoredProbe = {
              state,
              snapshot() {
                const events=state.security.events;
                return {...state, foreground:String(state.foreground), draft:draft.value,
                  same_draft_node:originalDraft===draft && draft===document.getElementById('draft'),
                  security:{...state.security,
                    connect_violation:events.some(e=>e.directive==='connect-src'),
                    script_violation:events.some(e=>e.directive.startsWith('script-src')),
                    frame_violation:events.some(e=>e.directive==='frame-src')} };
              },
              rendered() {
                const root=document.getElementById('probe'), title=root.querySelector('h1');
                const rect=title.getBoundingClientRect();
                return {readable:rect.width>80 && rect.height>20 && rect.left>=0 && rect.right<=innerWidth+1 &&
                    title.textContent==='Authored Page Fixture' && getComputedStyle(title).fontSize==='24px',
                  local_style_loaded:getComputedStyle(document.documentElement).getPropertyValue('--probe-local-style').trim()==='loaded',
                  actual_sdk_reply:state.ready, same_origin:location.origin.startsWith('https://page-') &&
                    location.host.endsWith('.components.yichen.invalid'),
                  body_text:root.innerText, title_bounds:{left:rect.left,top:rect.top,width:rect.width,height:rect.height},
                  resource_paths:performance.getEntriesByType('resource').map(item=>new URL(item.name).pathname)};
              },
              attemptBlockedOperations() {
                fetch('https://authored-component-probe.invalid/blocked-data')
                  .then(()=>{state.security.fetch='unexpected_success'},()=>{state.security.fetch='rejected'});
                const remote=document.createElement('script');
                remote.onload=()=>{state.security.script='unexpected_success'};
                remote.onerror=()=>{state.security.script='rejected'};
                remote.src='https://authored-component-probe.invalid/blocked-script.js'; document.head.append(remote);
                const inline=document.createElement('script');
                inline.textContent='window.authoredProbe.state.security.inline_executed=true'; document.head.append(inline);
                const frame=document.createElement('iframe'); frame.src='/page/frame.html'; document.body.append(frame);
                invokeHost('workbench.task.cancel',{execution_ref:'TEST_ONLY_UNDECLARED',reason:'not authorized'})
                  .then(()=>{state.security.undeclared='unexpected_success'},error=>{state.security.undeclared=error.code||error.message});
              },
              keepDraft() { originalDraft=draft; draft.value='synthetic unsaved draft'; },
              requestHeldReply() {
                state.held_reply='pending';
                invokeHost('workbench.task.get',{execution_ref:'TEST_ONLY_NOT_A_REAL_WORKBENCH_EXECUTION',marker:'held'})
                  .then(()=>{state.held_reply='resolved'},()=>{state.held_reply='rejected'});
              },
              requestAfterScopeChange() {
                state.after_scope='pending'; state.scope_attempts++;
                invokeHost('workbench.task.get',{execution_ref:'TEST_ONLY_NOT_A_REAL_WORKBENCH_EXECUTION',marker:'after_scope'})
                  .then(()=>{state.after_scope='resolved'},()=>{state.after_scope='rejected'});
                requestAnimationFrame(()=>requestAnimationFrame(()=>{state.scope_attempt_fence=true}));
              }
            };
            const reply=await invokeHost('workbench.task.get',payload);
            const echo=reply.echo;
            state.ready=reply.synthetic_transport===true && echo.marker===payload.marker &&
              echo.execution_ref===payload.execution_ref && echo.opaque.text===payload.opaque.text &&
              echo.opaque.n===7 && echo.values[0]===3 && echo.values[1]===1;
            if(state.ready)document.getElementById('status').textContent='Local material loaded. Synthetic bridge replied.';
            """.trimIndent()
        val frameHtml = "<!doctype html><html><body><script type=\"module\" src=\"frame.js\"></script></body></html>"
        val frameScript = """parent.authoredProbe.state.security.frame_executed=true;
            window.YichenComponentHost?.postMessage(JSON.stringify({id:'call-900',operation:'workbench.task.get',payload:{marker:'frame_escape'}}));""".trimIndent()
        return JSONObject().put("component_id", COMPONENT).put("publication_ref", "page:" + "f".repeat(64))
            .put("manifest", JSONObject().put("schema_version", 1).put("component_id", COMPONENT)
                .put("title", "Authored Page Fixture").put("entry", "index.html").put("apis", JSONArray().put(GET)))
            .put("files", JSONObject().put("index.html", html).put("styles.css", style).put("main.js", script)
                .put("frame.html", frameHtml).put("frame.js", frameScript))
    }
}
