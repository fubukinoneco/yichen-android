package com.yichen.android

import org.json.JSONObject

internal const val VOICE_INPUT_MODALITY = "voice"

internal data class MicrophoneInputTarget(
    val sessionId: String,
    val authSessionId: String,
    val runId: String?,
    val interactionId: String?,
) {
    init {
        require(sessionId.isNotBlank() && authSessionId.isNotBlank())
        require((runId == null) == (interactionId == null))
    }

    fun matches(session: String, authentication: String, run: String?, interaction: String?): Boolean =
        sessionId == session && authSessionId == authentication && runId == run && interactionId == interaction
}

internal fun manualConversationInputAllowed(runId: String?, runSessionId: String?,
    sessionId: String, interactionKind: String?): Boolean =
    if (runId == null) interactionKind == null
    else runSessionId == sessionId && (interactionKind == null || interactionKind == "input")

// Manual capture may outlive its original running turn, but never follows a new turn.
internal class ManualMicrophoneInputTarget(
    val sessionId: String,
    val authSessionId: String,
    val runId: String?,
    val interactionId: String?,
) {
    private var current = true
    private var runFinished = false

    init {
        require(sessionId.isNotBlank() && authSessionId.isNotBlank())
        require(runId != null || interactionId == null)
    }

    @Synchronized
    fun invalidate() { current = false }

    @Synchronized
    fun onRunTerminal(run: String, status: String) {
        if (run == runId && status != "completed") current = false
    }

    @Synchronized
    fun matches(session: String, authentication: String, run: String?, runSession: String?,
        interaction: String?, interactionKind: String?): Boolean {
        if (!current) return false
        val sameTurn = when {
            interactionId != null -> run == runId && interaction == interactionId && interactionKind == "input"
            runId == null -> run == null && interaction == null && interactionKind == null
            else -> interaction == null && interactionKind == null &&
                (run == null || (run == runId && !runFinished))
        }
        if (session != sessionId || authentication != authSessionId ||
            (run != null && runSession != sessionId) || !sameTurn) {
            current = false
            return false
        }
        if (runId != null && interactionId == null && run == null) runFinished = true
        return true
    }
}

internal fun microphoneTranscript(result: JSONObject, captureTicket: String): String {
    require(captureTicket.matches(Regex("[0-9a-f]{32}")) && !result.has("_host_error") &&
        result.opt("input_kind") == "microphone" && result.opt("capture_ticket") == captureTicket &&
        result.opt("submitted") == false) { "mobile.speech.capture_result_invalid" }
    val text = result.opt("text") as? String ?: error("mobile.speech.transcription_invalid")
    require(text.length <= 32_768 && text.isNotBlank()) { "mobile.speech.transcription_invalid" }
    return text.trim()
}
