package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.app.Instrumentation
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Opt-in SDK View fixtures only; no owner, credentials, user writes, or models. */
internal object NativeLibrarySemanticsProbe {
    private data class Request(val operation: String, val payload: JSONObject,
        val reply: (JSONObject?, String?) -> Unit)

    fun verify(activity: Activity, instrumentation: Instrumentation): JSONObject {
        var checks = 0
        fun requireCheck(value: Boolean, name: String) { check(value) { "native_library_semantics.$name" }; checks++ }
        fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
            (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
        fun has(view: View, value: String) = descendants(view).any { it is TextView && it.text.toString() == value }
        fun dialog(page: Any) = page.javaClass.getDeclaredField("dialog").apply { isAccessible = true }.get(page) as AlertDialog
        val keys = listOf("current_inner_state", "ideas_and_wishes", "temporary_memo", "self_reflection_reference",
            "interests_and_arrangements", "emotion_calibration")
        fun notebook(value: String, revision: Long) = JSONObject().put("total", 6).put("rows", JSONArray(keys.map { key ->
            JSONObject().put("field_key", key).put("display_name", key).put("guidance", "SYNTHETIC_GUIDANCE")
                .put("content", value).put("reason", JSONObject.NULL).put("expression_scope", JSONArray())
                .put("revision", revision).put("modified_at", JSONObject.NULL).put("modified_by", "SYNTHETIC_AUTHOR")
        })).put("prompt", JSONObject().put("section", "notebook").put("source", "configuration").put("state", "unavailable"))
        fun social() = JSONObject().put("governance_revision", 1).put("person_id", "SYNTHETIC_PERSON")
            .put("groups", JSONObject().put("records", JSONArray())).put("assignable_permissions", JSONArray())
        val profile = UiDisplayProfile.resolve(100)
        var failure: Throwable? = null
        instrumentation.runOnMainSync {
            val parent = activity.window.decorView as ViewGroup
            val content = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
            val overlay = ScrollView(activity).apply { addView(content) }
            parent.addView(overlay)
            try {
                val details = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
                content.addView(details)
                ReadableDetails.fields(details, profile, JSONObject()
                    .put("objective_identity_attributes", JSONObject().put("name", "SYNTHETIC_LONG_CJK_长中文姓名与混合Identifier")
                        .put("unknown_null_field", JSONObject.NULL))
                    .put("unknown_array_field", JSONArray((0..120).map { "SYNTHETIC_ITEM_$it" })))
                requireCheck(!has(details, "SYNTHETIC_LONG_CJK_长中文姓名与混合Identifier"), "nested_fields_lazy")
                val identity = descendants(details).filterIsInstance<TextView>().first { it.text.toString() == activity.getString(R.string.ui_detail_identity_attributes) }
                (identity.parent as View).performClick()
                requireCheck(has(details, "SYNTHETIC_LONG_CJK_长中文姓名与混合Identifier") && has(details, "unknown_null_field"), "named_unknown_and_long_fields_preserved")
                val array = descendants(details).filterIsInstance<TextView>().first { it.text.toString() == "unknown_array_field" }
                (array.parent as View).performClick()
                requireCheck(has(details, "SYNTHETIC_ITEM_49") && !has(details, "SYNTHETIC_ITEM_50"), "first_array_batch_50")
                descendants(details).filterIsInstance<android.widget.Button>().single().performClick()
                requireCheck(has(details, "SYNTHETIC_ITEM_99") && !has(details, "SYNTHETIC_ITEM_100"), "second_array_batch_50")
                descendants(details).filterIsInstance<android.widget.Button>().single().performClick()
                requireCheck(has(details, "SYNTHETIC_ITEM_120") && descendants(details).none { it is android.widget.Button }, "all_array_values_reachable_without_truncation")
                content.removeView(details)

                var scope = "SYNTHETIC_LIBRARY_SCOPE"
                val noteRequests = mutableListOf<Request>()
                val note = NotebookPage(activity, profile, { operation, payload, reply ->
                    noteRequests.add(Request(operation, JSONObject(payload.toString()), reply))
                }, { scope })
                content.addView(note)
                note.setReadBlocked(true); note.project(scope); note.setForeground(true)
                requireCheck(noteRequests.isEmpty(), "notebook_initial_lock_no_read")
                note.setReadBlocked(false)
                val stale = noteRequests.single()
                note.setReadBlocked(true); stale.reply(notebook("SYNTHETIC_STALE", 1), null)
                requireCheck(!has(note, "SYNTHETIC_STALE"), "notebook_late_read_hidden")
                note.setReadBlocked(false); noteRequests.last().reply(notebook("SYNTHETIC_BASE", 1), null)
                note.findViewWithTag<View>("notebook:edit-toggle").performClick()
                requireCheck(note.findViewWithTag<View>("notebook:draft-body").visibility == View.VISIBLE,
                    "notebook_read_to_visible_editor")
                val editor = note.findViewWithTag<EditText>("notebook:editor")
                editor.setText("SYNTHETIC_ACCEPTED_DRAFT")
                note.findViewWithTag<View>("notebook:save").performClick()
                val confirmation = dialog(note)
                confirmation.window!!.decorView.findViewWithTag<EditText>("notebook:password").setText("SYNTHETIC_NOT_A_CREDENTIAL")
                confirmation.getButton(AlertDialog.BUTTON_POSITIVE).performClick()
                val saving = noteRequests.last()
                requireCheck(saving.operation == "save", "notebook_ui_save_admitted_to_fake_transport")
                note.setReadBlocked(true)
                val accepted = notebook("SYNTHETIC_ACCEPTED_DRAFT", 2).put("applied", true)
                    .put("row", JSONObject().put("field_key", keys.first()))
                saving.reply(JSONObject().put("result", accepted).put("candidate_sha256", "a".repeat(64))
                    .put("reauth_receipt_id", "SYNTHETIC_RECEIPT"), null)
                requireCheck(!note.hasUnsavedChanges() && noteRequests.size == 3, "notebook_locked_receipt_settles_without_replay")
                requireCheck(note.findViewWithTag<View>("notebook:detail").visibility == View.GONE && !editor.isEnabled,
                    "notebook_locked_projection_hidden")
                note.setReadBlocked(false); noteRequests.last().reply(notebook("SYNTHETIC_ACCEPTED_DRAFT", 2), null)
                if (note.findViewWithTag<View>("notebook:draft-body").visibility != View.VISIBLE)
                    note.findViewWithTag<View>("notebook:edit-toggle").performClick()
                editor.setText("SYNTHETIC_RETAINED_DRAFT"); note.setReadBlocked(true)
                requireCheck(note.checkpoint()!!.toString().contains("SYNTHETIC_RETAINED_DRAFT"), "notebook_lock_retains_checkpoint")
                note.release(); content.removeView(note)

                val socialRequests = mutableListOf<Request>()
                val groups = SocialGovernancePage(activity, profile, { operation, payload, reply ->
                    socialRequests.add(Request(operation, JSONObject(payload.toString()), reply))
                }, { scope })
                content.addView(groups)
                groups.setReadBlocked(true); groups.project(scope)
                requireCheck(socialRequests.isEmpty(), "social_initial_lock_no_read")
                groups.setReadBlocked(false)
                val oldSnapshot = socialRequests.single()
                groups.setReadBlocked(true); oldSnapshot.reply(social(), null)
                requireCheck(socialRequests.size == 1, "social_late_snapshot_does_not_page")
                groups.setReadBlocked(false); socialRequests.last().reply(social(), null)
                socialRequests.last().reply(JSONObject().put("records", JSONArray()).put("total", 0), null)
                groups.findViewWithTag<View>("social:create").performClick()
                val candidate = dialog(groups)
                val fields = descendants(candidate.window!!.decorView).filterIsInstance<EditText>()
                fields[0].setText("SYNTHETIC_GROUP_DRAFT"); fields[1].setText("SYNTHETIC_GROUP_PROMPT")
                groups.setReadBlocked(true)
                groups.project(scope)
                candidate.getButton(AlertDialog.BUTTON_POSITIVE).performClick()
                requireCheck(fields[0].text.toString() == "SYNTHETIC_GROUP_DRAFT" && !fields[0].isEnabled && socialRequests.size == 3,
                    "social_lock_keeps_candidate_and_blocks_submit")
                groups.setReadBlocked(false)
                groups.project(scope)
                requireCheck(fields[0].isEnabled && socialRequests.size == 3, "social_unlock_keeps_dialog_without_reloading_draft")
                candidate.getButton(AlertDialog.BUTTON_POSITIVE).performClick()
                val password = dialog(groups)
                password.window!!.decorView.findViewWithTag<EditText>("social:password").setText("SYNTHETIC_NOT_A_CREDENTIAL")
                password.getButton(AlertDialog.BUTTON_POSITIVE).performClick()
                val socialSave = socialRequests.last()
                groups.setReadBlocked(true); socialSave.reply(JSONObject().put("applied", true), null)
                requireCheck(socialSave.operation == "save" && socialRequests.size == 4, "social_locked_receipt_does_not_replay_or_read")
                requireCheck(!(SocialGovernancePage::class.java.getDeclaredField("writeUnknown").apply { isAccessible = true }.get(groups) as Boolean),
                    "social_accepted_receipt_not_marked_unknown")
                groups.setReadBlocked(false)
                requireCheck(socialRequests.size == 5, "social_unlock_single_snapshot")
                scope = "SYNTHETIC_OTHER_SCOPE"; groups.project(scope)
                socialRequests[4].reply(social(), null)
                requireCheck(socialRequests.size == 6, "social_stale_scope_reply_does_not_page")
                groups.release(); content.removeView(groups)
            } catch (error: Throwable) { failure = error }
            finally { parent.removeView(overlay) }
        }
        failure?.let { throw it }
        checks += verifyDialogDismissRefresh(activity, instrumentation)
        checks += verifyGroupOwnedMenu(activity, instrumentation)
        return JSONObject().put("checks", checks).put("scripted_sdk_view_fixtures_only", true)
            .put("business_reads", 0).put("user_writes", 0).put("models", 0)
            .put("device_execution_claimed", false)
    }

    private fun verifyDialogDismissRefresh(activity: Activity, instrumentation: Instrumentation): Int {
        var checks = 0
        fun requireCheck(value: Boolean, name: String) { check(value) { "native_library_semantics.$name" }; checks++ }
        fun main(action: () -> Unit) {
            var failure: Throwable? = null
            instrumentation.runOnMainSync { try { action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
        }
        fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
            (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
        fun dialog(page: Any) = page.javaClass.getDeclaredField("dialog").apply { isAccessible = true }.get(page) as AlertDialog
        val operations = mutableListOf<String>()
        val scope = "SYNTHETIC_PROJECT_DIALOG_SCOPE"
        lateinit var page: SocialGovernancePage
        lateinit var overlay: ScrollView
        lateinit var parent: ViewGroup
        main {
            page = SocialGovernancePage(activity, UiDisplayProfile.resolve(100), { operation, _, reply ->
                operations.add(operation)
                when (operation) {
                    "snapshot" -> reply(JSONObject().put("governance_revision", 1).put("person_id", "SYNTHETIC_PERSON")
                        .put("groups", JSONObject().put("records", JSONArray())).put("assignable_permissions", JSONArray()), null)
                    "page" -> reply(JSONObject().put("records", JSONArray()).put("total", 0), null)
                    else -> error("fixture_must_not_write")
                }
            }, { scope })
            parent = activity.window.decorView as ViewGroup
            overlay = ScrollView(activity).apply { addView(page) }; parent.addView(overlay)
        }
        try {
            main {
                page.project(scope)
                requireCheck(operations == listOf("snapshot", "page"), "project_dialog_fixture_single_initial_read")
                page.findViewWithTag<View>("social:create").performClick()
                val editor = dialog(page)
                val fields = descendants(editor.window!!.decorView).filterIsInstance<EditText>()
                fields[0].setText("SYNTHETIC_PROJECT_EDITOR_DRAFT")
                page.setReadBlocked(true); page.project(scope)
                page.setReadBlocked(false); page.project(scope); page.project(scope)
                requireCheck(editor.isShowing && fields[0].isEnabled && fields[0].text.toString() == "SYNTHETIC_PROJECT_EDITOR_DRAFT"
                    && operations.size == 2, "project_after_unlock_preserves_editor_without_read")
                editor.getButton(AlertDialog.BUTTON_NEGATIVE).performClick()
            }
            instrumentation.waitForIdleSync()
            main {
                requireCheck(operations == listOf("snapshot", "page", "snapshot", "page"), "editor_dismiss_resumes_one_snapshot_and_page")
                page.project(scope); page.project(scope)
                requireCheck(operations.size == 4, "project_after_editor_resume_is_idempotent")
                page.findViewWithTag<View>("social:create").performClick()
                val editor = dialog(page)
                descendants(editor.window!!.decorView).filterIsInstance<EditText>()[0].setText("SYNTHETIC_PROJECT_PASSWORD_CANDIDATE")
                editor.getButton(AlertDialog.BUTTON_POSITIVE).performClick()
                val password = dialog(page)
                val secret = password.window!!.decorView.findViewWithTag<EditText>("social:password")
                secret.setText("SYNTHETIC_NOT_A_CREDENTIAL")
                page.setReadBlocked(true); page.project(scope)
                page.setReadBlocked(false); page.project(scope); page.project(scope)
                requireCheck(password.isShowing && secret.isEnabled && secret.text.isEmpty() && operations.size == 4,
                    "project_after_unlock_preserves_password_and_clears_only_secret")
                password.getButton(AlertDialog.BUTTON_NEGATIVE).performClick()
            }
            instrumentation.waitForIdleSync()
            main {
                requireCheck(operations == listOf("snapshot", "page", "snapshot", "page", "snapshot", "page"),
                    "password_dismiss_resumes_one_snapshot_and_page")
                page.project(scope); page.project(scope)
                requireCheck(operations.size == 6 && page.findViewWithTag<View>("social:resume-candidate").isEnabled,
                    "password_candidate_survives_single_read_without_write_replay")
            }
        } finally { main { page.release(); parent.removeView(overlay) } }
        return checks
    }

    private fun verifyGroupOwnedMenu(activity: Activity, instrumentation: Instrumentation): Int {
        var checks = 0
        fun requireCheck(value: Boolean, name: String) { check(value) { "native_library_semantics.$name" }; checks++ }
        var failure: Throwable? = null
        instrumentation.runOnMainSync {
            val operations = mutableListOf<String>()
            val record = JSONObject().put("group_id", "SYNTHETIC_OWNED_MENU_GROUP")
                .put("display_name", "合成长中文权限组与协作安排").put("soft_prompt_description", "合成说明：工具只属于本条权限组。")
                .put("hard_permissions", JSONArray(listOf("workspace.write"))).put("group_revision", 7)
            val page = SocialGovernancePage(activity, UiDisplayProfile.resolve(100), { operation, _, reply ->
                operations.add(operation)
                when (operation) {
                    "snapshot" -> reply(JSONObject().put("governance_revision", 11).put("person_id", "SYNTHETIC_PERSON")
                        .put("groups", JSONObject().put("records", JSONArray(listOf(record))))
                        .put("assignable_permissions", JSONArray(listOf("workspace.write", "system.settings"))), null)
                    "page" -> reply(JSONObject().put("records", JSONArray(listOf(record))).put("total", 1), null)
                    else -> error("fixture_must_not_write")
                }
            }, { "SYNTHETIC_OWNED_MENU_SCOPE" })
            val parent = activity.window.decorView as ViewGroup
            val overlay = ScrollView(activity).apply { addView(page) }; parent.addView(overlay)
            try {
                page.project("SYNTHETIC_OWNED_MENU_SCOPE")
                val subject = page.findViewWithTag<View>("social:row-open:SYNTHETIC_OWNED_MENU_GROUP")
                val menuButton = page.findViewWithTag<View>("social:group-menu:SYNTHETIC_OWNED_MENU_GROUP")
                requireCheck(subject.parent === menuButton.parent, "group_tools_belong_to_subject_header")
                subject.performClick()
                requireCheck(page.findViewWithTag<View>("social:row-detail:SYNTHETIC_OWNED_MENU_GROUP").visibility == View.VISIBLE
                    && operations == listOf("snapshot", "page"), "group_disclosure_is_local_and_not_a_business_read")
                menuButton.performClick()
                val menu = SocialGovernancePage::class.java.getDeclaredField("actionMenu").apply { isAccessible = true }.get(page) as android.widget.PopupMenu
                requireCheck(menu.menu.performIdentifierAction(1, 0), "group_overflow_dispatches_real_edit_menu_item")
                val editor = SocialGovernancePage::class.java.getDeclaredField("dialog").apply { isAccessible = true }.get(page) as AlertDialog
                requireCheck(editor.isShowing, "group_menu_opens_original_editor")
                editor.window!!.decorView.findViewWithTag<View>("social:permissions-toggle").performClick()
                val permission = editor.window!!.decorView.findViewWithTag<android.widget.CheckBox>("social:permission:system.settings")
                requireCheck(permission.isShown && !permission.isChecked, "group_permissions_are_a_progressive_original_choice_set")
                permission.performClick()
                editor.getButton(AlertDialog.BUTTON_POSITIVE).performClick()
                val candidate = SocialGovernancePage::class.java.getDeclaredField("candidateMutation").apply { isAccessible = true }.get(page) as JSONObject
                requireCheck(candidate.getLong("expected_group_revision") == 7L && candidate.getString("group_id") == record.getString("group_id")
                    && (0 until candidate.getJSONArray("hard_permissions").length()).map { candidate.getJSONArray("hard_permissions").getString(it) }
                        .toSet() == setOf("workspace.write", "system.settings"), "group_menu_editor_preserves_cas_and_exact_selected_permissions")
                page.setReadBlocked(true); page.project("SYNTHETIC_OWNED_MENU_SCOPE")
                val password = SocialGovernancePage::class.java.getDeclaredField("dialog").apply { isAccessible = true }.get(page) as AlertDialog
                password.getButton(AlertDialog.BUTTON_POSITIVE).performClick()
                requireCheck(operations == listOf("snapshot", "page") && password.isShowing,
                    "group_candidate_lock_cannot_admit_or_replay_write")
            } catch (error: Throwable) { failure = error }
            finally { page.release(); parent.removeView(overlay) }
        }
        failure?.let { throw it }
        return checks
    }
}
