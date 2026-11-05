package com.yichen.android

import android.app.Instrumentation
import android.content.ContextWrapper
import org.json.JSONObject
import java.io.File

/** Actual Android SQLite presentation acceptance, not backend/model admission. */
internal object SubmissionPreviewDeviceProbe {
    fun verify(test: Instrumentation, report: JSONObject, evidence: File) {
        val root = File(evidence, "submission-ui-store").apply { check(!exists() && mkdir()) }
        val context = object : ContextWrapper(test.targetContext) {
            override fun getFilesDir(): File = root
        }
        val store = ConversationStore(context)
        try {
            val session = store.selected().sessionId
            val text = "TEST_ONLY_SEND_BEFORE_INITIALIZATION"
            store.saveViewport(session, "  $text  ", 12, true)
            store.acceptSubmissionPreview(session, text, listOf(ChatMessage(MessageRole.USER, text)))
            var view = store.projection(session)
            check(view.messages.single().text == text && view.draft.isEmpty())
            check(view.scrollY == 12 && view.followBottom)
            store.restoreEmptySubmissionDraft(session, text)
            view = store.projection(session)
            check(view.draft == text && view.messages.size == 1)
            store.saveViewport(session, "USER_NEW_DRAFT_MUST_REMAIN", 24, false)
            store.restoreEmptySubmissionDraft(session, text)
            check(store.projection(session).draft == "USER_NEW_DRAFT_MUST_REMAIN")
            val other = store.create("TEST_ONLY_OTHER_CONVERSATION").sessionId
            store.restoreEmptySubmissionDraft(session, text)
            check(store.projection(other).messages.isEmpty() && store.projection(other).draft.isEmpty())
            store.close()
            val reopened = ConversationStore(context)
            try { check(reopened.projection(session).messages.single().text == text)
                check(reopened.projection(session).draft == "USER_NEW_DRAFT_MUST_REMAIN") }
            finally { reopened.close() }
            report.put("submission_preview_sqlite", JSONObject().put("passed", true).put("paid_calls", 0)
                .put("user_data_modified", false).put("immediate_local_acceptance", true)
                .put("matching_draft_cleared", true).put("failure_draft_restored", true)
                .put("new_draft_and_other_conversation_preserved", true).put("reopen_persisted", true)
                .put("coverage", "actual_android_sqlite_not_real_model_admission_or_initialization_timing"))
        } finally { store.close() }
    }
}
