package com.yichen.android

import android.app.Activity
import android.os.Handler
import android.os.Looper
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicBoolean

/** Native orchestration only: the owner's original microphone STT and input path. */
internal class MobileVoiceWakeController(
    private val speechPort: MobileSpeechPort,
    private val callbacks: Callbacks,
) {
    internal data class Snapshot(
        val sessionId: String,
        val authSessionId: String,
        val generation: Long,
        val foreground: Boolean,
        val enabled: Boolean,
        val captureTarget: MicrophoneInputTarget?,
        val mayListen: Boolean,
        val autoPlay: Boolean,
    ) {
        init {
            require(sessionId.isNotBlank() && authSessionId.isNotBlank() && generation >= 0)
            require(captureTarget == null || (captureTarget.sessionId == sessionId &&
                captureTarget.authSessionId == authSessionId))
            require(!mayListen || captureTarget != null)
        }
    }

    internal sealed class Submission {
        internal data class Accepted(val runId: String, val responseCurrent: () -> Boolean) : Submission()
        internal data class Rejected(val errorCode: String) : Submission()
    }

    internal interface Callbacks {
        fun interactiveMicrophoneVisible(): Boolean = false
        // A coherent native cache, safe on the KWS/owner worker threads. No RPC.
        fun snapshot(): Snapshot?
        fun transcribe(target: MicrophoneInputTarget, captureTicket: String,
            stillCurrent: () -> Boolean, completion: (JSONObject) -> Unit)
        fun submitVoice(target: MicrophoneInputTarget, text: String,
            stillCurrent: () -> Boolean, completion: (Submission) -> Unit)
        fun onState(state: String)
    }

    private data class Identity(val sessionId: String, val authSessionId: String, val generation: Long)
    private class Capture(val scope: MobileVoiceWakeService.Scope,
        val permit: MobileVoiceWakeService.CapturePermit, val complete: () -> Unit) {
        val transcribed = AtomicBoolean()
        val submitted = AtomicBoolean()
    }
    private class Response(val scope: MobileVoiceWakeService.Scope, val runId: String,
        val permit: MobileVoiceWakeService.ResponsePermit) {
        val seenResponses = mutableSetOf<String>()
        var answerClosed = false
        var terminalObserved = false
        var playing = false
        var playbackGeneration = 0L
        var deliveryCurrent: (() -> Boolean)? = null
    }

    private val main = Handler(Looper.getMainLooper())
    @Volatile private var identity: Identity? = null
    @Volatile private var capture: Capture? = null
    @Volatile private var response: Response? = null
    @Volatile private var foregroundPause = false
    @Volatile private var kwsMicrophoneHeld = false
    private var foregroundContinuation: Pair<Identity, () -> Unit>? = null
    private var phase = "stopped"
    private var starting = false
    private var resident = false

    private val host = object : MobileVoiceWakeService.Host {
        override val speechPort: MobileSpeechPort get() = this@MobileVoiceWakeController.speechPort
        override fun foreground() = snapshot()?.foreground == true
        override fun enabled() = snapshot()?.enabled == true
        override fun currentScope(): MobileVoiceWakeService.Scope? {
            val value = snapshot() ?: return null
            if (identity != value.identity()) return null
            val target = value.captureTarget ?: MicrophoneInputTarget(
                value.sessionId, value.authSessionId, null, null)
            return MobileVoiceWakeService.Scope(target, value.generation)
        }
        override fun mayListen(): Boolean {
            val value = snapshot() ?: return false
            return value.enabled && identity == value.identity() && value.mayListen &&
                value.captureTarget != null && !foregroundPause && capture == null && response == null
        }
        override fun onState(state: String) {
            checkMain()
            phase = state
            if (state == "listening") kwsMicrophoneHeld = true
            if (state in setOf("listening", "paused", "acknowledging", "arming_capture", "capturing", "transcribing", "awaiting_response")) {
                starting = false
                resident = true
            }
            if (state == "stopped") {
                starting = false
                resident = false
                identity = null
                foregroundContinuation = null
                foregroundPause = false
                clearTransactions()
            }
            report(state)
        }
        override fun onStartRejected(scope: MobileVoiceWakeService.Scope, code: String) {
            checkMain()
            if (!starting || identity != scope.identity()) return
            onState(code)
            onState("stopped")
        }
        override fun onMicrophoneReleased() {
            checkMain()
            kwsMicrophoneHeld = false
            continueForegroundCapture()
        }
        override fun onCapture(scope: MobileVoiceWakeService.Scope,
            permit: MobileVoiceWakeService.CapturePermit, captureJson: String, complete: () -> Unit) {
            checkMain()
            captureReady(scope, permit, captureJson, complete)
        }
    }

    fun startFromVisibleActivity(activity: Activity, configuration: MobileVoiceWakePort.Configuration): String {
        checkMain()
        if (starting || resident) return "mobile.wake.already_running"
        if (kwsMicrophoneHeld) return "mobile.wake.microphone_release_pending"
        val value = snapshot() ?: return "mobile.wake.identity_unavailable"
        identity = value.identity()
        val result = MobileVoiceWakeService.startFromVisibleActivity(activity, host, configuration)
        starting = result == "starting"
        if (!starting) identity = null
        report(result)
        return result
    }

    fun isResident(): Boolean { checkMain(); return starting || resident }
    fun hasPendingResponse(): Boolean { checkMain(); return capture != null || response != null }

    fun refresh() {
        checkMain()
        val bound = identity ?: return
        if (!identityCurrent(bound)) { stop(); return }
        response?.takeIf { it.playing }?.let {
            if (snapshot()?.autoPlay != true || !it.permit.current(speechPort) ||
                !allowed(it.deliveryCurrent)) speechPort.revokeWakeResponse(it.permit)
        }
        MobileVoiceWakeService.refreshCurrent()
        MobileVoiceWakeService.resumeCurrentWhenIdle()
    }

    fun resumeWhenIdle() { refresh() }

    fun stop() {
        checkMain()
        identity = null
        starting = false
        resident = false
        foregroundContinuation = null
        foregroundPause = false
        clearTransactions()
        MobileVoiceWakeService.stopForHost(host)
    }

    /** PTT is still foreground-only; its owner rechecks the real pressed/target state. */
    fun pauseForForegroundMicrophone(whenReleased: () -> Unit): Boolean {
        checkMain()
        val value = snapshot() ?: return false
        if ((!value.foreground && !callbacks.interactiveMicrophoneVisible()) || capture != null || response != null ||
            phase in setOf("acknowledging", "arming_capture", "capturing", "transcribing", "awaiting_response")) return false
        foregroundPause = true
        foregroundContinuation = value.identity() to whenReleased
        if (resident) MobileVoiceWakeService.refreshCurrent()
        continueForegroundCapture()
        return true
    }

    fun resumeAfterForegroundMicrophone() {
        checkMain()
        foregroundContinuation = null
        foregroundPause = false
        refresh()
    }

    private fun continueForegroundCapture() {
        if (kwsMicrophoneHeld) return
        val pending = foregroundContinuation ?: return
        foregroundContinuation = null
        val value = snapshot()
        if (foregroundPause && value != null &&
            (value.foreground || callbacks.interactiveMicrophoneVisible()) && value.identity() == pending.first)
            pending.second.invoke()
    }

    private fun captureReady(scope: MobileVoiceWakeService.Scope,
        permit: MobileVoiceWakeService.CapturePermit, captureJson: String, complete: () -> Unit) {
        if (capture != null || response != null || !captureScopeCurrent(scope) || !permit.current(speechPort)) {
            complete(); return
        }
        val ticket = try {
            val result = JSONObject(captureJson)
            check(result.optBoolean("ok"))
            val data = result.getJSONObject("data")
            check(data.optString("input_kind") == "microphone")
            data.getString("capture_ticket").also { check(it.matches(Regex("[0-9a-f]{32}"))) }
        } catch (_: Exception) {
            report("mobile.wake.capture_result_invalid"); complete(); return
        }
        val next = Capture(scope, permit, complete)
        capture = next
        try {
            callbacks.transcribe(scope.target, ticket, { captureCurrent(next) }) { result ->
                if (next.transcribed.compareAndSet(false, true)) onMain { transcribed(next, ticket, result) }
            }
        } catch (_: Exception) {
            if (next.transcribed.compareAndSet(false, true)) failCapture(next, "mobile.wake.transcription_failed")
        }
    }

    private fun transcribed(value: Capture, ticket: String, result: JSONObject) {
        if (!captureCurrent(value)) { failCapture(value, "mobile.wake.capture_scope_changed"); return }
        val text = try { microphoneTranscript(result, ticket) }
        catch (_: Exception) {
            failCapture(value, result.optJSONObject("_host_error")?.optString("code")
                ?.takeIf { it.isNotBlank() } ?: "mobile.wake.transcription_failed")
            return
        }
        try {
            callbacks.submitVoice(value.scope.target, text, { captureCurrent(value) }) { submission ->
                if (value.submitted.compareAndSet(false, true)) onMain { submitted(value, submission) }
            }
        } catch (_: Exception) {
            if (value.submitted.compareAndSet(false, true)) failCapture(value, "mobile.wake.submission_failed")
        }
    }

    private fun submitted(value: Capture, submission: Submission) {
        if (capture !== value) return
        if (submission is Submission.Rejected) { failCapture(value, submission.errorCode); return }
        val accepted = submission as Submission.Accepted
        val scope = value.scope
        if (accepted.runId.isBlank() || (scope.target.runId != null && scope.target.runId != accepted.runId) ||
            !identityCurrent(scope.identity())) {
            failCapture(value, "mobile.wake.accepted_scope_changed"); return
        }
        // Real acceptance changes activeRun. Do not demand the old input target now.
        val next = value.permit.holdForResponse {
            identityCurrent(scope.identity()) && allowed(accepted.responseCurrent)
        }
        capture = null
        if (next == null) {
            value.complete()
            report("mobile.wake.response_lease_unavailable")
            return
        }
        response = Response(scope, accepted.runId, next)
    }

    /** Called only after the original first-party delivery is durably saved. */
    fun onDelivery(runId: String, sessionId: String, responseId: String,
        audioPath: String?, finalAnswer: Boolean, deliveryCurrent: () -> Boolean): Boolean {
        checkMain()
        val value = response ?: return false
        if (value.runId != runId || value.scope.target.sessionId != sessionId) return false
        if (!value.permit.current(speechPort)) { retireResponse(value); return true }
        if (responseId.isBlank() || !allowed(deliveryCurrent)) return true
        if (!value.seenResponses.add(responseId)) return true
        if (finalAnswer) value.answerClosed = true
        if (!audioPath.isNullOrBlank() && snapshot()?.autoPlay == true) {
            val generation = ++value.playbackGeneration
            value.playing = true
            value.deliveryCurrent = deliveryCurrent
            speechPort.playWakeAudio(audioPath, value.permit,
                autoPlayEnabled = { identityCurrent(value.scope.identity()) && snapshot()?.autoPlay == true },
                deliveryCurrent = { response === value && generation == value.playbackGeneration &&
                    responseId in value.seenResponses && allowed(deliveryCurrent) },
                onDone = { playbackDone(value, generation) },
                onError = { error ->
                    if (response === value && generation == value.playbackGeneration) {
                        report(error); retireResponse(value)
                    }
                },
                onStopped = {
                    if (response === value && generation == value.playbackGeneration) retireResponse(value)
                })
        } else finishIfClosed(value)
        return true
    }

    /** Closing answer presentation is not a synthetic task-completion/ACK fact. */
    fun onAnswerClosed(runId: String, sessionId: String) {
        checkMain()
        val value = response ?: return
        if (value.runId != runId || value.scope.target.sessionId != sessionId) return
        value.answerClosed = true
        finishIfClosed(value)
    }

    fun onRunTerminal(runId: String) {
        checkMain()
        val value = response ?: return
        if (value.runId != runId) return
        value.terminalObserved = true
        // Original speech preparation/delivery can follow terminal persistence.
        finishIfClosed(value)
    }

    private fun playbackDone(value: Response, generation: Long) {
        if (response !== value || generation != value.playbackGeneration) return
        value.playing = false
        value.deliveryCurrent = null
        finishIfClosed(value)
    }

    private fun finishIfClosed(value: Response) {
        if (value.answerClosed && !value.playing) retireResponse(value)
    }

    private fun retireResponse(value: Response) {
        if (response !== value) return
        response = null
        speechPort.revokeWakeResponse(value.permit)
        value.permit.complete()
    }

    private fun failCapture(value: Capture, errorCode: String) {
        if (capture !== value) return
        report(errorCode)
        completeCapture(value)
    }

    private fun completeCapture(value: Capture) {
        if (capture !== value) return
        capture = null
        value.complete()
    }

    private fun clearTransactions() {
        capture?.let { capture = null; it.complete() }
        response?.let { retireResponse(it) }
    }

    private fun captureCurrent(value: Capture): Boolean =
        capture === value && captureScopeCurrent(value.scope) && value.permit.current(speechPort)

    private fun captureScopeCurrent(scope: MobileVoiceWakeService.Scope): Boolean {
        val value = snapshot() ?: return false
        return identityCurrent(scope.identity()) && value.captureTarget == scope.target && !foregroundPause
    }

    private fun identityCurrent(bound: Identity): Boolean {
        val value = snapshot() ?: return false
        return identity == bound && value.enabled && value.identity() == bound
    }

    private fun snapshot(): Snapshot? = try { callbacks.snapshot() } catch (_: Exception) { null }
    private fun Snapshot.identity() = Identity(sessionId, authSessionId, generation)
    private fun MobileVoiceWakeService.Scope.identity() = Identity(target.sessionId, target.authSessionId, generation)
    private fun allowed(check: (() -> Boolean)?): Boolean = try { check?.invoke() == true } catch (_: Exception) { false }
    private fun report(state: String) { callbacks.onState(state) }
    private fun onMain(operation: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) operation() else main.post { operation() }
    }
    private fun checkMain() = check(Looper.myLooper() == Looper.getMainLooper())
}
