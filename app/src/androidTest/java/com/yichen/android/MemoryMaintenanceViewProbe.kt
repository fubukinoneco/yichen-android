package com.yichen.android

import android.app.AlertDialog
import android.app.Instrumentation
import android.graphics.Color
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.util.concurrent.atomic.AtomicReference

/** Actual Android View with synthetic transport only; no identity, memory or model writes. */
internal object MemoryMaintenanceViewProbe {
    private const val CANONICAL_ID = "20261004-080000000+0800-0000000001"
    private const val SYNTHETIC_PASSWORD = "SYNTHETIC_VIEW_PASSWORD_NOT_A_CREDENTIAL"
    private val ZONE_KEYS = setOf("zone_schema_version", "canonical_memory_id", "path", "memory_type",
        "source_identity", "body_parts", "relations", "memory_status")
    private val COMMAND_KEYS = setOf("canonical_memory_id", "expected_modified_at", "action", "zones", "reason", "password")

    private data class Request(val operation: String, val snapshot: JSONObject, val original: JSONObject)
    private data class Held(val reply: (JSONObject?, String?) -> Unit, val value: JSONObject?, val error: String?)

    private class Transport {
        val requests = mutableListOf<Request>()
        val held = mutableListOf<Held>()
        var target = targetFixture()
        var deferTargets = false
        var deferWrites = false
        var targetFailure = false
        var nextWriteError: String? = null
        var malformedWrite = false

        fun reset() {
            check(held.isEmpty())
            requests.clear(); target = targetFixture()
            deferTargets = false; deferWrites = false; targetFailure = false
            nextWriteError = null; malformedWrite = false
        }

        fun readCount() = requests.count { it.operation == "target" }
        fun writeCount() = requests.count { it.operation == "execute" }
        fun lastWrite() = requests.last { it.operation == "execute" }

        fun externalRevision() {
            val version = target.getLong("revision") + 1000
            target.put("revision", version).put("updated_at_unix_ms", version)
                .put("modified_at", Instant.ofEpochMilli(version).toString())
            target.getJSONObject("zones").getJSONObject("path").put("stable_endpoint", "EXTERNAL_REVISION")
        }

