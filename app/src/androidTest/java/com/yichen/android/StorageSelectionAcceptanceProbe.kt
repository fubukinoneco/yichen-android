package com.yichen.android

import android.app.AlertDialog
import android.os.SystemClock
import android.text.format.Formatter
import android.view.View
import android.view.ViewGroup
import android.widget.CheckBox
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Test APK only. Reuses the next real attachment batch; no extra Run or fabricated upload. */
internal class StorageSelectionAcceptanceProbe(
    private val current: () -> MainActivity,
    private val onMain: (() -> Unit) -> Unit,
    private val fail: (String) -> Nothing,
    private val inspectUploaded: (String) -> JSONObject,
) {
    private data class Copy(val token: String, val name: String, val size: Long, val modified: Long, val sha256: String)
    private var baseline: Set<String>? = null
    private var copies = emptyList<Copy>()
    private var scope: JSONObject? = null
    private var session = ""
    private var deleteAttempted = false
    private val evidence = JSONObject().put("device_executed", true).put("extra_run_submitted", false)
        .put("speech_selection_validated", false).put("select_all_validated", false).put("busy_rejection_validated", false)

    private fun requireSafe(value: Boolean, code: String) { if (!value) fail("storage_acceptance.$code") }
    private fun <T> main(action: () -> T): T {
        val value = AtomicReference<T>()
        val failure = AtomicReference<Throwable?>()
        onMain { try { value.set(action()) } catch (error: Throwable) { failure.set(error) } }
        failure.get()?.let { throw it }
        return value.get()
    }
    private fun property(target: Any, name: String): Any? {
        var type: Class<*>? = target.javaClass
        while (type != null) {
            type.declaredFields.firstOrNull { it.name == name }?.let { field ->
                return field.apply { isAccessible = true }.get(target)
            }
            type = type.superclass
        }
        fail("storage_acceptance.original_field_missing")
    }
    private fun owner() = property(current(), "owner")!!
    private fun port() = property(owner(), "userAttachmentPort") as MobileUserAttachmentPort
    private fun identity() = owner().javaClass.getMethod("currentIdentity").apply { isAccessible = true }.invoke(owner()) as JSONObject
    private fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
        (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
    private fun clickTag(tag: String) {
        val control = descendants(current().window.decorView).singleOrNull { it.tag == tag && it.isShown }
            ?: fail("storage_acceptance.original_control_missing")
        requireSafe(control.isEnabled && control.performClick(), "original_control_unavailable")
    }
    private fun dialog(): AlertDialog {
        val page = property(current(), "storageDetailsPage") ?: fail("storage_acceptance.original_page_missing")
        val cleanup = property(page, "cleanup")!!
        return property(cleanup, "dialog") as? AlertDialog ?: fail("storage_acceptance.original_dialog_missing")
    }
    private fun rows() = descendants(dialog().window!!.decorView).filterIsInstance<CheckBox>()
        .filter { it.tag != "storage:select-all-page" }
    private fun all() = descendants(dialog().window!!.decorView).filterIsInstance<CheckBox>()
        .singleOrNull { it.tag == "storage:select-all-page" }
        ?: fail("storage_acceptance.select_all_control_missing")
    private fun name(row: CheckBox) = row.text.toString().substringBefore('\n')
    private fun await(code: String, predicate: () -> Boolean) {
        val end = SystemClock.elapsedRealtime() + 20_000L
        while (!predicate()) { requireSafe(SystemClock.elapsedRealtime() < end, code); SystemClock.sleep(40) }
    }

    /** Call before this batch opens the actual system picker, not after arbitrary existing copies. */
    fun armUploadBatch() = main {
        requireSafe(baseline == null, "batch_already_armed")
        val identity = identity()
        requireSafe(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready"), "authenticated_identity_required")
        scope = JSONObject().put("auth_session_id", identity.getString("auth_session_id"))
            .put("generation", identity.getLong("generation"))
        session = property(property(owner(), "selectedProjection")!!, "metadata")!!.let {
            property(it, "sessionId") as String
        }
        baseline = port().snapshot().map { it.token }.toSet()
        requireSafe(baseline!!.isEmpty(), "preexisting_pending_attachments")
    }

    /** Capture original Prepared objects only after this batch's real picker/copy finishes. */
    fun capturePickedCopies() = main {
        requireSafe(baseline != null && copies.isEmpty(), "batch_not_armed_or_already_captured")
        val selected = port().snapshot().filter { it.token !in baseline!! }
        requireSafe(selected.size in 3..8, "three_new_picker_copies_required")
        copies = selected.map { Copy(it.token, it.file.name, it.size, it.file.lastModified(), it.sha256) }
        requireSafe(copies.map { it.name }.distinct().size == copies.size, "duplicate_fixture")
    }

    private fun witness(runId: String, missing: List<String> = emptyList()) {
        requireSafe(copies.size >= 3 && scope != null, "real_picker_capture_required")
        val request = JSONObject(scope.toString()).put("session_id", session).put("run_id", runId)
            .put("missing", JSONArray(missing)).put("items", JSONArray(copies.map {
                JSONObject().put("token", it.token).put("name", it.name).put("size_bytes", it.size)
                    .put("modified_at_unix_ms", it.modified).put("sha256", it.sha256)
            }))
        val result = inspectUploaded(request.toString())
        requireSafe(result.optBoolean("verified") && result.getInt("missing_count") == missing.size &&
            result.optBoolean("original_consume_verified") == runId.isNotBlank(), "original_receipt_witness_failed")
    }
    private fun open() {
        main {
            val route = property(current(), "navigation") as List<*>
            if (route.last() != "storage") listOf("nav:home", "nav:settings", "setting:framework", "setting:storage").forEach(::clickTag)
        }
        await("storage_page_not_ready") { main {
            descendants(current().window.decorView).any { it.tag == "storage:cleanup" && it.isShown && it.isEnabled }
        } }
        main { clickTag("storage:cleanup") }
        await("new_copies_not_on_loaded_page") { main { rows().map(::name).containsAll(copies.map { it.name }) } }
        main {
            requireSafe(rows().none { it.isChecked } && !all().isChecked, "initial_selection_not_empty")
            for (copy in copies) {
                val row = rows().single { name(it) == copy.name }
                requireSafe(row.text.toString().startsWith(copy.name + "\n" + Formatter.formatFileSize(current(), copy.size)), "name_size_not_rendered")
            }
        }
    }
    private fun choose(names: Set<String>) = main {
        requireSafe(names.isNotEmpty() && names.all { name -> copies.any { it.name == name } }, "unknown_selection_forbidden")
        for (row in rows()) if (name(row) in names) {
            requireSafe(row.isEnabled && !row.isChecked, "fixture_checkbox_unavailable")
            row.performClick()
        }
        requireSafe(rows().filter { it.isChecked }.map(::name).toSet() == names, "selection_not_exact")
        requireSafe(dialog().getButton(AlertDialog.BUTTON_POSITIVE).isEnabled, "selection_not_admitted")
    }
    private fun preview() {
        val selected = main { rows().filter { it.isChecked }.map(::name).toSet() }
        requireSafe(selected.isNotEmpty() && selected.all { value -> copies.any { it.name == value } }, "unknown_preview_forbidden")
        main { dialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick() }
        await("second_confirmation_not_shown") { main {
            dialog().getButton(AlertDialog.BUTTON_POSITIVE).text == current().getString(R.string.ui_storage_cleanup_delete)
        } }
        main {
            val rendered = descendants(dialog().window!!.decorView).filterIsInstance<TextView>()
                .flatMap { Regex("[0-9a-f]{32}\\.[a-z0-9]{1,10}").findAll(it.text).map { match -> match.value }.toList() }.toSet()
            requireSafe(rendered == selected, "second_confirmation_selection_not_exact")
        }
    }
    private fun cancel() = main { dialog().getButton(AlertDialog.BUTTON_NEGATIVE).performClick() }

    /** Optional: only while these actual picker files naturally remain ready, before original submit. */
    fun verifyNaturalPendingBusy() {
        main { requireSafe(port().snapshot().map { it.token }.containsAll(copies.map { it.token }), "natural_picker_pending_required") }
        open(); witness(""); choose(setOf(copies.first().name))
        main { dialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick() }
        await("natural_busy_not_rendered") { main { descendants(dialog().window!!.decorView).filterIsInstance<TextView>()
            .any { it.text == current().getString(R.string.ui_storage_cleanup_busy) } } }
        cancel(); witness("")
        evidence.put("busy_rejection_validated", true)
    }

    /** After the same batch's successful original submit/ACK and complete natural idle. */
    fun verifyConsumedSelectionAndDelete(runId: String): JSONObject {
        requireSafe(runId.isNotBlank() && !deleteAttempted, "original_run_required_or_delete_already_attempted")
        witness(runId)
        main { requireSafe(port().snapshot().none { prepared -> copies.any { it.token == prepared.token } }, "original_consume_not_finished") }
        open(); choose(setOf(copies.first().name)); preview(); cancel(); witness(runId)
        evidence.put("single_selection_and_confirmation_cancel_validated", true)
        open(); choose(copies.take(2).map { it.name }.toSet()); preview(); cancel(); witness(runId)
        evidence.put("multi_selection_and_confirmation_cancel_validated", true)
        open()
        val fixtureOnlyPage = main { rows().isNotEmpty() && rows().all { row -> copies.any { it.name == name(row) } } }
        if (fixtureOnlyPage) {
            main {
                requireSafe(all().isEnabled, "select_all_not_enabled")
                all().performClick()
                requireSafe(rows().all { it.isChecked }, "select_all_not_exact")
            }
            preview(); cancel(); witness(runId); evidence.put("select_all_validated", true)
        } else {
            cancel(); evidence.put("select_all_not_validated_reason", "loaded_page_contains_nonfixture_copies")
        }
        open(); choose(setOf(copies.first().name)); preview()
        deleteAttempted = true
        main { dialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick() }
        val expected = current().getString(R.string.ui_storage_cleanup_result, 1,
            Formatter.formatFileSize(current(), copies.first().size), 0)
        await("one_copy_delete_result_not_rendered") { main { descendants(dialog().window!!.decorView)
            .filterIsInstance<TextView>().any { it.text == expected } } }
        witness(runId, listOf(copies.first().name))
        main { dialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick() }
        return evidence.put("one_selected_copy_deleted", true).put("unselected_fixture_copies_unchanged", true)
            .put("delete_ui_click_count", 1).put("fixture_count", copies.size)
            .put("not_validated", JSONArray(listOf("speech_selection", "all_ui_layouts", "external_original_file_preservation")))
    }
}
