package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.SharedPreferences
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.lang.reflect.Proxy
import java.util.UUID

/** Original attached composer Views; isolated Main owner cannot execute, Quick uses a synthetic host. */
internal object ComposerPrimaryActionViewProbe {
    fun verify(host: Activity, test: Instrumentation, report: JSONObject, evidence: File) {
        fun <T> main(action: () -> T): T {
            var value: T? = null; var failure: Throwable? = null
            test.runOnMainSync { try { value = action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
            @Suppress("UNCHECKED_CAST") return value as T
        }
        fun field(type: Class<*>, name: String) = type.getDeclaredField(name).apply { isAccessible = true }
        fun attach(context: ContextWrapper) {
            ContextWrapper::class.java.getDeclaredMethod("attachBaseContext", Context::class.java)
                .apply { isAccessible = true }.invoke(context, host)
        }
        fun views(view: View): List<View> = listOf(view) + if (view is ViewGroup)
            (0 until view.childCount).flatMap { views(view.getChildAt(it)) } else emptyList()
        fun dp(value: Int) = (value * host.resources.displayMetrics.density + .5f).toInt()
        val result = JSONObject().put("passed", false).put("paid_calls", 0).put("user_data_modified", false)
            .put("main_execution", "isolated_owner_closing_guard_no_bridge_no_requests")
            .put("main_lifecycle", "detached_MainActivity_original_buildComposer_attached_to_real_window")
            .put("quick_execution", "original_build_and_click_listener_synthetic_host_no_overlay_permission")
            .put("real_run_admission_tested", false)
        val cases = JSONArray()
        result.put("cases", cases); report.put("composer_primary_action", result)
        val token = UUID.randomUUID().toString().replace("-", "")
        val root = File(host.filesDir, "composer-probe-$token").apply { check(mkdir()) }
        val preferences = Proxy.newProxyInstance(SharedPreferences::class.java.classLoader,
            arrayOf(SharedPreferences::class.java)) { proxy, method, arguments ->
            when (method.name) {
                "getAll" -> emptyMap<String, Any>()
                "contains" -> false
                "getString", "getStringSet", "getInt", "getLong", "getFloat", "getBoolean" -> arguments?.get(1)
                "registerOnSharedPreferenceChangeListener", "unregisterOnSharedPreferenceChangeListener" -> null
                "toString" -> "ComposerFixtureReadOnlyPreferences"
                "hashCode" -> System.identityHashCode(proxy)
                "equals" -> proxy === arguments?.get(0)
                else -> error("composer_fixture_preferences_write_forbidden:${method.name}")
            }
        } as SharedPreferences
        val isolated = object : ContextWrapper(host) {
            override fun getApplicationContext(): Context = this
            override fun getFilesDir(): File = root
            override fun getCacheDir(): File = File(root, "cache").apply { mkdirs() }
            override fun getSharedPreferences(name: String, mode: Int) = preferences
        }
        val parent = main { host.window.decorView as ViewGroup }
        val overlay = main { LinearLayout(host).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.BOTTOM
            setBackgroundColor(Palette.background)
            parent.addView(this, ViewGroup.LayoutParams(-1, -1))
        } }
        fun show(view: View, width: Int = -1, height: Int = -2) = main {
            overlay.removeAllViews(); overlay.addView(view, LinearLayout.LayoutParams(width, height))
        }
        fun capture(name: String) {
            MaintenanceNativeFrames.await(test, overlay, name)
            val bitmap = checkNotNull(test.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).takeScreenshot())
            try { File(evidence, "$name.png").outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) } }
            finally { bitmap.recycle() }
        }
        val ownerType = Class.forName("com.yichen.android.HubOwner")
        val owner = main {
            ownerType.getDeclaredConstructor(Context::class.java).apply { isAccessible = true }.newInstance(isolated)
        }
        fun ownerField(name: String) = field(ownerType, name)
        val store = main { ownerField("conversationStore").get(owner) as ConversationStore }
        val session = main { store.selected().sessionId }
        val auth = "COMPOSER_FIXTURE_AUTH_$token"
        val mainFixture = main {
            MainActivity().also {
                attach(it)
                // Activity.setTheme(int) requires an attached Window; this fixture only needs its host's Theme.
                it.theme.setTo(host.theme)
                check(it.window == null && host.window != null) { "composer_fixture_window_isolation_changed" }
                result.put("theme_source", "attached_host_Resources.Theme_setTo_no_Activity_setTheme")
                    .put("fixture_activity_has_window", false)
                field(MainActivity::class.java, "owner").set(it, owner)
                field(MainActivity::class.java, "displayProfile").set(it, UiDisplayProfile.resolve(100))
                ownerField("closing").setBoolean(owner, true)
                ownerField("identityState").set(owner, JSONObject().put("authenticated", true)
                    .put("formal_ready", true).put("auth_session_id", auth).put("generation", 1L))
            }
        }
        val built = main {
            MainActivity::class.java.getDeclaredMethod("buildComposer").apply { isAccessible = true }.invoke(mainFixture) as View
        }
        val input = built.findViewWithTag<EditText>("chat:input")
        val send = built.findViewWithTag<ImageButton>("chat:send")
        val snapshot = ownerType.getDeclaredMethod("snapshot").apply { isAccessible = true }
        val stateType = Class.forName("com.yichen.android.HubUiState")
        val render = MainActivity::class.java.getDeclaredMethod("renderComposerAction", stateType).apply { isAccessible = true }
        fun project(run: Boolean = false, busy: Boolean = false, interaction: String? = null) = main {
            ownerField("activeRunId").set(owner, if (run) "COMPOSER_FIXTURE_RUN" else null)
            ownerField("activeRunSessionId").set(owner, if (run) session else null)
            ownerField("busy").setBoolean(owner, busy)
            val pending = interaction?.let {
                Class.forName("com.yichen.android.PendingUiInteraction").declaredConstructors.single { it.parameterTypes.size == 8 }
                    .apply { isAccessible = true }.newInstance("COMPOSER_FIXTURE_RUN", "fixture-input", it, null, false, "", null, "")
            }
            ownerField("pendingInteraction").set(owner, pending)
            val state = snapshot.invoke(owner)
            field(MainActivity::class.java, "composerState").set(mainFixture, state)
            render.invoke(mainFixture, state)
        }
        val port = main { ownerField("userAttachmentPort").get(owner) as MobileUserAttachmentPort }
        val attachmentRoot = File(root, "fixture-identity/mobile_runtime").apply { check(mkdirs()) }
        val file = File(root, "fixture.txt").apply { writeText("COMPOSER FIXTURE ONLY") }
        val prepared = MobileUserAttachmentPort.Prepared(token, "fixture.txt", "document", "text/plain", file.length(), "0".repeat(64), file)
        @Suppress("UNCHECKED_CAST")
        val ready = field(MobileUserAttachmentPort::class.java, "ready").get(port) as MutableMap<String, Pair<MobileUserAttachmentPort.Binding, MobileUserAttachmentPort.Prepared>>
        fun attachments(present: Boolean) = main {
            ready.clear()
            port.bind(attachmentRoot, MobileUserAttachmentPort.Scope(auth, session, 1L))
            if (present) ready[token] = MobileUserAttachmentPort.Binding(attachmentRoot.canonicalFile,
                MobileUserAttachmentPort.Scope(auth, session, 1L)) to prepared
        }
        fun sentinel(): Any = main {
            ManualMicrophoneInputTarget(session, auth, null, null).also { ownerField("manualMicrophoneTarget").set(owner, it) }
        }
        fun checkAction(name: String, cancel: Boolean, enabled: Boolean) = main {
            check(send.isEnabled == enabled) { "$name:enabled" }
            check(send.contentDescription == host.getString(if (cancel) R.string.cancel_run else R.string.send_message)) { "$name:label" }
            check(send.tooltipText == send.contentDescription) { "$name:tooltip" }
            val action = MainActivity::class.java.getDeclaredMethod("composerActionState", stateType)
                .apply { isAccessible = true }.invoke(mainFixture, snapshot.invoke(owner)) as ComposerPrimaryActionState
            check((action.action == ComposerPrimaryAction.CANCEL) == cancel && action.enabled == enabled)
            cases.put(JSONObject().put("name", name).put("cancel", cancel).put("enabled", enabled).put("passed", true))
        }
        try {
            show(built); project(); capture("composer-main-idle-empty")
            main {
                val tools = listOf("chat:attachment_add", "chat:microphone", "chat:stickers", "chat:send")
                    .map { built.findViewWithTag<ImageButton>(it) }
                check(tools.all { it.width == dp(48) && it.height == dp(48) }) { "main_target_sizes_differ" }
                check(tools.all { it.paddingLeft == send.paddingLeft && it.paddingTop == send.paddingTop }) { "main_glyph_sizes_differ" }
                check(views(built).none { it.tag == "chat:cancel" }) { "separate_cancel_remains" }
                val content = (send.background as RippleDrawable).getDrawable(0) as GradientDrawable
                check(content.color?.defaultColor == Color.TRANSPARENT) { "main_send_filled_target_remains" }
                result.put("main_target_px", send.width).put("main_glyph_px", send.width - send.paddingLeft - send.paddingRight)
                    .put("no_separate_stop", true).put("main_send_full_target_fill_removed", true)
            }
            checkAction("main_idle_empty", false, false)
            main { input.setText(" \n\t") }; checkAction("main_idle_whitespace", false, false)
            project(run = true); checkAction("main_running_empty", true, true)
            val cancellationTarget = sentinel()
            val generation = main { ownerField("microphoneGeneration").getLong(owner) }
            main { check(send.performClick()) }
            main {
                check(ownerField("manualMicrophoneTarget").get(owner) == null)
                check(ownerField("microphoneGeneration").getLong(owner) == generation + 1)
                check(cancellationTarget is ManualMicrophoneInputTarget)
            }
            capture("composer-main-running-empty")
            for (interaction in listOf<String?>(null, "input")) {
                attachments(false); project(run = true, interaction = interaction)
                val target = sentinel()
                main { input.setText("Synthetic interjection"); check(send.performClick()) }
                checkAction("main_${interaction ?: "running"}_text", false, true)
                main {
                    check(store.projection(session).draft == "Synthetic interjection")
                    check(ownerField("manualMicrophoneTarget").get(owner) === target) { "draft_cancelled_run" }
                }
                attachments(true)
                main { input.text.clear(); render.invoke(mainFixture, snapshot.invoke(owner)); check(send.performClick()) }
                checkAction("main_${interaction ?: "running"}_attachment_only", false, true)
                main {
                    check(store.projection(session).draft.isEmpty())
                    check(ownerField("manualMicrophoneTarget").get(owner) === target) { "attachment_cancelled_run" }
                }
            }
            capture("composer-main-attachment-only")
            attachments(false); project(run = true, busy = true)
            checkAction("main_cancel_request_busy", true, false)
            main { input.setText("Preserved draft") }; checkAction("main_busy_with_draft", false, false)
            project(run = true, interaction = "confirmation")
            checkAction("main_confirmation_with_draft", false, false)
            main { input.text.clear() }; checkAction("main_confirmation_empty", true, true)
            main {
                check(ownerField("closing").getBoolean(owner))
                check(ownerField("bridge").get(owner) == null && ownerField("outstandingCalls").getInt(owner) == 0)
            }
            quick(host, test, overlay, prepared, result, evidence)
            result.put("passed", true)
        } finally {
            main { ready.clear(); store.close(); parent.removeView(overlay) }
        }
    }

    private fun quick(host: Activity, test: Instrumentation, overlay: LinearLayout,
        prepared: MobileUserAttachmentPort.Prepared, report: JSONObject, evidence: File) {
        fun <T> main(action: () -> T): T {
            var value: T? = null; var failure: Throwable? = null
            test.runOnMainSync { try { value = action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
            @Suppress("UNCHECKED_CAST") return value as T
        }
        fun field(name: String) = QuickConversationService::class.java.getDeclaredField(name).apply { isAccessible = true }
        val sessionField = field("windowSession")
        val windowSession = sessionField.get(null)
        val draftFields = listOf("draftKey", "draft").associateWith {
            windowSession.javaClass.getDeclaredField(it).apply { isAccessible = true }
        }
        val savedDraft = main { draftFields.mapValues { it.value.get(windowSession) } }
        val transport = Transport()
        val service = main {
            QuickConversationService().also {
                ContextWrapper::class.java.getDeclaredMethod("attachBaseContext", Context::class.java)
                    .apply { isAccessible = true }.invoke(it, host)
                field("host").set(it, transport)
                field("renderedKey").set(it, transport.current.key)
                QuickConversationService::class.java.getDeclaredMethod("build", Context::class.java)
                    .apply { isAccessible = true }.invoke(it, host)
            }
        }
        val input = main { field("input").get(service) as EditText }
        val send = main { field("send").get(service) as ImageButton }
        val root = main { field("root").get(service) as View }
        val render = QuickConversationService::class.java.getDeclaredMethod("renderCommands", QuickConversationState::class.java)
            .apply { isAccessible = true }
        fun state(value: QuickConversationState) = main {
            transport.current = value; field("latestState").set(service, value); render.invoke(service, value)
        }
        fun checkAction(cancel: Boolean, enabled: Boolean) = main {
            check(send.isEnabled == enabled)
            check(send.contentDescription == host.getString(if (cancel) R.string.cancel_run else R.string.send_message))
            check(send.tooltipText == send.contentDescription)
        }
        try {
            main {
                overlay.removeAllViews()
                val density = host.resources.displayMetrics.density
                overlay.addView(root, LinearLayout.LayoutParams((280 * density).toInt(), (220 * density).toInt()))
            }
            state(transport.current); checkAction(true, true)
            main { check(send.performClick()); check(transport.cancelled == 1) }
            main { input.setText("Synthetic interjection") }; checkAction(false, true)
            main { check(send.performClick()); check(transport.sent == listOf("Synthetic interjection")); check(transport.cancelled == 1) }
            state(transport.current.copy(attachments = listOf(prepared)))
            main { input.text.clear() }; checkAction(false, true)
            main { check(send.performClick()); check(transport.sent == listOf("Synthetic interjection", "")); check(transport.cancelled == 1) }
            state(transport.current.copy(canSend = false)); checkAction(false, false)
            state(transport.current.copy(attachments = emptyList(), canCancel = false)); checkAction(true, false)
            state(transport.current.copy(hasActiveTask = false, canSend = true)); checkAction(false, false)
            state(transport.current.copy(hasActiveTask = true, canCancel = true))
            MaintenanceNativeFrames.await(test, root, "composer-quick-running-empty")
            main {
                val expected = (24 * host.resources.displayMetrics.density).toInt()
                val tools = listOf("attachment", "microphone", "send").map { field(it).get(service) as ImageButton }
                check(tools.all { it.width == expected && it.height == expected }) { "quick_24dp_controls_changed" }
                check(tools.all { it.paddingLeft == send.paddingLeft && it.paddingTop == send.paddingTop })
                report.put("quick_requested_target_dp", 24).put("quick_target_px", send.width)
                    .put("quick_send_calls", transport.sent.size).put("quick_cancel_calls", transport.cancelled)
                    .put("quick_attachment_only_and_interjection_never_cancel", true)
            }
            val bitmap = checkNotNull(test.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).takeScreenshot())
            try { File(evidence, "composer-quick-running-empty.png").outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) } }
            finally { bitmap.recycle() }
        } finally { main { draftFields.forEach { (name, field) -> field.set(windowSession, savedDraft[name]) } } }
    }

    private class Transport : QuickConversationHost {
        var current = QuickConversationState("COMPOSER_QUICK_FIXTURE", "Fixture", "Running", true, true, true,
            false, false, 0L, emptyList(), false, canCancel = true, hasActiveTask = true)
        var cancelled = 0
        val sent = mutableListOf<String>()
        override fun state() = current
        override fun send(value: String, key: String, accepted: () -> Unit) {
            check(key == current.key && current.canSend); sent.add(value); accepted()
        }
        override fun cancel() { check(current.canCancel); cancelled++ }
        override fun attach(visible: () -> Boolean, listener: (QuickConversationState) -> Unit) = error("fixture_attach_forbidden")
        override fun detach() = Unit
        override fun reply(decision: String, key: String) = error("fixture_reply_forbidden")
        override fun microphone() = error("fixture_microphone_forbidden")
        override fun beginAttachments(activity: Activity, key: String): Boolean = error("fixture_picker_forbidden")
        override fun finishAttachments(activity: Activity, key: String, requestCode: Int, resultCode: Int, data: Intent?) = error("fixture_picker_forbidden")
        override fun detachAttachments(activity: Activity) = Unit
        override fun removeAttachment(token: String, key: String) = error("fixture_attachment_remove_forbidden")
        override fun stickerScope(key: String): String? = null
        override fun requestSticker(key: String, operation: String, args: JSONObject, done: (JSONObject?, String?) -> Unit) = error("fixture_sticker_forbidden")
        override fun decodeSticker(key: String, ticket: String, mime: String, done: (Drawable?, String?) -> Unit) = error("fixture_sticker_forbidden")
        override fun sendSticker(key: String, id: String, done: (String?) -> Unit) = error("fixture_sticker_forbidden")
    }
}
