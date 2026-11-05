package com.yichen.android

import android.content.Context
import android.os.Looper
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Test APK only: DTO/disabled-path checks, without FGS, microphone or model use. */
internal object MobileVoiceWakeControllerProbe {
    fun run(context: Context): JSONObject {
        check(Looper.myLooper() == Looper.getMainLooper())
        val target = MicrophoneInputTarget("session", "authentication", null, null)
        val idle = MobileVoiceWakeController.Snapshot("session", "authentication", 7,
            false, false, target, true, false)
        val busy = idle.copy(captureTarget = null, mayListen = false)
        check(busy.sessionId == idle.sessionId && busy.authSessionId == idle.authSessionId &&
            busy.generation == idle.generation)
        val pending = idle.copy(captureTarget = MicrophoneInputTarget("session", "authentication", "run", "input"))
        check(pending.captureTarget?.runId == "run")
        val invalid = listOf<() -> Unit>(
            { idle.copy(sessionId = "") },
            { idle.copy(authSessionId = "") },
            { idle.copy(generation = -1) },
            { idle.copy(captureTarget = MicrophoneInputTarget("other", "authentication", null, null)) },
            { idle.copy(captureTarget = MicrophoneInputTarget("session", "other", null, null)) },
            { idle.copy(captureTarget = null) },
        )
        invalid.forEach { check(runCatching { it.invoke() }.isFailure) }
        val projection = AtomicReference(idle)
        var foregroundContinuations = 0
        val port = MobileSpeechPort(context, { false }, { "" }, { projection.get().foreground })
        val controller = MobileVoiceWakeController(port, object : MobileVoiceWakeController.Callbacks {
            override fun snapshot() = projection.get()
            override fun transcribe(target: MicrophoneInputTarget, captureTicket: String,
                stillCurrent: () -> Boolean, completion: (JSONObject) -> Unit) = error("unexpected STT")
            override fun submitVoice(target: MicrophoneInputTarget, text: String,
                stillCurrent: () -> Boolean, completion: (MobileVoiceWakeController.Submission) -> Unit) = error("unexpected submit")
            override fun onState(state: String) { }
        })
        try {
            check(!controller.isResident() && !controller.hasPendingResponse())
            check(!controller.pauseForForegroundMicrophone { foregroundContinuations++ })
            check(!controller.onDelivery("other-run", "session", "response", null, true) { true })
            controller.onRunTerminal("other-run")
            controller.onAnswerClosed("other-run", "session")
            projection.set(idle.copy(foreground = true))
            // Wake disabled does not disable ordinary PTT's separate foreground gate.
            check(controller.pauseForForegroundMicrophone { foregroundContinuations++ })
            check(foregroundContinuations == 1)
            controller.resumeAfterForegroundMicrophone()
            check(!controller.hasPendingResponse() && !controller.isResident())
        } finally { controller.stop(); port.close() }
        return JSONObject().put("passed", true).put("scope", "native_wake_dto_and_disabled_path")
            .put("dto_rejections", invalid.size).put("foreground_continuations", foregroundContinuations)
            .put("physical_microphone_tested", false).put("fgs_tested", false)
            .put("native_model_tested", false).put("power_tested", false)
            .put("paid_calls", 0).put("user_data_mutated", false)
    }
}
