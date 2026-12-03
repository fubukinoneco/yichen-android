package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.app.Dialog
import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Rect
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Real native pages/dialogs; only the invoke/settings store is an explicit in-memory fixture. */
internal object SearchSettingsViewProbe {
    private data class Settings(var revision: Long = 1L, var provider: String = "so360_html",
                                var configured: Boolean = false, var saves: Int = 0)

    private fun <T> main(instrumentation: Instrumentation, action: () -> T): T {
        val result = AtomicReference<T>()
        val failure = AtomicReference<Throwable>()
        instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
        failure.get()?.let { throw it }
        return result.get()
    }

    fun verify(activity: Activity, instrumentation: Instrumentation, report: JSONObject, evidence: File) {
        val result = JSONObject().put("real_native_pages", true).put("synthetic_settings_only", true)
            .put("network_calls", 0).put("keystore_verified", false).put("registered_identity", false)
        report.put("search_settings_view", result)
        val screenshots = JSONArray()
        result.put("screenshots", screenshots)
        val payloads = mutableListOf<JSONObject>()
        val releases = mutableListOf<() -> Unit>()
        val fixtureKey = "synthetic-search-key-never-a-real-secret"
        val settings = MobileChannelOwner.entries.associateWith { Settings() }
        fun state(owner: MobileChannelOwner) = settings.getValue(owner).let {
            JSONObject().put("owner", owner.owner).put("revision", it.revision).put("provider", it.provider)
                .put("credential_configured", it.configured).put("automatic_fallback", false)
        }
        fun snapshot(owner: MobileChannelOwner) = JSONObject().put("owner", owner.owner).put("catalog_revision", 1)
            .put("channels", JSONArray()).put("bindings", JSONObject().put(owner.owner, JSONObject()))
            .put("model_permissions", JSONObject().put("local_allowed", false).put("nonlocal_allowed", true))
            .put("configuration_owner", owner.owner).put("publication_pending", false)
            .put("published_catalog_revision", JSONObject.NULL).put("publication_error", JSONObject.NULL)
            .put("search_settings", state(owner))
        fun invoke(owner: MobileChannelOwner): (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit =
            { operation, payload, reply ->
                when (operation) {
                    "catalog.snapshot" -> {
                        check(owner == MobileChannelOwner.BEICHEN)
                        reply(snapshot(owner), null)
                    }
                    "model.options" -> {
                        check(owner == MobileChannelOwner.WORKBENCH)
                        reply(JSONObject().put("catalog_revision", 1).put("selection_revision", 0)
                            .put("model_option_ref", JSONObject.NULL).put("selection_state", "unselected")
                            .put("model_options", JSONArray()), null)
                    }
                    "search.snapshot" -> reply(state(owner), null)
                    "search.apply" -> {
                        val current = settings.getValue(owner)
                        check(payload.getLong("expected_revision") == current.revision)
                        val selected = payload.getString("provider")
                        check(selected in setOf("so360_html", "deepseek_search"))
                        when (payload.getString("credential_action")) {
                            "set" -> { check(payload.getString("api_key") == fixtureKey); current.configured = true }
                            "clear" -> current.configured = false
                            "keep" -> Unit
                            else -> error("fixture_credential_action_invalid")
                        }
                        check(selected != "deepseek_search" || current.configured)
                        current.provider = selected; current.revision++; current.saves++; payloads.add(payload)
                        reply(state(owner).put("saved", true), null)
                    }
                    else -> error("unexpected_fixture_operation:$operation")
                }
            }
        val viewport = main(instrumentation) { ScrollView(activity) }
        val host = main(instrumentation) { Dialog(activity).apply {
            setContentView(viewport); show()
            checkNotNull(window).setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        } }
        fun mount(owner: MobileChannelOwner): View = main(instrumentation) {
            releases.forEach { it() }; releases.clear()
            viewport.removeAllViews()
            if (owner == MobileChannelOwner.BEICHEN) {
                SharedChannelsPage(activity, UiDisplayProfile.resolve(100), invoke(owner), { true }, embedded = true).also {
                    releases.add(it::release); viewport.addView(it); it.setForeground(true)
                }
            } else {
                val scope = "TEST_ONLY_WORKBENCH_SEARCH"
                WorkbenchPage(activity, UiDisplayProfile.resolve(100), invoke(owner), { scope }, { true }, {}, {},
                    WorkbenchMutationHold()).also {
                    releases.add(it::release); it.selectModels(); viewport.addView(it)
                    it.project(scope, true, false, null, null, false, null)
                }
            }
        }
        fun dialog(page: View): AlertDialog = main(instrumentation) {
            checkNotNull(page.javaClass.getDeclaredField("activeDialog").apply { isAccessible = true }.get(page) as? AlertDialog)
        }
        fun open(page: View, owner: MobileChannelOwner): AlertDialog {
            main(instrumentation) {
                val key = if (owner == MobileChannelOwner.BEICHEN) "channels:search" else "workbench:search"
                check(checkNotNull(page.findViewWithTag<View>(key)).performClick())
            }
            val value = dialog(page)
            main(instrumentation) {
                val density = activity.resources.displayMetrics.density
                val width = minOf(activity.resources.displayMetrics.widthPixels - (24 * density).toInt(), (340 * density).toInt())
                checkNotNull(value.window).setLayout(width, ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            MaintenanceNativeFrames.await(instrumentation, main(instrumentation) { checkNotNull(value.window).decorView }, "search-settings-dialog")
            return value
        }
        fun key(dialog: AlertDialog): EditText = descendants(checkNotNull(dialog.window).decorView).filterIsInstance<EditText>().single()
        fun selectDeepSeek(dialog: AlertDialog) = main(instrumentation) {
            val list = dialog.listView
            check(list.performItemClick(checkNotNull(list.getChildAt(1)), 1, list.adapter.getItemId(1)))
        }
        fun capture(dialog: AlertDialog, label: String) {
            main(instrumentation) {
                val decor = checkNotNull(dialog.window).decorView
                check(decor.isAttachedToWindow && decor.width > 0 && decor.height > 0)
                val buttons = listOf(AlertDialog.BUTTON_POSITIVE, AlertDialog.BUTTON_NEGATIVE, AlertDialog.BUTTON_NEUTRAL)
                    .mapNotNull { dialog.getButton(it)?.takeIf { view -> view.isShown } }
                val rectangles = buttons.map { Rect().also { rect -> check(it.getGlobalVisibleRect(rect)) } }
                for (i in rectangles.indices) for (j in i + 1 until rectangles.size)
                    check(!Rect.intersects(rectangles[i], rectangles[j])) { "search_fixture_dialog_buttons_overlap" }
                for (view in descendants(decor).filterIsInstance<TextView>().filter { it.isShown && it.text.isNotBlank() }) {
                    check(view.width > 0 && view.height > 0)
                    val visible = Rect()
                    check(view.getGlobalVisibleRect(visible) && visible.width() > 0 && visible.height() > 0)
                    check(!view.text.toString().contains(fixtureKey))
                }
                val bitmap = Bitmap.createBitmap(decor.width, decor.height, Bitmap.Config.ARGB_8888)
                try {
                    decor.draw(Canvas(bitmap))
                    val file = File(evidence, "search-settings-$label-${UUID.randomUUID()}.png")
                    file.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
                    screenshots.put(JSONObject().put("path", file.absolutePath).put("width", bitmap.width).put("height", bitmap.height))
                } finally { bitmap.recycle() }
            }
        }
        try {
            val beichen = mount(MobileChannelOwner.BEICHEN) as SharedChannelsPage
            val beichenSettings = settings.getValue(MobileChannelOwner.BEICHEN)
            val workbenchSettings = settings.getValue(MobileChannelOwner.WORKBENCH)
            var current = open(beichen, MobileChannelOwner.BEICHEN)
            main(instrumentation) {
                check(current.listView.checkedItemPosition == 0 && key(current).text.isNullOrEmpty())
                check(!key(current).isSaveEnabled)
            }
            capture(current, "default")
            result.put("default_360_visible", true)
            selectDeepSeek(current)
            main(instrumentation) { check(current.getButton(AlertDialog.BUTTON_POSITIVE).performClick()) }
            main(instrumentation) { check(current.isShowing && !key(current).error.isNullOrEmpty() && beichenSettings.saves == 0) }
            result.put("deepseek_without_key_refused", true)
            main(instrumentation) {
                key(current).setText(fixtureKey)
                check(current.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
                check(beichenSettings.provider == "deepseek_search" && beichenSettings.configured && beichenSettings.saves == 1)
                check(payloads.none { it.has("api_key") })
                check(beichen.captureDraft()?.toString()?.contains(fixtureKey) != true)
            }
            result.put("test_key_save_visible", true).put("submitted_payload_key_cleared", true).put("draft_has_no_key", true)
            val workbench = mount(MobileChannelOwner.WORKBENCH) as WorkbenchPage
            current = open(workbench, MobileChannelOwner.WORKBENCH)
            main(instrumentation) {
                check(current.listView.checkedItemPosition == 0 && key(current).text.isNullOrEmpty())
                check(workbenchSettings.saves == 0)
            }
            selectDeepSeek(current)
            main(instrumentation) {
                key(current).setText(fixtureKey)
                check(current.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
                check(workbenchSettings.configured && workbenchSettings.saves == 1)
                check(payloads.none { it.has("api_key") })
            }
            current = open(workbench, MobileChannelOwner.WORKBENCH)
            main(instrumentation) {
                check(current.listView.checkedItemPosition == 1 && key(current).text.isNullOrEmpty())
                check(key(current).hint.toString().contains("已配置") && !workbench.captureDraft().toString().contains(fixtureKey))
            }
            capture(current, "configured-workbench")
            result.put("independent_owner_settings", true).put("key_not_redisplayed", true).put("native_dialog_no_button_overlap", true)
            main(instrumentation) {
                check(current.getButton(AlertDialog.BUTTON_NEUTRAL).performClick())
                check(workbenchSettings.provider == "so360_html" && !workbenchSettings.configured && workbenchSettings.saves == 2)
                check(payloads.none { it.has("api_key") })
            }
            val reopened = mount(MobileChannelOwner.BEICHEN)
            current = open(reopened, MobileChannelOwner.BEICHEN)
            main(instrumentation) { check(current.listView.checkedItemPosition == 1 && key(current).text.isNullOrEmpty()) }
            result.put("clear_key_returns_360", true).put("beichen_unchanged_by_workbench_clear", true).put("passed", true)
        } finally {
            main(instrumentation) { releases.forEach { it() }; if (host.isShowing) host.dismiss() }
            payloads.forEach { it.remove("api_key") }
        }
    }

    private fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
        (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
}
