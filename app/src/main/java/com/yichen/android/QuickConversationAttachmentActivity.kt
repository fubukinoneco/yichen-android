package com.yichen.android

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.Toast

/** An isolated system-document handoff; the conversation stays in its original overlay. */
class QuickConversationAttachmentActivity : Activity() {
    private lateinit var host: QuickConversationHost
    private var requestKey = ""
    private var launchDismissalGeneration = -1L
    private var pickerStarted = false
    private var waitingForPicker = false
    private var recreated = false
    private var handoffFinished = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        host = quickConversationHost(applicationContext)
        recreated = savedInstanceState != null
        requestKey = savedInstanceState?.getString(STATE_KEY) ?: intent.getStringExtra(EXTRA_KEY).orEmpty()
        launchDismissalGeneration = savedInstanceState?.getLong(STATE_GENERATION) ?:
            intent.getLongExtra(QuickConversationService.EXTRA_GENERATION, -1L)
        pickerStarted = savedInstanceState?.getBoolean(STATE_STARTED) ?: false
        waitingForPicker = savedInstanceState?.getBoolean(STATE_WAITING) ?: false
    }

    override fun onResume() {
        super.onResume()
        if (handoffFinished) return
        // A restored Activity is not the Activity bound to the original single-use picker.
        if (recreated || pickerStarted || !current()) { finishHandoff(); return }
        pickerStarted = true
        waitingForPicker = true
        if (!host.beginAttachments(this, requestKey)) {
            waitingForPicker = false
            Toast.makeText(this, R.string.ui_attachment_unavailable, Toast.LENGTH_SHORT).show()
            finishHandoff()
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != MobileUserAttachmentPort.REQUEST_CODE || !waitingForPicker || handoffFinished) return
        waitingForPicker = false
        if (!recreated && current()) host.finishAttachments(this, requestKey, requestCode, resultCode, data)
        finishHandoff()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString(STATE_KEY, requestKey)
        outState.putLong(STATE_GENERATION, launchDismissalGeneration)
        outState.putBoolean(STATE_STARTED, pickerStarted)
        outState.putBoolean(STATE_WAITING, waitingForPicker)
        super.onSaveInstanceState(outState)
    }

    override fun onDestroy() {
        if (::host.isInitialized) host.detachAttachments(this)
        if (!isChangingConfigurations) restoreOverlay()
        super.onDestroy()
    }

    private fun current() = requestKey.isNotBlank() &&
        launchDismissalGeneration == QuickConversationService.dismissalGeneration() && host.state().key == requestKey

    private fun restoreOverlay() = QuickConversationService.restoreAfterAttachmentPicker(requestKey, launchDismissalGeneration)

    private fun finishHandoff() {
        if (handoffFinished) return
        handoffFinished = true
        waitingForPicker = false
        host.detachAttachments(this)
        restoreOverlay()
        if (isTaskRoot) finishAndRemoveTask() else finish()
        overridePendingTransition(0, 0)
    }

    companion object {
        internal const val EXTRA_KEY = "quick_key"
        private const val STATE_KEY = "attachment_quick_key"
        private const val STATE_GENERATION = "attachment_window_generation"
        private const val STATE_STARTED = "attachment_picker_started"
        private const val STATE_WAITING = "attachment_picker_waiting"
    }
}