        fun invoke(operation: String, payload: JSONObject, reply: (JSONObject?, String?) -> Unit) {
            requests.add(Request(operation, JSONObject(payload.toString()), payload))
            var value: JSONObject? = null
            var error: String? = null
            if (operation == "target") {
                check(payload.keys().asSequence().toSet() == setOf("canonical_memory_id"))
                check(payload.getString("canonical_memory_id") == CANONICAL_ID)
                if (targetFailure) { targetFailure = false; error = "xingshi.formal.access_denied" }
                else value = JSONObject(target.toString())
            } else {
                check(operation == "execute" && payload.keys().asSequence().toSet() == COMMAND_KEYS)
                check(payload.getString("canonical_memory_id") == CANONICAL_ID)
                check(payload.getString("password") == SYNTHETIC_PASSWORD && payload.getString("reason").isNotBlank())
                if (nextWriteError != null) { error = nextWriteError; nextWriteError = null }
                else if (payload.getString("expected_modified_at") != target.getString("modified_at")) {
                    error = "xingshi.formal.memory.maintenance_conflict"
                } else {
                    val prior = target.getLong("revision")
                    val zones = if (payload.getString("action") == "update") {
                        val draft = JSONObject(payload.getJSONObject("zones").toString())
                        check(draft.keys().asSequence().toSet() == ZONE_KEYS)
                        val previous = target.getJSONObject("zones")
                        for (key in ZONE_KEYS - setOf("memory_type", "path")) check(sameJson(draft.get(key), previous.get(key)))
                        draft
                    } else {
                        check(payload.getString("action") == "tombstone" && payload.isNull("zones"))
                        JSONObject(target.getJSONObject("zones").toString())
                            .put("body_parts", JSONArray().put(JSONObject().put("kind", "human_maintenance_tombstone")
                                .put("reason", payload.getString("reason"))))
                            .put("relations", JSONArray())
                            .put("memory_status", JSONObject().put("state", "damaged").put("objective_report", "SYNTHETIC_TOMBSTONE"))
                    }
                    val version = prior + 1000
                    target.put("zones", zones).put("revision", version).put("updated_at_unix_ms", version)
                        .put("modified_at", Instant.ofEpochMilli(version).toString())
                    val rawStoreTarget = JSONObject(target.toString()).apply { remove("modified_at") }
                    if (malformedWrite) { malformedWrite = false; rawStoreTarget.put("canonical_memory_id", "SYNTHETIC_WRONG_ID") }
                    value = JSONObject().put("target", rawStoreTarget).put("receipt", JSONObject()
                        .put("canonical_memory_id", CANONICAL_ID).put("prior_revision", prior).put("revision", version))
                }
            }
            if ((operation == "target" && deferTargets) || (operation == "execute" && deferWrites)) held.add(Held(reply, value, error))
            else reply(value, error)
        }
    }

    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject,
               screenshot: (String) -> Unit) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }
            return result.get()
        }
        fun idle() = instrumentation.waitForIdleSync()
        var scope = "memory-maintenance-view-a"
        val transport = Transport()
        lateinit var page: MemoryMaintenancePage
        lateinit var overlay: ScrollView
        fun find(key: String): View = page.findViewWithTag<View>("memory-maintenance:$key") ?: error("maintenance_view_missing:$key")
        fun edit(key: String) = find(key) as EditText
        fun status() = (find("status") as TextView).text.toString()
        fun currentDialog(): AlertDialog = MemoryMaintenancePage::class.java.getDeclaredField("dialog").let {
            it.isAccessible = true; it.get(page) as? AlertDialog ?: error("maintenance_view_dialog_missing")
        }
        fun noDialog() = MemoryMaintenancePage::class.java.getDeclaredField("dialog").let { it.isAccessible = true; it.get(page) == null }
        fun click(key: String) { main { check(find(key).isEnabled); check(find(key).performClick()) }; idle() }
        fun button(which: Int) { main { check(currentDialog().getButton(which).performClick()) }; idle() }
        fun password() = currentDialog().window!!.decorView.findViewWithTag<EditText>("memory-maintenance:password")
            ?: error("maintenance_view_password_missing")
        fun begin(action: String = "save") { click(action); button(AlertDialog.BUTTON_POSITIVE) }
        fun authorize() {
            main { password().setText(SYNTHETIC_PASSWORD) }
            button(AlertDialog.BUTTON_POSITIVE)
        }
        fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
            (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
        fun selectType(value: String) {
            main {
                val selector = find("type") as Spinner
                val index = (0 until selector.adapter.count).first { selector.adapter.getItem(it) == value }
                selector.setSelection(index)
            }; idle()
        }
        fun reset(beforeRead: () -> Unit = {}) {
            main {
                page.release(); transport.reset(); scope = "memory-maintenance-view-${System.nanoTime()}"
                beforeRead(); page.project(scope); page.setForeground(true)
            }; idle()
        }
        fun draft(path: String = "SYNTHETIC_EDITED_PATH") {
            main { edit("path:activity_scope").setText(path); edit("reason").setText("SYNTHETIC_HUMAN_REASON") }
        }
        fun rejected(expected: Int) {
            main {
                check(status() == activity.getString(expected))
                check(!transport.lastWrite().original.has("password"))
                check(noDialog())
            }
        }
        val parent = main { activity.window.decorView as ViewGroup }
        main {
            page = MemoryMaintenancePage(activity, UiDisplayProfile.resolve(100), CANONICAL_ID, transport::invoke, { scope })
            overlay = ScrollView(activity).apply {
                setBackgroundColor(Color.WHITE); setPadding(24, 72, 24, 40)
                addView(page, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }
            parent.addView(overlay, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            page.project(scope); page.setForeground(true)
        }
        try {
            idle()
            main {
                check(transport.readCount() == 1 && transport.writeCount() == 0)
                check(descendants(page).filterIsInstance<EditText>().size == 4)
                check((find("canonical-id") as TextView).text.toString() == CANONICAL_ID)
                check((find("type") as Spinner).selectedItem == "action.tool_event")
                for (key in listOf("source", "body", "relations", "report")) {
                    check(find("readonly:$key") is TextView && find("readonly:$key") !is EditText)
                    check(find("expand:$key").performClick())
                }
                check((find("readonly:body") as TextView).text.contains("SYNTHETIC_ORIGINAL_BODY"))
                check((find("readonly:source") as TextView).text.contains("SYNTHETIC_PID"))
                check((find("readonly:relations") as TextView).text.contains("SYNTHETIC_RELATION"))
            }
            idle(); screenshot("memory-maintenance-fixture-readonly")
            selectType("outbound.beichen_expression"); draft()
            click("save"); button(AlertDialog.BUTTON_NEGATIVE)
            main { check(noDialog() && transport.writeCount() == 0) }
            begin()
            val cancelledPassword = main {
                password().apply {
                    setText(SYNTHETIC_PASSWORD)
                    check(!isSaveEnabled && !isSaveFromParentEnabled && importantForAutofill == View.IMPORTANT_FOR_AUTOFILL_NO)
                }
            }
            button(AlertDialog.BUTTON_NEGATIVE)
            main { check(cancelledPassword.text.isEmpty() && noDialog() && transport.writeCount() == 0) }
            begin(); authorize()
            main {
                val request = transport.lastWrite()
                check(request.snapshot.keys().asSequence().toSet() == COMMAND_KEYS)
                check(request.snapshot.getJSONObject("zones").getString("memory_type") == "outbound.beichen_expression")
                check(request.snapshot.getJSONObject("zones").getJSONObject("path").getString("activity_scope") == "SYNTHETIC_EDITED_PATH")
                check(transport.readCount() == 1 && transport.writeCount() == 1)
                check(status() == activity.getString(R.string.ui_memory_maintenance_saved))
                check(!request.original.has("password") && noDialog())
                check(find("save").isEnabled)
            }
            idle(); screenshot("memory-maintenance-fixture-editor")
            report.put("memory_maintenance_original_fields_and_readonly_zones", true)
                .put("memory_maintenance_two_step_confirmation_and_secret_cleanup", true)
                .put("memory_maintenance_raw_commit_target_version_projection", true)

            reset(); draft("")
            val beforeTombstone = main { JSONObject(transport.target.getJSONObject("zones").toString()) }
            begin("tombstone"); authorize()
            main {
                check(transport.lastWrite().snapshot.isNull("zones"))
                val saved = transport.target.getJSONObject("zones")
                check(sameJson(saved.get("path"), beforeTombstone.get("path")))
                check(saved.getString("memory_type") == beforeTombstone.getString("memory_type"))
                check(saved.getJSONArray("relations").length() == 0)
                check(saved.getJSONObject("memory_status").getString("state") == "damaged")
                check(saved.getJSONArray("body_parts").getJSONObject(0).getString("kind") == "human_maintenance_tombstone")
                check(status() == activity.getString(R.string.ui_memory_maintenance_tombstoned))
            }
            report.put("memory_maintenance_tombstone_excludes_unsaved_type_path", true)

            reset(); draft()
            for (code in listOf("mobile.memory_maintenance.identity_denied", "xingshi.formal.invalid_request")) {
                main { transport.nextWriteError = code }
                begin(); authorize(); rejected(R.string.ui_memory_maintenance_rejected)
                main { check(find("save").isEnabled) }
            }
            main { check(transport.writeCount() == 2 && transport.readCount() == 1) }
            report.put("memory_maintenance_real_bridge_rejection_codes", true)

            reset(); draft(); begin()
            val backgroundPassword = main { password().apply { setText(SYNTHETIC_PASSWORD) } }
            main { page.setForeground(false) }
            idle()
            main {
                check(backgroundPassword.text.isEmpty() && noDialog() && transport.writeCount() == 0)
                check(!find("save").isEnabled)
                page.setForeground(true)
                check(transport.readCount() == 1 && edit("reason").text.toString() == "SYNTHETIC_HUMAN_REASON")
            }
            begin()
            val scopePassword = main { password().apply { setText(SYNTHETIC_PASSWORD) } }
            main { scope = "memory-maintenance-view-password-scope-change" }
            button(AlertDialog.BUTTON_POSITIVE)
            main {
                check(scopePassword.text.isEmpty() && noDialog() && transport.writeCount() == 0)
                page.project(scope)
                check(edit("reason").text.isEmpty())
            }
            report.put("memory_maintenance_background_and_scope_password_fences", true)

            reset(); draft("SYNTHETIC_CAS_DRAFT"); selectType("internal.beichen_thought")
            val oldModified = main { transport.target.getString("modified_at") }
            main { transport.externalRevision() }
            begin(); authorize(); rejected(R.string.ui_memory_maintenance_conflict)
            main {
                check(!find("save").isEnabled)
                val count = transport.requests.size
                repeat(3) { page.project(scope) }
                check(transport.requests.size == count)
            }
            click("reload")
            main {
                check(status() == activity.getString(R.string.ui_memory_maintenance_latest_ready))
                check(edit("path:activity_scope").text.toString() == "SYNTHETIC_CAS_DRAFT")
                check((find("type") as Spinner).selectedItem == "internal.beichen_thought")
                check(!find("save").isEnabled && transport.writeCount() == 1)
                check(transport.lastWrite().snapshot.getString("expected_modified_at") == oldModified)
            }
            idle(); screenshot("memory-maintenance-fixture-version-review")
            val latestModified = main { transport.target.getString("modified_at") }
            click("accept-latest")
            main {
                check(edit("path:activity_scope").text.toString() == "SYNTHETIC_CAS_DRAFT")
                check((find("type") as Spinner).selectedItem == "internal.beichen_thought")
                check(edit("reason").text.toString() == "SYNTHETIC_HUMAN_REASON" && find("save").isEnabled)
            }
            begin(); authorize()
            main {
                check(transport.lastWrite().snapshot.getString("expected_modified_at") == latestModified)
                check(status() == activity.getString(R.string.ui_memory_maintenance_saved))
            }
            report.put("memory_maintenance_cas_requires_explicit_read_adoption", true)

            reset(); draft("SYNTHETIC_BACKGROUND_DRAFT")
            main { transport.deferWrites = true }
            begin(); authorize()
            main {
                check(transport.held.size == 1 && transport.writeCount() == 1)
                page.setForeground(false)
                check(!transport.lastWrite().original.has("password"))
                check(status() == activity.getString(R.string.ui_memory_maintenance_unknown))
                page.setForeground(true)
                val late = transport.held.removeAt(0)
                transport.deferWrites = false; late.reply(late.value, late.error)
                check(status() == activity.getString(R.string.ui_memory_maintenance_unknown))
                check(!find("save").isEnabled)
                val count = transport.requests.size
                repeat(3) { page.project(scope) }
                check(transport.requests.size == count)
            }
            click("reload")
            main { check(!find("save").isEnabled && transport.writeCount() == 1) }
            click("accept-latest")
            main {
                check(edit("path:activity_scope").text.toString() == "SYNTHETIC_BACKGROUND_DRAFT")
                check(find("save").isEnabled && transport.writeCount() == 1)
            }
            report.put("memory_maintenance_background_unknown_never_resends", true)

            reset(); draft(); main { transport.nextWriteError = "SYNTHETIC_UNKNOWN_TRANSPORT" }
            begin(); authorize(); rejected(R.string.ui_memory_maintenance_unknown)
            main {
                check(!find("save").isEnabled)
                val count = transport.requests.size; repeat(3) { page.project(scope) }; check(transport.requests.size == count)
            }
            reset(); draft(); main { transport.malformedWrite = true }
            begin(); authorize(); rejected(R.string.ui_memory_maintenance_unknown)
            main { check(!find("save").isEnabled && transport.writeCount() == 1) }
            report.put("memory_maintenance_unknown_or_malformed_not_treated_as_rejection", true)

            reset { transport.deferTargets = true }
            main {
                check(transport.held.size == 1)
                val old = transport.held.removeAt(0)
                old.value!!.getJSONObject("zones").getJSONArray("body_parts").getJSONObject(0).put("text", "SYNTHETIC_STALE_SCOPE")
                scope = "memory-maintenance-view-new-scope"; transport.deferTargets = false
                transport.target.getJSONObject("zones").getJSONArray("body_parts").getJSONObject(0).put("text", "SYNTHETIC_CURRENT_SCOPE")
                page.project(scope); old.reply(old.value, old.error)
                check(find("expand:body").performClick())
                val text = (find("readonly:body") as TextView).text
                check(text.contains("SYNTHETIC_CURRENT_SCOPE") && !text.contains("SYNTHETIC_STALE_SCOPE"))
            }
            reset { transport.targetFailure = true }
            main {
                check(status() == activity.getString(R.string.ui_memory_maintenance_read_failed))
                val count = transport.requests.size; repeat(3) { page.project(scope) }; check(transport.requests.size == count)
            }
            click("reload")
            main { check(find("save").isEnabled && transport.readCount() == 2) }
            report.put("memory_maintenance_stale_scope_and_read_failure_no_auto_retry", true)

            reset()
            main { (find("type") as Spinner).setSelection((find("type") as Spinner).adapter.count - 1) }
            idle()
            val custom = main { descendants(currentDialog().window!!.decorView).filterIsInstance<EditText>().single() }
            main { custom.setText("INVALID_NO_SEPARATOR") }; button(AlertDialog.BUTTON_POSITIVE)
            main { check(currentDialog().isShowing && custom.error != null) }
            main { custom.setText("legacy.custom") }; button(AlertDialog.BUTTON_POSITIVE)
            main { check(noDialog() && (find("type") as Spinner).selectedItem == "legacy.custom") }
            draft(); begin(); authorize()
            main { check(transport.lastWrite().snapshot.getJSONObject("zones").getString("memory_type") == "legacy.custom") }
            report.put("memory_maintenance_current_and_custom_type_contract", true)

            reset(); draft(); main { transport.deferWrites = true }
            begin(); authorize()
            main {
                val late = transport.held.removeAt(0)
                page.release()
                check(!transport.lastWrite().original.has("password") && noDialog())
                late.reply(late.value, late.error)
                check(!find("save").isEnabled && !find("reload").isEnabled)
                check(descendants(page).filterIsInstance<EditText>().isEmpty())
            }
            report.put("memory_maintenance_release_revokes_view_and_pending_secret", true)
                .put("memory_maintenance_actual_view_scripted_transport", true)
                .put("memory_maintenance_view_fixture_no_business_or_model_writes", true)
                .put("memory_maintenance_view_fixture_password_is_synthetic", true)
        } finally {
            main { page.release(); parent.removeView(overlay) }
        }
    }

    private fun targetFixture(): JSONObject {
        val version = Instant.parse("2026-10-04T00:00:00.000Z").toEpochMilli()
        val zones = JSONObject().put("zone_schema_version", 1).put("canonical_memory_id", CANONICAL_ID)
            .put("path", JSONObject().put("ingress_domain", "yichen_native").put("stable_endpoint", "beichen-global")
                .put("activity_scope", "SYNTHETIC_ACTIVITY"))
            .put("memory_type", "action.tool_event")
            .put("source_identity", JSONObject().put("actor", JSONObject().put("kind", "human").put("pid", "SYNTHETIC_PID"))
                .put("source", JSONObject().put("fixture", true)).put("identity_snapshot", JSONObject().put("fixture", true)))
            .put("body_parts", JSONArray().put(JSONObject().put("kind", "text").put("text", "SYNTHETIC_ORIGINAL_BODY")))
            .put("relations", JSONArray().put(JSONObject().put("kind", "context").put("record", "SYNTHETIC_RELATION")))
            .put("memory_status", JSONObject().put("state", "complete").put("objective_report", JSONObject.NULL))
        return JSONObject().put("workspace_id", "SYNTHETIC_WORKSPACE").put("canonical_memory_id", CANONICAL_ID)
            .put("revision", version).put("created_at_unix_ms", version).put("updated_at_unix_ms", version)
            .put("modified_at", Instant.ofEpochMilli(version).toString()).put("zones", zones)
    }

    private fun sameJson(left: Any?, right: Any?): Boolean = when {
        left is JSONObject && right is JSONObject -> left.keys().asSequence().toSet().let { keys ->
            keys == right.keys().asSequence().toSet() && keys.all { sameJson(left.get(it), right.get(it)) }
        }
        left is JSONArray && right is JSONArray -> left.length() == right.length()
            && (0 until left.length()).all { sameJson(left.get(it), right.get(it)) }
        else -> left == right
    }
}
