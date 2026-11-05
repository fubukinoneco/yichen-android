package com.yichen.android

import android.app.AlertDialog
import android.app.Instrumentation
import android.view.View
import android.view.ViewGroup
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageButton
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Native view fixture only: no owner, management grant, real credential, or network. */
internal object SequenceManagedConnectionsDeviceProbe {
    private data class Pending(val operation: String, val payload: JSONObject,
        val finish: (JSONObject?, String?) -> Unit)

    fun run(instrumentation: Instrumentation, activity: MainActivity,
        screenshot: (String) -> Unit = {}): JSONObject {
        val report = JSONObject().put("ui_fixture", true).put("real_android_controls", true)
            .put("business_run", false).put("authority_verified", false).put("network_calls", 0)
            .put("user_settings_changed", false).put("real_credentials_used", false)
        val checks = JSONArray()
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>()
            val error = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (failure: Throwable) { error.set(failure) } }
            error.get()?.let { throw it }
            return result.get()
        }
        fun assertCase(name: String, action: () -> Unit) { action(); checks.put(name) }
        val calls = mutableListOf<Pending>()
        var sourceScope: String? = "managed-ui-fixture-1"
        lateinit var page: SequenceManagedConnectionsPage
        var pageCreated = false
        var overlay: ScrollView? = null
        val parent = main { activity.window.decorView as ViewGroup }
        fun snapshot(revision: Long = 1, enabled: Boolean = false, restart: Boolean = false): JSONObject {
            fun entry(kind: String, ref: String) = JSONObject().put("entry_kind", kind).put("entry_ref", ref)
                .put("display_name", "测试连接，较长名称用于检查换行")
                .put("desired_enabled", false).put("configuration_approved", true)
                .put("credential_ref", JSONObject.NULL).put("runtime_status", "disabled")
            val mcp = entry("mcp", "android:mcp:fixture").put("server_ref", "android:mcp-server:fixture")
                .put("endpoint", "https://mcp.invalid/tools").put("desired_enabled", enabled)
                .put("credential_ref", "credential:android:mcp:fixture").put("credential_available", false)
            return JSONObject().put("revision", revision).put("restart_required", restart)
                .put("credential_storage", "runtime_memory_only").put("default_enabled", false)
                .put("startup_network", false).put("entries", JSONArray().put(mcp)
                    .put(entry("skill", "android:skill:fixture"))
                    .put(entry("tool_package", "android:package:fixture"))
                    .put(entry("future_kind", "fixture:unknown")))
        }
        fun view(tag: String): View = checkNotNull(page.findViewWithTag<View>("sequence:managed-$tag"))
        fun token(): EditText = view("token") as EditText
        fun dialog(): AlertDialog = checkNotNull(SequenceManagedConnectionsPage::class.java
            .getDeclaredField("confirmDialog").apply { isAccessible = true }.get(page) as? AlertDialog)
        fun popup(): PopupMenu = checkNotNull(SequenceManagedConnectionsPage::class.java
            .getDeclaredField("activeMenu").apply { isAccessible = true }.get(page) as? PopupMenu)
        fun dialogButton(which: Int) {
            main { dialog().getButton(which).performClick() }
            // AlertDialog queues both the listener and dismiss on the UI looper.
            instrumentation.waitForIdleSync()
        }
        fun accept() { dialogButton(AlertDialog.BUTTON_POSITIVE) }
        fun refresh(value: JSONObject = snapshot()) {
            view("refresh").performClick()
            check(calls.last().operation == "managed.snapshot")
            calls.last().finish(value, null)
        }
        fun fillDiscovery(address: String = "https://mcp.invalid/tools", secret: String = "ui-fixture-token") {
            (view("id") as EditText).setText("fixture")
            (view("name") as EditText).setText("测试 MCP")
            (view("endpoint") as EditText).setText(address)
            token().setText(secret)
        }
        try {
            main {
                page = SequenceManagedConnectionsPage(activity, UiDisplayProfile.resolve(100),
                    { operation, payload, finish -> calls.add(Pending(operation, payload, finish)) }, { sourceScope })
                pageCreated = true
                overlay = ScrollView(activity).apply { setBackgroundColor(Palette.background); addView(page) }
                parent.addView(overlay, ViewGroup.LayoutParams(-1, -1))
                page.project(sourceScope)
                check(calls.size == 1 && calls.single().operation == "managed.snapshot")
                calls.single().finish(snapshot(), null)
            }
            assertCase("original_kind_and_references_without_snapshot_server_id") {
                main {
                    check(!snapshot().getJSONArray("entries").getJSONObject(0).has("server_id"))
                    for (ref in listOf("android:mcp:fixture", "android:skill:fixture", "android:package:fixture")) {
                        check(view("enabled:$ref") is Switch && view("enabled:$ref").isEnabled)
                        check(view("menu:$ref") is ImageButton)
                    }
                    check(!view("enabled:fixture:unknown").isEnabled && !view("menu:fixture:unknown").isEnabled)
                }
            }
            assertCase("toggle_explicit_confirmation_cas_and_single_callback") {
                val previous = main {
                    val count = calls.size
                    val toggle = view("enabled:android:mcp:fixture") as Switch
                    toggle.performClick()
                    check(!toggle.isChecked && calls.size == count)
                    count
                }
                accept()
                main {
                    val save = calls.last()
                    check(save.operation == "managed.save" && save.payload.getString("operation") == "set_enabled")
                    check(save.payload.getString("entry_ref") == "android:mcp:fixture" && save.payload.getBoolean("enabled"))
                    check(save.payload.getLong("expected_revision") == 1L && save.payload.getString("request_id").startsWith("managed_"))
                    save.finish(snapshot(2, enabled = true), null)
                    save.finish(snapshot(1), null)
                    check((view("enabled:android:mcp:fixture") as Switch).isChecked && calls.size == previous + 1)
                }
            }
            assertCase("exact_credential_reference_and_release_revoke_stale_reply") {
                val secretField = main {
                    view("menu:android:mcp:fixture").performClick()
                    check(popup().menu.findItem(1).isEnabled)
                    check(popup().menu.performIdentifierAction(1, 0))
                    token().also {
                        it.setText("ui-fixture-token")
                        view("set-token").performClick()
                        check(dialog().findViewById<TextView>(android.R.id.message).text.contains("https://mcp.invalid/tools"))
                    }
                }
                accept()
                main {
                    val credential = calls.last()
                    check(credential.operation == "managed.credential.set")
                    check(credential.payload.getString("server_id") == "fixture" && credential.payload.length() == 2)
                    check(secretField.text.isEmpty() && credential.payload.has("bearer"))
                    page.release()
                    check(secretField.text.isEmpty() && !credential.payload.has("bearer"))
                    sourceScope = "managed-ui-fixture-2"
                    page.project(sourceScope)
                    val count = calls.size
                    credential.finish(JSONObject().put("credential_available", true), null)
                    check(calls.size == count && page.findViewWithTag<View>("sequence:managed-token") == null)
                    calls.last().finish(snapshot(3), null)
                }
            }
            assertCase("destination_confirmation_is_not_reusable_and_cancel_wipes_secret") {
                val count = main {
                    view("add").performClick()
                    fillDiscovery()
                    view("discover").performClick()
                    check(dialog().findViewById<TextView>(android.R.id.message).text.contains("https://mcp.invalid/tools"))
                    (view("endpoint") as EditText).setText("https://different.invalid/tools")
                    calls.size
                }
                accept()
                main {
                    check(calls.size == count && token().text.isEmpty())
                    fillDiscovery()
                    view("discover").performClick()
                }
                dialogButton(AlertDialog.BUTTON_NEGATIVE)
                main {
                    check(calls.size == count && token().text.isEmpty())
                    for (invalid in listOf("http://mcp.invalid/tools", "https://user@mcp.invalid/tools",
                        "https://mcp.invalid/tools?key=x", "https://mcp.invalid/tools#part")) {
                        fillDiscovery(invalid)
                        view("discover").performClick()
                        check(calls.size == count)
                    }
                    fillDiscovery(secret = "x".repeat(8193))
                    view("discover").performClick()
                    check(calls.size == count)
                }
            }
            assertCase("discover_does_not_store_enable_or_select_tools_and_save_is_disabled") {
                main { fillDiscovery(); view("discover").performClick() }
                accept()
                main {
                    val discover = calls.last()
                    check(discover.operation == "managed.discover" && discover.payload.length() == 3)
                    check(discover.payload.getBoolean("destination_confirmed") && token().text.isEmpty())
                    val tools = JSONArray().put(JSONObject().put("name", "fixture.read").put("description", "测试工具")
                        .put("input_schema", JSONObject().put("type", "object")))
                    discover.finish(JSONObject().put("tools", tools).put("registered", false)
                        .put("enabled", false).put("credential_stored", false), null)
                    check(!discover.payload.has("bearer"))
                    val choice = view("tool:fixture.read") as CheckBox
                    check(!choice.isChecked)
                    val count = calls.size
                    view("save").performClick()
                    check(calls.size == count)
                    choice.performClick()
                    view("save").performClick()
                    val save = calls.last()
                    check(save.operation == "managed.save" && save.payload.getString("operation") == "mcp.put")
                    check(!save.payload.getBoolean("enabled") && !save.payload.has("bearer"))
                    check(save.payload.getString("credential_ref") == "credential:android:mcp:fixture")
                    check(save.payload.getJSONArray("tools").length() == 1 && save.payload.getLong("expected_revision") == 3L)
                    save.finish(snapshot(4, restart = true), null)
                    view("menu:android:mcp:fixture").performClick()
                    check(!popup().menu.findItem(1).isEnabled)
                    popup().dismiss()
                }
            }
            assertCase("unknown_mutation_blocks_writes_until_successful_explicit_snapshot") {
                main { refresh(snapshot(5)); view("enabled:android:mcp:fixture").performClick() }
                accept()
                main {
                    val save = calls.last()
                    val count = calls.size
                    save.finish(null, "fixture.transport_lost")
                    check(!view("enabled:android:mcp:fixture").isEnabled && !view("menu:android:mcp:fixture").isEnabled)
                    check(calls.size == count)
                    refresh(snapshot(0))
                    check(!view("enabled:android:mcp:fixture").isEnabled)
                    refresh(snapshot(6))
                    check(view("enabled:android:mcp:fixture").isEnabled && calls.size == count + 2)
                }
            }
            assertCase("original_authority_error_no_fallback_and_dialog_scope_expiry") {
                main {
                    view("refresh").performClick()
                    val count = calls.size
                    calls.last().finish(JSONObject().put("_host_error", JSONObject()
                        .put("code", "mobile.sequence.managed.core_administrator_required")
                        .put("outcome_unknown", false).put("retryable", false)), null)
                    check(page.findViewWithTag<View>("sequence:managed-add") == null && calls.size == count)
                    refresh(snapshot(7))
                    view("add").performClick()
                    fillDiscovery()
                    view("discover").performClick()
                    val expired = dialog()
                    val oldToken = token()
                    sourceScope = "managed-ui-fixture-3"
                    page.release()
                    check(!expired.isShowing && oldToken.text.isEmpty() && calls.size == count + 1)
                    page.project(sourceScope)
                    calls.last().finish(snapshot(8), null)
                }
            }
            assertCase("five_profiles_small_width_real_settings_row_fixture") {
                main {
                    val width = (320 * activity.resources.displayMetrics.density).toInt()
                    UiDisplayProfile.supported.forEach { percent ->
                        val candidate = SequenceManagedConnectionsPage(activity, UiDisplayProfile.resolve(percent),
                            { operation, _, finish -> check(operation == "managed.snapshot"); finish(snapshot(), null) }, { "layout-fixture" })
                        candidate.project("layout-fixture")
                        candidate.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
                        candidate.layout(0, 0, candidate.measuredWidth, candidate.measuredHeight)
                        check(candidate.measuredWidth == width && candidate.measuredHeight > 0)
                        check(candidate.findViewWithTag<View>("sequence:managed-enabled:android:mcp:fixture").measuredWidth > 0)
                        check(candidate.findViewWithTag<View>("sequence:managed-menu:android:mcp:fixture").measuredHeight > 0)
                        candidate.release()
                    }
                }
            }
            instrumentation.waitForIdleSync()
            screenshot("sequence-managed-connections-ui-fixture")
            return report.put("checks", checks).put("passed", true)
        } finally {
            main { if (pageCreated) page.release(); overlay?.let { parent.removeView(it) } }
        }
    }
}
