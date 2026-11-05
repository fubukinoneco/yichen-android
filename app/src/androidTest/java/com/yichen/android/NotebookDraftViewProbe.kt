package com.yichen.android

import android.app.AlertDialog
import android.app.Instrumentation
import android.graphics.Color
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Actual Views; synthetic protected transport, never real password/model/write evidence. */
internal object NotebookDraftViewProbe {
    fun verifyCheckpoint(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }; return result.get()
        }
        val keys = listOf("current_inner_state", "ideas_and_wishes", "temporary_memo",
            "self_reflection_reference", "interests_and_arrangements", "emotion_calibration")
        fun projection() = JSONObject().put("rows", JSONArray(keys.map { key ->
            JSONObject().put("field_key", key).put("display_name", key).put("guidance", "SYNTHETIC_GUIDANCE")
                .put("content", "SYNTHETIC_COMMITTED:$key").put("reason", if (key == keys.last()) "SYNTHETIC_REASON" else JSONObject.NULL)
                .put("expression_scope", JSONArray()).put("revision", 4).put("modified_by", "SYNTHETIC_AUTHOR")
                .put("modified_at", JSONObject.NULL)
        })).put("total", 6).put("prompt", JSONObject().put("section", "notebook").put("source", "configuration").put("state", "unavailable"))
        var scope = "SYNTHETIC_CHECKPOINT_NOTEBOOK_A"
        var writes = 0
        var held: (() -> Unit)? = null
        fun create(percent: Int) = NotebookPage(activity, UiDisplayProfile.resolve(percent), { operation, payload, reply ->
            if (operation == "read") reply(projection(), null) else {
                check(operation == "save"); writes++
                check(payload.getLong("expected_revision") == 4L)
                held = { reply(null, "mobile.notebook.write_unknown") }
            }
        }, { scope })
        lateinit var page: NotebookPage
        val parent = main { activity.window.decorView as ViewGroup }
        val overlay = main { ScrollView(activity).also { page = create(50); it.addView(page); parent.addView(it) } }
        fun find(key: String) = page.findViewWithTag<View>("notebook:$key") ?: error("notebook_checkpoint_missing:$key")
        try {
            main { page.project(scope); page.setForeground(true); (find("field") as Spinner).setSelection(5) }
            instrumentation.waitForIdleSync()
            val checkpoint = main {
                (find("editor") as EditText).setText("SYNTHETIC_REBUILD_CONTENT")
                (find("reason-editor") as EditText).setText("SYNTHETIC_REBUILD_REASON")
                check(find("save").isEnabled && find("save").performClick())
                val shown = NotebookPage::class.java.getDeclaredField("dialog").apply { isAccessible = true }.get(page) as AlertDialog
                val password = shown.window!!.decorView.findViewWithTag<EditText>("notebook:password")
                    ?: error("notebook_checkpoint_password_missing")
                password.setText("SYNTHETIC_CHECKPOINT_SECRET")
                check(!page.checkpoint()!!.toString().contains("SYNTHETIC_CHECKPOINT_SECRET"))
                check(shown.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
                page.checkpoint()!!.also {
                    check(!it.toString().contains("SYNTHETIC_CHECKPOINT_SECRET"))
                    check(it.getJSONObject("drafts").getJSONObject(keys.last()).getBoolean("unknown"))
                }
            }
            main {
                overlay.removeView(page)
                page = create(150); overlay.addView(page)
                page.project(scope, checkpoint); page.setForeground(true)
                held!!.invoke(); held = null
            }
            instrumentation.waitForIdleSync()
            main {
                check((find("editor") as EditText).text.toString() == "SYNTHETIC_REBUILD_CONTENT")
                check((find("reason-editor") as EditText).text.toString() == "SYNTHETIC_REBUILD_REASON")
                check((find("field") as Spinner).selectedItemPosition == 5)
                check(!find("save").isEnabled && writes == 1)
                val draft = page.checkpoint()!!.getJSONObject("drafts").getJSONObject(keys.last())
                check(draft.getLong("revision") == 4L && draft.getBoolean("review") && draft.getBoolean("unknown"))
                scope = "SYNTHETIC_CHECKPOINT_NOTEBOOK_B"
                page.project(scope, checkpoint); page.setForeground(true)
                check((find("editor") as EditText).text.toString() == "SYNTHETIC_COMMITTED:${keys.first()}")
                check(!page.hasUnsavedChanges() && writes == 1)
            }
            report.put("notebook_checkpoint_actual_views_nonsecret_revision_unknown_and_scope", true)
                .put("notebook_checkpoint_transport", "synthetic_one_held_save_no_business_write_no_model")
        } finally { main { page.release(); parent.removeView(overlay) } }
    }

    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject,
               screenshot: (String) -> Unit) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }; return result.get()
        }
        fun idle() = instrumentation.waitForIdleSync()
        val keys = listOf("current_inner_state", "ideas_and_wishes", "temporary_memo",
            "self_reflection_reference", "interests_and_arrangements", "emotion_calibration")
        val records = keys.map { key -> JSONObject().put("field_key", key).put("display_name", key)
            .put("guidance", "SYNTHETIC_GUIDANCE:$key").put("content", "SYNTHETIC_COMMITTED:$key")
            .put("reason", if (key == "emotion_calibration") "SYNTHETIC_REASON" else JSONObject.NULL)
            .put("expression_scope", if (key == "emotion_calibration") JSONArray(listOf("expression", "casual_chat")) else JSONArray())
            .put("revision", 0).put("modified_by", "beichen").put("modified_at", JSONObject.NULL) }
        fun projection() = JSONObject().put("rows", JSONArray(records.map { JSONObject(it.toString()) })).put("total", 6)
            .put("prompt", JSONObject().put("section", "notebook").put("source", "configuration")
                .put("state", "available").put("content", "SYNTHETIC_COMMITTED_PROMPT"))
        var scope = "notebook-draft-fixture-a"
        var unknown = false
        var deferred = false
        val saves = mutableListOf<JSONObject>()
        val held = mutableListOf<() -> Unit>()
        lateinit var page: NotebookPage
        lateinit var overlay: ScrollView
        fun find(key: String) = page.findViewWithTag<View>("notebook:$key") ?: error("notebook_draft_view_missing:$key")
        fun text(key: String) = (find(key) as TextView).text.toString()
        fun dialog() = NotebookPage::class.java.getDeclaredField("dialog").apply { isAccessible = true }.get(page) as AlertDialog
        fun password(shown: AlertDialog) = shown.findViewById<ViewGroup>(android.R.id.content)
            .findViewWithTag<EditText>("notebook:password") ?: error("notebook_password_view_missing")
        fun select(index: Int) { main { (find("field") as Spinner).setSelection(index) }; idle() }
        fun edit(value: String) { main { (find("editor") as EditText).setText(value) }; idle() }
        fun submit() {
            main {
                check(find("save").isEnabled && find("save").performClick())
                val shown = dialog(); val secret = password(shown)
                check(!secret.isSaveEnabled && !secret.isSaveFromParentEnabled)
                secret.setText("SYNTHETIC_THIS_OPERATION_PASSWORD")
                check(shown.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
                check(secret.text.isEmpty())
            }; idle()
        }
        fun refresh() { main { check(find("refresh").isEnabled && find("refresh").performClick()) }; idle() }
        fun reconcile() {
            main {
                check(find("reconcile").isEnabled && find("reconcile").performClick())
                check(dialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick())
            }; idle()
        }
        val parent = main { activity.window.decorView as ViewGroup }
        main {
            page = NotebookPage(activity, UiDisplayProfile.resolve(100), { operation, payload, reply ->
                if (operation == "read") {
                    check(payload.length() == 0); reply(projection(), null)
                } else {
                    check(operation == "save")
                    check((0 until payload.names()!!.length()).map { payload.names()!!.getString(it) }.toSet()
                        == setOf("field_key", "content", "expected_revision", "password"))
                    check(payload.getString("password") == "SYNTHETIC_THIS_OPERATION_PASSWORD")
                    saves.add(JSONObject(payload.toString()))
                    val row = records.first { it.getString("field_key") == payload.getString("field_key") }
                    val deliver: () -> Unit = if (row.getLong("revision") != payload.getLong("expected_revision")) {
                        { reply(null, "notebook.active_note_revision_conflict") }
                    } else {
                        row.put("content", payload.getString("content").trim()).put("revision", row.getLong("revision") + 1)
                            .put("modified_by", "SYNTHETIC_SOCIAL_PID").put("modified_at", "SYNTHETIC_TIME")
                        val value = JSONObject().put("result", projection().put("applied", true).put("row", JSONObject(row.toString())))
                            .put("candidate_sha256", "0".repeat(64)).put("reauth_receipt_id", "SYNTHETIC_NOTEBOOK_RECEIPT")
                        if (unknown) { { reply(null, "mobile.notebook.write_unknown") } } else { { reply(value, null) } }
                    }
                    if (deferred) held.add(deliver) else deliver()
                }
            }, { scope })
            overlay = ScrollView(activity).apply { setBackgroundColor(Color.WHITE); setPadding(24, 72, 24, 40); addView(page) }
            parent.addView(overlay, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            page.project(scope); page.setForeground(true)
        }
        try {
            idle()
            keys.indices.forEach { index ->
                select(index)
                edit(when (index) { 0 -> "SYNTHETIC_UNSAVED_FIRST"; 2 -> "SYNTHETIC_UNSAVED_SECOND"; else -> "SYNTHETIC_UNSAVED:${keys[index]}" })
            }
            main { (find("reason-editor") as EditText).setText("SYNTHETIC_EMOTION_REASON_DRAFT") }
            select(0)
            refresh()
            main {
                check(text("editor") == "SYNTHETIC_UNSAVED_FIRST")
                check(text("content") == "SYNTHETIC_COMMITTED:${keys.first()}")
                check(page.hasUnsavedChanges() && (find("field") as Spinner).selectedItemPosition == 0)
            }
            keys.indices.forEach { index ->
                select(index)
                main {
                    check(text("editor") == when (index) { 0 -> "SYNTHETIC_UNSAVED_FIRST"; 2 -> "SYNTHETIC_UNSAVED_SECOND"; else -> "SYNTHETIC_UNSAVED:${keys[index]}" })
                    check(text("content") == "SYNTHETIC_COMMITTED:${keys[index]}")
                }
            }
            main { check(text("reason-editor") == "SYNTHETIC_EMOTION_REASON_DRAFT") }
            select(0)
            report.put("notebook_all_six_drafts_and_emotion_reason_preserved", true)
            lateinit var cancelled: AlertDialog
            lateinit var cancelledSecret: EditText
            lateinit var old: AlertDialog
            lateinit var oldSecret: EditText
            main {
                check(find("save").isEnabled && find("save").performClick())
                cancelled = dialog(); cancelledSecret = password(cancelled)
                cancelledSecret.setText("SYNTHETIC_CANCELLED_PASSWORD")
                check(cancelled.getButton(AlertDialog.BUTTON_NEGATIVE).performClick())
            }
            // Dialog dismissal notifies its listener through the main message queue.
            idle()
            main {
                check(!cancelled.isShowing && cancelledSecret.text.isEmpty() && saves.isEmpty())
                check(find("save").isEnabled && find("save").performClick())
                old = dialog(); oldSecret = password(old)
                oldSecret.setText("SYNTHETIC_OLD_DIALOG_PASSWORD")
                page.setForeground(false)
            }
            idle()
            main {
                check(!old.isShowing && oldSecret.text.isEmpty() && saves.isEmpty())
                page.setForeground(true); old.getButton(AlertDialog.BUTTON_POSITIVE).performClick()
            }
            idle()
            main {
                check(oldSecret.text.isEmpty())
                check(saves.isEmpty() && text("editor") == "SYNTHETIC_UNSAVED_FIRST")
            }
            submit()
            main { check(saves.size == 1 && saves.single().getLong("expected_revision") == 0L && !find("save").isEnabled) }
            listOf(1, 3, 4, 5).forEach { index ->
                select(index)
                main {
                    check(text("editor") == "SYNTHETIC_UNSAVED:${keys[index]}")
                    check(find("discard").isEnabled && find("discard").performClick())
                    check(dialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick())
                }; idle()
            }
            select(2); main { check(text("editor") == "SYNTHETIC_UNSAVED_SECOND") }
            report.put("notebook_drafts_refresh_selection_and_single_field_save", true)
            report.put("notebook_password_cancel_hidden_dialog_and_clear", true)
            main { records[2].put("revision", 1).put("content", "SYNTHETIC_MODEL_CHANGE") }
            submit()
            main { check(saves.size == 2 && text("editor") == "SYNTHETIC_UNSAVED_SECOND" && !find("save").isEnabled && !find("reconcile").isEnabled) }
            refresh()
            main { check(saves.size == 2 && text("editor") == "SYNTHETIC_UNSAVED_SECOND" && !find("save").isEnabled) }
            reconcile(); submit()
            main { check(saves.size == 3 && saves.last().getLong("expected_revision") == 1L) }
            report.put("notebook_cas_requires_read_and_explicit_reconciliation", true)
            select(0); edit("SYNTHETIC_UNKNOWN_WRITE")
            main { unknown = true }; submit()
            main {
                check(saves.size == 4 && text("editor") == "SYNTHETIC_UNKNOWN_WRITE" && !find("save").isEnabled)
                check(text("draft-status") == activity.getString(R.string.ui_notebook_edit_unknown, 1L))
            }
            screenshot("notebook-draft-fixture-unknown-write")
            refresh()
            main { check(saves.size == 4 && !find("save").isEnabled && text("editor") == "SYNTHETIC_UNKNOWN_WRITE") }
            reconcile()
            main { check(saves.size == 4 && !find("save").isEnabled && !page.hasUnsavedChanges()); unknown = false }
            report.put("notebook_unknown_write_no_replay_and_explicit_resolution", true)
            edit("SYNTHETIC_BACKGROUND_SAVE"); main { deferred = true }; submit()
            main { page.setForeground(false); held.removeAt(0).invoke(); deferred = false; page.setForeground(true) }; idle()
            main { check(saves.size == 5 && !find("save").isEnabled && text("editor") == "SYNTHETIC_BACKGROUND_SAVE") }
            reconcile(); edit("SYNTHETIC_DETACHED_SAVE"); main { deferred = true }; submit()
            main { parent.removeView(overlay); held.removeAt(0).invoke() }; idle()
            main { check(!page.hasUnsavedChanges() && text("editor").isEmpty() && text("content").isEmpty() && !find("save").isEnabled) }
            report.put("notebook_background_write_unknown_and_detach_cleanup", true)
        } finally { main { page.release(); parent.removeView(overlay) } }
    }
}
