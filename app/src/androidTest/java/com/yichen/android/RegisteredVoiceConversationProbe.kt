package com.yichen.android

import android.Manifest
import android.app.Instrumentation
import android.app.NotificationManager
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioRecord
import android.media.MediaPlayer
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.CompoundButton
import android.widget.EditText
import com.k2fsa.sherpa.onnx.WaveReader
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Test APK only: original UI input/settings; passive physical resource observations. */
internal class RegisteredVoiceConversationProbe(
    private val instrumentation: Instrumentation,
    private val current: () -> MainActivity,
    private val onMain: (() -> Unit) -> Unit,
    private val phase: (String) -> Unit,
    private val testRoot: File,
    private val newSession: (String) -> String,
    private val native: (String, String, String) -> JSONObject,
    private val allowMicrophoneSystemGrant: Boolean,
    private val mode: String = "ptt"
) {
    private class Failure(val code: String, val controlTag: String? = null) : RuntimeException()
    private data class Capture(val value: Any, val worker: Thread, val recorder: AudioRecord)
    private val captures = mutableListOf<Capture>()
    private class WakeWorker(val listener: MobileVoiceWakePort, val worker: Thread) {
        var recorder: AudioRecord? = null
        var recordingObserved = false
    }
    private val wakeWorkers = mutableListOf<WakeWorker>()
    private var wakeService: MobileVoiceWakeService? = null
    private var originalWake: JSONObject? = null
    private var wakeSettingChanged = false
    private var pressedView: View? = null
    private var original: JSONObject? = null
    private var observerBound = false
    private var hostArmed = false
    private var hostArmAttempted = false
    private var hostRestored = false
    private var settingsRestored = false
    private var permissionRequested = false
    private var currentPhase = "voice_preflight"
    private val evidence = JSONObject().put("verified", false).put("environment_audio_exported", false)

    init { require(mode in setOf("ptt", "wake")) }

    private fun check(value: Boolean, code: String, controlTag: String? = null) { if (!value) throw Failure(code, controlTag) }
    private fun setPhase(value: String) { currentPhase = value; phase(value) }
    private fun call(operation: String, first: String = "", second: String = "") = native(operation, first, second)
    private fun <T> main(action: () -> T): T {
        val result = AtomicReference<T>()
        val error = AtomicReference<Throwable?>()
        onMain { try { result.set(action()) } catch (failure: Throwable) { error.set(failure) } }
        error.get()?.let { throw it }
        return result.get()
    }
    private fun property(target: Any, name: String): Any? {
        var type: Class<*>? = target.javaClass
        while (type != null) {
            val field = type.declaredFields.firstOrNull { it.name == name }
            if (field != null) return field.apply { isAccessible = true }.get(target)
            type = type.superclass
        }
        throw Failure("voice_original_observation_field_missing")
    }
    private fun owner(): Any = property(current(), "owner")!!
    private fun state(): Any = owner().let { it.javaClass.getMethod("snapshot").invoke(it) }
    private fun port(): MobileSpeechPort = property(owner(), "speechPort") as MobileSpeechPort
    private fun view(tag: String): View {
        fun find(value: View): View? {
            if (value.isShown && value.tag == tag) return value
            if (value is ViewGroup) for (index in 0 until value.childCount) find(value.getChildAt(index))?.let { return it }
            return null
        }
        return find(current().window.decorView) ?: throw Failure("voice_original_ui_control_missing")
    }
    private fun click(tag: String) {
        val value = view(tag)
        check(value.isShown && value.isEnabled, "voice_original_ui_control_disabled", tag)
        if (value is CompoundButton) {
            val before = value.isChecked
            // CompoundButton toggles even when no OnClickListener handles performClick.
            value.performClick()
            check(value.isChecked != before, "voice_original_ui_toggle_not_changed", tag)
        } else check(value.performClick(), "voice_original_ui_click_rejected", tag)
    }
    private fun await(milliseconds: Long, code: String, predicate: () -> Boolean) {
        val end = SystemClock.elapsedRealtime() + milliseconds
        while (!predicate()) {
            check(SystemClock.elapsedRealtime() < end, code)
            SystemClock.sleep(40)
        }
    }
    private fun modelPage() {
        backToChat()
        setPhase("voice_navigate_models_ui")
        main { listOf("nav:home", "nav:settings", "setting:framework", "setting:model").forEach(::click) }
    }
    private fun speechPage() {
        backToChat()
        setPhase("voice_navigate_preferences_ui")
        main { listOf("nav:home", "nav:settings", "setting:framework", "setting:voice").forEach(::click) }
    }
    private fun navigationState(): Pair<List<*>, Any?> {
        val route = (property(current(), "navigation") as List<*>).toList()
        val detail = if (route.last() == "model") property(current(), "sharedChannelsPage")?.let { property(it, "detail") } else null
        return route to detail
    }
    private fun backToChat() {
        setPhase("voice_navigate_to_chat")
        val size = main { navigationState().first.size }
        check(size in 1..12, "voice_original_navigation_bound_invalid")
        var remaining = size + 1
        while (remaining-- > 0) {
            val before = main {
                val route = navigationState()
                if (route.first.last() == "chat") { view("chat:microphone"); null }
                else { click("nav:back"); route }
            } ?: return
            await(20_000, "voice_original_back_navigation_not_completed") { main { navigationState() != before } }
        }
        throw Failure("voice_original_chat_route_not_restored")
    }
    private fun settings(): JSONObject = call("voice_settings")
    private fun awaitSetting(predicate: (JSONObject) -> Boolean) = await(20_000, "voice_original_setting_not_saved") { predicate(settings()) }
    private fun modelIdle() = await(20_000, "voice_original_model_page_busy") {
        main { val page = view("channels:page"); property(page, "snapshot") != null &&
            property(page, "requestPending") == false && property(page, "released") == false }
    }
    private fun modelCommand(tag: String, action: (View) -> Unit = { click(tag) }) =
        await(20_000, "voice_original_model_control_not_ready") {
            main {
                val page = view("channels:page")
                if (property(page, "snapshot") == null || property(page, "requestPending") != false ||
                    property(page, "released") != false) false
                else {
                    val control = view(tag)
                    if (!control.isEnabled) false else { action(control); true }
                }
            }
    }
    private fun chooseRole(role: String, binding: JSONObject?) {
        modelCommand("channels:role:beichen:$role")
        val label = binding?.let { it.getString("channel_id") + " / " + it.getString("model_id") } ?: "\u4e0d\u4f7f\u7528"
        val automation = instrumentation.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        await(10_000, "voice_original_role_choice_missing") {
            val window = automation.rootInActiveWindow ?: return@await false
            val nodes = window.findAccessibilityNodeInfosByText(label)
            try {
                val item = nodes.singleOrNull { it.text?.toString() == label && it.isEnabled }
                if (item == null) false else {
                    var target: AccessibilityNodeInfo = item
                    while (!target.isClickable) target = target.parent ?: break
                    check(target.performAction(AccessibilityNodeInfo.ACTION_CLICK), "voice_original_role_choice_rejected")
                    true
                }
            } finally { nodes.forEach { it.recycle() }; window.recycle() }
        }
        awaitSetting { state ->
            val actual = state.optJSONObject(role)
            if (binding == null) actual == null else actual?.optString("channel_id") == binding.getString("channel_id") &&
                actual?.optString("model_id") == binding.getString("model_id")
        }
        modelIdle()
    }
    private fun preferences(values: JSONObject, restore: Boolean = false) {
        speechPage()
        setPhase(if (restore) "voice_restore_preferences_ui" else "voice_configure_preferences_ui")
        await(20_000, "voice_original_preferences_ui_not_ready") {
            main { view("speech:tts_enabled").isEnabled }
        }
        for (key in listOf("tts_enabled", "auto_play_replies", "include_text_with_voice")) {
            main {
                val control = view("speech:$key") as CompoundButton
                if (control.isChecked != values.getBoolean(key)) click("speech:$key")
            }
            awaitSetting { it.getJSONObject("preferences").getBoolean(key) == values.getBoolean(key) }
            await(20_000, "voice_original_preferences_ui_busy") { main { view("speech:$key").isEnabled } }
        }
        backToChat()
    }
    private fun configureModels(restore: Boolean) {
        modelPage()
        setPhase(if (restore) "voice_restore_models_ui" else "voice_configure_models_ui")
        modelIdle()
        val desiredLocal = if (restore) original!!.getJSONObject("model_permissions").getBoolean("local_allowed") else true
        // Each control runs the page's original revision/CAS handler.
        modelCommand("channels:allow-local") {
            if ((it as CompoundButton).isChecked != desiredLocal) click("channels:allow-local")
        }
        awaitSetting { it.getJSONObject("model_permissions").getBoolean("local_allowed") == desiredLocal }
        modelIdle()
        for ((role, model) in listOf("stt" to "sensevoice_zh_int8", "tts" to "vits_aishell3_zh_int8")) {
            val binding = if (restore) original!!.optJSONObject(role) else JSONObject()
                .put("channel_id", "android_builtin_speech").put("model_id", model)
            chooseRole(role, binding)
        }
        backToChat()
    }

    private fun hostPhase(name: String): JSONObject {
        val file = File(testRoot, "voice-host-$name.json")
        check(!file.exists(), "voice_host_ack_replayed")
        setPhase(name)
        await(25_000, "voice_host_audio_ack_timeout") { file.isFile && file.length() in 1..4096 }
        val result = JSONObject(file.readText())
        check(result.optBoolean("ok") && result.optString("phase") == name, "voice_host_audio_phase_failed")
        return result
    }

    private fun permissionButton(window: AccessibilityNodeInfo, action: (AccessibilityNodeInfo) -> Boolean): Boolean {
        val packageName = window.packageName?.toString().orEmpty()
        val packages = listOf("com.android.permissioncontroller", "com.google.android.permissioncontroller")
        if (packageName !in packages) return false
        // The Google controller uses the AOSP resource namespace on the installed API34 image.
        val ids = packages.map { "$it:id/permission_allow_foreground_only_button" }
        val nodes = ids.flatMap { window.findAccessibilityNodeInfosByViewId(it) }
        try {
            val button = nodes.singleOrNull { it.packageName?.toString() == packageName &&
                it.viewIdResourceName in ids && it.isVisibleToUser && it.isEnabled && it.isClickable } ?: return false
            return action(button)
        } finally { nodes.forEach { it.recycle() } }
    }

    private fun cancelIncompletePermissionDialog() {
        if (!permissionRequested || instrumentation.targetContext.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) return
        val automation = instrumentation.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        val window = automation.rootInActiveWindow ?: return
        val pending = try { permissionButton(window) { true } } finally { window.recycle() }
        if (!pending) return
        setPhase("voice_cancel_incomplete_permission_ui")
        check(automation.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK),
            "voice_original_permission_cancel_rejected")
        await(10_000, "voice_original_permission_dialog_not_cancelled") {
            val active = automation.rootInActiveWindow ?: return@await false
            try { active.packageName?.toString() == instrumentation.targetContext.packageName }
            finally { active.recycle() }
        }
        evidence.put("incomplete_permission_ui_cancelled", true)
    }

    private fun permission() {
        val context = instrumentation.targetContext
        val before = context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        evidence.put("preexisting_record_audio_grant", before)
        if (before) return
        check(allowMicrophoneSystemGrant && hostArmed, "voice_record_audio_user_grant_required")
        permissionRequested = true
        touch(MotionEvent.ACTION_DOWN)
        val automation = instrumentation.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        await(20_000, "voice_original_permission_button_missing") {
            val window = automation.rootInActiveWindow ?: return@await false
            try {
                permissionButton(window) {
                    evidence.put("permission_ui_package", it.packageName?.toString()).put("permission_ui_resource_id", it.viewIdResourceName)
                    check(it.performAction(AccessibilityNodeInfo.ACTION_CLICK), "voice_original_permission_click_rejected")
                    true
                }
            } finally { window.recycle() }
        }
        touch(MotionEvent.ACTION_CANCEL)
        await(10_000, "voice_record_audio_user_grant_not_effective") {
            context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        }
        evidence.put("record_audio_original_system_button_used", true).put("system_permission_bypass_used", false)
        permissionRequested = false
    }

    private fun createSyntheticInput(
        text: String = "\u8bed\u97f3\u9a8c\u6536\u6d4b\u8bd5\u3002\u8bf7\u7b80\u77ed\u786e\u8ba4\u6536\u5230\u3002",
        filename: String = "voice_input.wav"
    ) {
        check(filename in setOf("voice_input.wav", "voice_wake_keyword.wav"), "voice_synthetic_file_invalid")
        val speech = port()
        val speechRoot = property(speech, "speechRoot") as File
        val generated = File(speechRoot, "artifacts/speech-${UUID.randomUUID().toString().replace("-", "")}.wav")
        check(!generated.exists(), "voice_synthetic_file_collision")
        try {
            val result = JSONObject(speech.invokeJson(UUID.randomUUID().toString().replace("-", ""), "text_to_speech",
                JSONObject().put("identity_session", speech.sessionToken()).put("audio_path", generated.absolutePath)
                    .put("text", text)
                    .put("voice", "speaker-66").toString()))
            check(result.optBoolean("ok"), "voice_synthetic_tts_failed")
            val wave = WaveReader.readWave(generated.absolutePath)
            val count = (wave.samples.size.toLong() * 16000 / wave.sampleRate).toInt()
            check(count in 1600..80000, "voice_synthetic_duration_invalid")
            val pcm = ByteBuffer.allocate((count + 8000) * 2).order(ByteOrder.LITTLE_ENDIAN)
            repeat(4000) { pcm.putShort(0) }
            for (index in 0 until count) {
                val position = index.toDouble() * wave.sampleRate / 16000
                val lower = position.toInt().coerceAtMost(wave.samples.lastIndex)
                val upper = (lower + 1).coerceAtMost(wave.samples.lastIndex)
                val value = wave.samples[lower] + (wave.samples[upper] - wave.samples[lower]) * (position - lower)
                pcm.putShort((value * 32767).toInt().coerceIn(-32768, 32767).toShort())
            }
            repeat(4000) { pcm.putShort(0) }
            val target = File(testRoot, filename)
            check(!target.exists() && target.createNewFile(), "voice_synthetic_file_collision")
            target.outputStream().use {
                it.write(ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
                    .put("RIFF".toByteArray()).putInt(pcm.capacity() + 36).put("WAVEfmt ".toByteArray())
                    .putInt(16).putShort(1).putShort(1).putInt(16000).putInt(32000)
                    .putShort(2).putShort(16).put("data".toByteArray()).putInt(pcm.capacity()).array())
                it.write(pcm.array())
            }
        } finally { check(!generated.exists() || generated.delete(), "voice_synthetic_tts_file_cleanup_failed") }
    }

    private fun touch(action: Int) = main {
        // Existing phase boundaries now represent two independent taps, not a held gesture.
        if (action == MotionEvent.ACTION_CANCEL) {
            owner().javaClass.getMethod("cancelMicrophone").invoke(owner())
            pressedView = null
        } else {
            if (action != MotionEvent.ACTION_DOWN && pressedView == null) return@main
            val target = view("chat:microphone")
            check(target.isEnabled, "voice_original_microphone_disabled")
            check(target.performClick(), "voice_original_microphone_touch_rejected")
            pressedView = if (action == MotionEvent.ACTION_DOWN) target else null
        }
    }
    private fun record(name: String): Capture {
        val runtimeBefore = main { property(state(), "runtimeConnected") as Boolean }
        if (name in setOf("cancel", "manual")) check(!runtimeBefore, "voice_chat_runtime_prewarmed_before_capture")
        evidence.put("${name}_runtime_connected_before_press", runtimeBefore)
        touch(MotionEvent.ACTION_DOWN)
        var captured: Capture? = null
        val speech = port()
        await(90_000, "voice_audio_record_not_started") {
            synchronized(property(speech, "captureLock")!!) {
                val value = property(speech, "capture") ?: return@synchronized false
                val recorder = property(value, "recorder") as AudioRecord
                val worker = property(value, "worker") as Thread
                if (worker.isAlive && recorder.recordingState == AudioRecord.RECORDSTATE_RECORDING) {
                    captured = Capture(value, worker, recorder); true
                } else false
            }
        }
        val value = captured!!
        captures.add(value)
        val initialSamples = property(value.value, "samples") as Int
        val ack = hostPhase("voice_audio_$name")
        check(ack.optBoolean("host_microphone_disabled") && ack.optBoolean("injection_completed"), "voice_sdk_injection_not_confirmed")
        val frames = ack.getInt("frames")
        check(frames in 1600..96000, "voice_sdk_frame_count_invalid")
        await(8_000, "voice_audio_record_did_not_consume_fixture_duration") {
            check(value.worker.isAlive, "voice_audio_record_ended_before_release")
            (property(value.value, "samples") as Int) >= initialSamples + frames
        }
        return value
    }
    private fun released(value: Capture): Boolean = !value.worker.isAlive && value.recorder.state == AudioRecord.STATE_UNINITIALIZED
    private fun waitReleased(value: Capture) = await(10_000, "voice_audio_record_not_released") { released(value) }

    private data class PlaybackSource(val run: String, val path: String)
    private class Playback {
        private class Observation(val player: MediaPlayer, val source: PlaybackSource?) {
            var first = -1
            var last = -1
            var progressed = false
            var playingObserved = false
        }
        private val observations = mutableListOf<Observation>()
        fun sample(actual: MediaPlayer?, source: PlaybackSource?) {
            if (actual == null) return
            val observation = observations.firstOrNull { it.player === actual } ?: Observation(actual, source).also {
                observations.add(it)
            }
            try {
                if (!actual.isPlaying) return
                observation.playingObserved = true
                val position = actual.currentPosition
                if (observation.first < 0) observation.first = position
                observation.last = position
                if (position - observation.first >= 40) observation.progressed = true
            } catch (_: IllegalStateException) { }
        }
        fun proof(source: PlaybackSource? = null): JSONObject {
            val matching = observations.filter { source == null || it.source == source }
            return JSONObject().put("is_playing_observed", matching.any { it.playingObserved })
                .put("position_advanced", matching.any { it.progressed })
                .put("final_audio_matched", source != null && matching.isNotEmpty())
                .put("matching_player_count", matching.size)
        }
    }
    private inner class PlaybackObserver(private val session: String) {
        private val playback = Playback()
        private val handler = Handler(Looper.getMainLooper())
        private var closed = false
        private var failure: Throwable? = null
        private val sampler = object : Runnable {
            override fun run() {
                if (closed) return
                try {
                    val projection = property(owner(), "selectedProjection") as ConversationProjection
                    val message = if (projection.metadata.sessionId == session)
                        projection.messages.lastOrNull { it.audioPath != null } else null
                    val source = message?.sourceRunId?.let { PlaybackSource(it, message.audioPath!!) }
                    playback.sample(property(port(), "player") as MediaPlayer?, source)
                } catch (error: Throwable) { failure = error; return }
                handler.postDelayed(this, 20)
            }
        }
        init { handler.post(sampler) }
        fun proof(source: PlaybackSource? = null): JSONObject {
            failure?.let { throw it }
            return playback.proof(source)
        }
        fun close() { closed = true; handler.removeCallbacks(sampler) }
    }
    private fun stopPlayback() = main {
        val owner = owner()
        owner.javaClass.getMethod("stopSpeech").invoke(owner)
    }
    private fun performCase(name: String, session: String, deadline: Long): JSONObject {
        call("voice_arm", JSONObject().put("case", name).put("session_id", session).toString())
        val observer = main {
            check(property(port(), "player") == null, "voice_previous_case_player_not_released")
            PlaybackObserver(session)
        }
        val result = JSONObject().put("session_id", session).put("autoplay", name == "auto")
        evidence.put(name, result)
        var playbackSource: PlaybackSource? = null
        var caseFailure: Throwable? = null
        try {
            val capture = record(name)
            touch(MotionEvent.ACTION_UP)
            waitReleased(capture)
            result.put("audio_record_samples", property(capture.value, "samples"))
                .put("audio_record_released", released(capture))
            setPhase("voice_${name}_run_ui_ack")
            var run = ""
            var runProof = JSONObject()
            await((deadline - SystemClock.elapsedRealtime()).coerceAtLeast(1), "voice_original_run_or_ui_delivery_timeout") {
                val runs = call("runs", session).getJSONArray("run_ids")
                check(runs.length() <= 1, "voice_duplicate_run")
                if (runs.length() == 0) false else {
                    run = runs.getString(0)
                    result.put("run_id", run)
                    runProof = call("run", session, run)
                    result.put("run_ui_ack", runProof)
                    check(runProof.getString("run_status") !in setOf("failed", "cancelled", "timed_out"), "voice_original_run_failed")
                    check(main { property(owner(), "pendingInteraction") == null }, "voice_unexpected_pending_interaction")
                    runProof.getString("run_status") == "completed" && runProof.optBoolean("final_acked") && runProof.optBoolean("final_preview_matches")
                }
            }
            setPhase("voice_${name}_source_observation")
            await(30_000, "voice_original_m01_not_ready") {
                val source = call("voice_observe", session, run)
                val audioPath = source.remove("_final_audio_local_path") as String?
                result.put("source", source)
                check(source.optBoolean("verified") || source.optBoolean("m01_pending"), "voice_source_evidence_failed")
                if (source.optBoolean("verified")) {
                    check(!audioPath.isNullOrBlank(), "voice_original_final_audio_path_missing")
                    playbackSource = PlaybackSource(run, audioPath!!)
                    true
                } else false
            }
            if (name == "manual") {
                check(!main { observer.proof().optBoolean("is_playing_observed") }, "voice_autoplay_off_started_player")
                main { click("speech:play") }
                result.put("autoplay_off_remained_stopped", true)
            } else result.put("autoplay_off_remained_stopped", false)
            // The original autoplay may finish before its asynchronous UI ACK or M01 read.
            setPhase("voice_${name}_physical_playback")
            await(10_000, "voice_media_player_did_not_progress") {
                main { observer.proof(playbackSource).optBoolean("position_advanced") }
            }
            main { click("speech:stop") }
            await(10_000, "voice_media_player_not_released") { main { property(port(), "player") == null } }
            return result
        } catch (error: Throwable) { caseFailure = error; throw error
        } finally {
            main {
                try { result.put("playback", observer.proof(playbackSource)) }
                catch (error: Throwable) {
                    if (caseFailure == null) throw error
                    result.put("playback_observation_error_type", error.javaClass.simpleName)
                }
                finally { observer.close() }
            }
        }
    }

    private fun observeWakeWorker(): WakeWorker? {
        val service = wakeService ?: (property(port(), "wakeMicrophoneOwner") as? MobileVoiceWakeService)
            ?.also { wakeService = it } ?: return null
        val thread = property(service, "worker") as? Thread ?: return null
        val listener = property(service, "listener") as? MobileVoiceWakePort ?: return null
        val value = wakeWorkers.firstOrNull { it.worker === thread } ?: WakeWorker(listener, thread).also { wakeWorkers.add(it) }
        (property(listener, "recorder") as? AudioRecord)?.let {
            value.recorder = it
            if (it.recordingState == AudioRecord.RECORDSTATE_RECORDING) value.recordingObserved = true
        }
        return value
    }

    private fun wakeReleased(value: WakeWorker): Boolean = !value.worker.isAlive &&
        (value.recorder == null || value.recorder!!.state == AudioRecord.STATE_UNINITIALIZED)

    private fun wakeState(): Pair<*, *> = owner().let { it.javaClass.getMethod("voiceWakeState").invoke(it) as Pair<*, *> }

    private fun setWakeWord(word: String) = main {
        val input = view("speech:wake_word") as EditText
        check(input.isEnabled, "voice_wake_word_control_disabled")
        input.setText(word)
    }

    private fun activateWake() {
        speechPage()
        await(20_000, "voice_wake_ui_not_ready") { main { view("speech:wake_enabled").isEnabled } }
        check(main { (view("speech:wake_word") as EditText).text.toString() == originalWake!!.getString("custom_word") },
            "voice_wake_original_word_changed")
        wakeSettingChanged = true
        setPhase("voice_wake_activate_original_ui")
        main { click("speech:wake_enabled") }
        val automation = instrumentation.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        await(20_000, "voice_wake_pronunciation_review_not_shown") {
            val window = automation.rootInActiveWindow ?: return@await false
            val buttons = window.findAccessibilityNodeInfosByViewId("android:id/button1")
            val titles = window.findAccessibilityNodeInfosByViewId("android:id/alertTitle")
            try {
                val context = instrumentation.targetContext
                val button = buttons.singleOrNull { it.isVisibleToUser && it.isEnabled && it.isClickable &&
                    it.text?.toString() == context.getString(R.string.ui_wake_enable) }
                if (window.packageName?.toString() != context.packageName ||
                    titles.none { it.text?.toString() == context.getString(R.string.ui_wake_review_title) } || button == null) false
                else {
                    check(button.performAction(AccessibilityNodeInfo.ACTION_CLICK), "voice_wake_review_click_rejected")
                    true
                }
            } finally { buttons.forEach { it.recycle() }; titles.forEach { it.recycle() }; window.recycle() }
        }
    }

    private fun restoreWakeSettings() {
        if (!wakeSettingChanged) return
        setPhase("voice_wake_return_original_activity")
        main {
            instrumentation.targetContext.startActivity(Intent(Intent.ACTION_MAIN)
                .setClass(instrumentation.targetContext, MainActivity::class.java)
                .addCategory(Intent.CATEGORY_LAUNCHER)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
        }
        await(20_000, "voice_wake_original_activity_not_foreground") { main { property(owner(), "foreground") == true } }
        speechPage()
        await(20_000, "voice_wake_stop_ui_not_ready") { main { view("speech:wake_enabled").isEnabled } }
        main { observeWakeWorker() }
        setWakeWord(originalWake!!.getString("custom_word"))
        setPhase("voice_wake_stop_and_restore_original_ui")
        main {
            if ((view("speech:wake_enabled") as CompoundButton).isChecked) click("speech:wake_enabled")
            else click("speech:wake_save")
        }
        await(20_000, "voice_wake_original_setting_not_restored") {
            main { wakeState().first == false && view("speech:wake_enabled").isEnabled &&
                (view("speech:wake_word") as EditText).text.toString() == originalWake!!.getString("custom_word") }
        }
        wakeWorkers.forEach { value -> await(10_000, "voice_wake_keyword_worker_not_released") { wakeReleased(value) } }
    }

    private fun stopWakeFromNotification() {
        main {
            observeWakeWorker()
            val speech = port()
            synchronized(property(speech, "captureLock")!!) {
                property(speech, "capture")?.let { value ->
                    if (captures.none { it.value === value }) captures.add(Capture(value,
                        property(value, "worker") as Thread, property(value, "recorder") as AudioRecord))
                }
            }
            if (wakeState().first == true) {
                val context = instrumentation.targetContext
                val manager = context.getSystemService(NotificationManager::class.java)
                val notification = manager.activeNotifications.singleOrNull {
                    it.packageName == context.packageName && it.id == 4103 && it.notification.channelId == "yichen_voice_wake"
                }?.notification ?: throw Failure("voice_wake_original_stop_notification_missing")
                val action = notification.actions?.singleOrNull {
                    it.title?.toString() == context.getString(R.string.background_stop)
                } ?: throw Failure("voice_wake_original_stop_action_missing")
                action.actionIntent.send()
                evidence.put("wake_notification_stop_dispatched", true)
            }
        }
        await(10_000, "voice_wake_service_did_not_stop") { main { observeWakeWorker(); wakeState().first == false } }
        wakeWorkers.forEach { value -> await(10_000, "voice_wake_keyword_worker_not_released") { wakeReleased(value) } }
    }

    private fun performWakeCase(session: String, deadline: Long): JSONObject {
        val armed = call("voice_arm", JSONObject().put("case", "wake").put("session_id", session).toString())
        originalWake = armed.getJSONObject("original_wake_preferences")
        val keywordWord = armed.getString("effective_wake_word")
        check(!originalWake!!.getBoolean("enabled"), "voice_preexisting_wake_preference_enabled")
        evidence.put("wake_settings_baseline", originalWake)
        createSyntheticInput()
        createSyntheticInput(keywordWord, "voice_wake_keyword.wav")
        hostArmAttempted = true
        check(hostPhase("voice_audio_arm").optBoolean("host_microphone_disabled"), "voice_host_microphone_guard_required")
        hostArmed = true
        activateWake()
        var keyword: WakeWorker? = null
        await(90_000, "voice_wake_keyword_recorder_not_started") {
            main {
                val nativeOwner = owner()
                val state = wakeState()
                val nativeError = property(nativeOwner, "wakeLastError") as? String
                val value = observeWakeWorker()
                val observed = value ?: wakeWorkers.lastOrNull()
                val recorder = observed?.recorder
                val service = wakeService
                val startup = JSONObject().put("reported_user_started", state.first == true)
                    .put("reported_state", state.second).put("native_phase", property(nativeOwner, "wakePhase"))
                    .put("native_error_code", nativeError ?: JSONObject.NULL)
                    .put("service_observed", service != null)
                    .put("service_promoted", service?.let { property(it, "promoted") } ?: JSONObject.NULL)
                    .put("service_phase", service?.let { property(it, "phase") } ?: JSONObject.NULL)
                    .put("worker_attached", value != null).put("worker_observed", observed != null)
                    .put("worker_alive", observed?.worker?.isAlive == true)
                    .put("recorder_observed", recorder != null)
                    .put("recorder_state", recorder?.state ?: JSONObject.NULL)
                    .put("recorder_recording_state", recorder?.recordingState ?: JSONObject.NULL)
                    .put("recording_observed", observed?.recordingObserved == true)
                evidence.put("wake_startup", startup)
                nativeError?.takeIf { it.startsWith("mobile.wake.") }?.let { throw Failure(it) }
                val configuredWord = nativeOwner.javaClass.getMethod("voiceWakeWord").invoke(nativeOwner) as String?
                if (configuredWord != null) check(configuredWord == keywordWord, "voice_wake_configured_word_changed")
                if (state.first == true && state.second == "listening" && value?.worker?.isAlive == true &&
                    value.recorder?.recordingState == AudioRecord.RECORDSTATE_RECORDING) { keyword = value; true } else false
            }
        }
        val result = JSONObject().put("session_id", session).put("autoplay", true)
            .put("keyword_recorder_observed", true).put("model_id", MobileVoiceWakePort.MODEL_ID)
        evidence.put("wake", result)
        val observer = main { PlaybackObserver(session) }
        var source: PlaybackSource? = null
        var caseFailure: Throwable? = null
        try {
            setPhase("voice_wake_home_background")
            check(instrumentation.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
                .performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_HOME), "voice_wake_home_rejected")
            await(10_000, "voice_wake_activity_not_background") { main { property(owner(), "foreground") == false } }
            result.put("home_background_observed", true)
            val keywordStarted = SystemClock.elapsedRealtime()
            result.put("keyword_hook_started_elapsed_ms", keywordStarted)
            val keywordAck = try { hostPhase("voice_audio_wake_keyword") } finally {
                val finished = SystemClock.elapsedRealtime()
                result.put("keyword_hook_finished_elapsed_ms", finished)
                    .put("keyword_hook_elapsed_ms", finished - keywordStarted)
            }
            check(keywordAck.optBoolean("host_microphone_disabled") && keywordAck.optBoolean("injection_completed"),
                "voice_wake_keyword_injection_unproven")
            var captured: Capture? = null
            var captureEverObserved = false
            await(30_000, "voice_wake_did_not_start_original_capture") {
                main {
                    val nativeOwner = owner()
                    val state = wakeState()
                    val service = wakeService
                    val attachedWorker = service?.let { property(it, "worker") as? Thread }
                    val speech = port()
                    synchronized(property(speech, "captureLock")!!) {
                        val value = property(speech, "capture")
                        val record = value?.let { property(it, "recorder") as AudioRecord }
                        val worker = value?.let { property(it, "worker") as Thread }
                        captureEverObserved = captureEverObserved || value != null
                        result.put("wake_handoff", JSONObject().put("native_user_started", state.first == true)
                            .put("native_phase", property(nativeOwner, "wakePhase"))
                            .put("native_error_code", property(nativeOwner, "wakeLastError") ?: JSONObject.NULL)
                            .put("service_phase", service?.let { property(it, "phase") } ?: JSONObject.NULL)
                            .put("service_promoted", service?.let { property(it, "promoted") } ?: JSONObject.NULL)
                            .put("keyword_worker_same", attachedWorker === keyword!!.worker)
                            .put("keyword_worker_changed", attachedWorker != null && attachedWorker !== keyword!!.worker)
                            .put("keyword_worker_alive", keyword!!.worker.isAlive)
                            .put("keyword_recorder_state", keyword!!.recorder?.state ?: JSONObject.NULL)
                            .put("keyword_recorder_recording_state", keyword!!.recorder?.recordingState ?: JSONObject.NULL)
                            .put("capture_observed", value != null).put("capture_ever_observed", captureEverObserved)
                            .put("capture_reference", value?.let { System.identityHashCode(it) } ?: JSONObject.NULL)
                            .put("capture_worker_alive", worker?.isAlive == true)
                            .put("capture_recorder_state", record?.state ?: JSONObject.NULL)
                            .put("capture_recorder_recording_state", record?.recordingState ?: JSONObject.NULL))
                        if (value != null && worker != null && record != null && worker.isAlive &&
                            record.recordingState == AudioRecord.RECORDSTATE_RECORDING && wakeReleased(keyword!!)) {
                            captured = Capture(value, worker, record); true
                        } else false
                    }
                }
            }
            val capture = captured!!
            captures.add(capture)
            result.put("keyword_worker_exited_before_capture", wakeReleased(keyword!!))
            val initialSamples = property(capture.value, "samples") as Int
            val utteranceAck = hostPhase("voice_audio_wake_utterance")
            check(utteranceAck.optBoolean("host_microphone_disabled") && utteranceAck.optBoolean("injection_completed"),
                "voice_wake_utterance_injection_unproven")
            val frames = utteranceAck.getInt("frames")
            check(frames in 1600..96000, "voice_sdk_frame_count_invalid")
            await(8_000, "voice_wake_capture_did_not_consume_fixture") {
                (property(capture.value, "samples") as Int) >= initialSamples + frames
            }
            waitReleased(capture)
            result.put("audio_record_samples", property(capture.value, "samples")).put("audio_record_released", released(capture))
            var run = ""
            setPhase("voice_wake_original_run_ui_ack")
            await((deadline - SystemClock.elapsedRealtime()).coerceAtLeast(1), "voice_wake_original_run_or_ack_timeout") {
                main { observeWakeWorker() }
                val runs = call("runs", session).getJSONArray("run_ids")
                check(runs.length() <= 1, "voice_duplicate_run")
                if (runs.length() == 0) false else {
                    run = runs.getString(0)
                    result.put("run_id", run)
                    val proof = call("run", session, run)
                    result.put("run_ui_ack", proof)
                    check(proof.getString("run_status") !in setOf("failed", "cancelled", "timed_out"), "voice_original_run_failed")
                    proof.getString("run_status") == "completed" && proof.optBoolean("final_acked") && proof.optBoolean("final_preview_matches")
                }
            }
            setPhase("voice_wake_original_source_observation")
            await(30_000, "voice_original_m01_not_ready") {
                val proof = call("voice_observe", session, run)
                val path = proof.remove("_final_audio_local_path") as String?
                result.put("source", proof)
                check(proof.optBoolean("verified") || proof.optBoolean("m01_pending"), "voice_source_evidence_failed")
                if (proof.optBoolean("verified")) {
                    check(!path.isNullOrBlank(), "voice_original_final_audio_path_missing")
                    source = PlaybackSource(run, path!!); true
                } else false
            }
            setPhase("voice_wake_background_playback")
            await(10_000, "voice_wake_background_player_did_not_progress") {
                main { property(owner(), "foreground") == false && observer.proof(source).optBoolean("position_advanced") }
            }
            result.put("background_reply_playback_observed", true)
            return result
        } catch (error: Throwable) { caseFailure = error; throw error
        } finally {
            main {
                try { result.put("playback", observer.proof(source)) }
                catch (error: Throwable) {
                    if (caseFailure == null) throw error
                    result.put("playback_observation_error_type", error.javaClass.simpleName)
                } finally { observer.close() }
            }
        }
    }

    private fun physicalStopProof(): JSONObject {
        val speech = port()
        val rows = JSONArray(captures.map { JSONObject().put("samples", property(it.value, "samples"))
            .put("worker_exited", !it.worker.isAlive).put("recorder_released", it.recorder.state == AudioRecord.STATE_UNINITIALIZED) })
        val absent = property(speech, "capture") == null
        val wakeAbsent = property(speech, "wakeMicrophoneOwner") == null
        val pressedAbsent = pressedView == null && !(property(owner(), "microphonePressed") as Boolean)
        val proof = JSONObject().put("batch_id", testRoot.name).put("captures", rows)
            .put("port_capture_absent", absent).put("wake_microphone_absent", wakeAbsent).put("pressed_input_absent", pressedAbsent)
            .put("capture_stopped", captures.all(::released) && absent && wakeAbsent && pressedAbsent)
        if (mode == "wake") {
            val stopped = main { wakeState().first == false && (wakeService == null || property(wakeService!!, "promoted") == false) }
            val playerAbsent = property(speech, "player") == null
            val focusAbsent = property(speech, "focus") == null
            proof.put("kws_workers", JSONArray(wakeWorkers.map { JSONObject()
                .put("worker_exited", !it.worker.isAlive).put("recorder_released", wakeReleased(it))
                .put("recording_observed", it.recordingObserved) }))
                .put("wake_service_stopped", stopped).put("player_absent", playerAbsent).put("audio_focus_absent", focusAbsent)
                .put("capture_stopped", proof.optBoolean("capture_stopped") && stopped && playerAbsent && focusAbsent &&
                    wakeWorkers.all(::wakeReleased))
        }
        return proof
    }

    fun run(deadline: Long): JSONObject {
        try {
            setPhase("voice_original_audio_preflight")
            val context = instrumentation.targetContext
            if (mode == "wake") {
                evidence.put("mode", "wake").put("wake_autoplay_false_reply_validated", false)
                check(context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED,
                    "voice_wake_record_audio_user_grant_required")
                check(context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED,
                    "voice_wake_notification_user_grant_required")
                val manager = context.getSystemService(NotificationManager::class.java)
                check(manager.areNotificationsEnabled() &&
                    manager.getNotificationChannel("yichen_voice_wake")?.importance != NotificationManager.IMPORTANCE_NONE,
                    "voice_wake_notification_channel_disabled")
                check(MobileVoiceWakePort.availability(context) == "ready", "voice_wake_model_or_runtime_unavailable")
                evidence.put("preexisting_record_audio_grant", true).put("preexisting_notification_grant", true)
            } else check(context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED ||
                allowMicrophoneSystemGrant, "voice_record_audio_user_grant_required")
            check(property(port(), "wakeMicrophoneOwner") == null, "voice_existing_wake_capture_rejected")
            check(main { owner().let { it.javaClass.getMethod("voiceWakeState").invoke(it) as Pair<*, *> }.first == false },
                "voice_existing_user_started_wake_rejected")
            check(main { property(port(), "capture") == null && property(port(), "player") == null }, "voice_existing_native_audio_rejected")
            setPhase("voice_prepare_original_settings")
            original = call("voice_prepare").getJSONObject("original_settings")
            evidence.put("settings_baseline", original)
            configureModels(false)
            setPhase("voice_attach_passive_observer")
            call("voice_begin"); observerBound = true
            if (mode == "wake") {
                preferences(JSONObject().put("tts_enabled", true).put("auto_play_replies", true).put("include_text_with_voice", true))
                evidence.put("wake", performWakeCase(newSession("voice-wake"), deadline))
            } else {
                preferences(JSONObject().put("tts_enabled", true).put("auto_play_replies", false).put("include_text_with_voice", true))
                setPhase("voice_prepare_synthetic_input")
                createSyntheticInput()
                hostArmAttempted = true
                val arm = hostPhase("voice_audio_arm")
                check(arm.optBoolean("host_microphone_disabled"), "voice_host_microphone_guard_required")
                hostArmed = true
                setPhase("voice_original_microphone_permission")
                permission()
                val manualSession = newSession("voice-manual")
                call("voice_arm", JSONObject().put("case", "cancel").put("session_id", manualSession).toString())
                val cancelled = record("cancel")
                touch(MotionEvent.ACTION_CANCEL); waitReleased(cancelled)
                evidence.put("cancel", call("voice_cancel_observe", manualSession).put("audio_record_released", released(cancelled)))
                evidence.put("manual", performCase("manual", manualSession, deadline))
                preferences(JSONObject().put("tts_enabled", true).put("auto_play_replies", true).put("include_text_with_voice", true))
                evidence.put("auto", performCase("auto", newSession("voice-auto"), deadline))
            }
            evidence.put("business_verified", true)
        } catch (error: Throwable) {
            evidence.put("error_code", if (error is Failure) error.code else "voice_original_path_failed")
                .put("error_type", error.javaClass.simpleName).put("failure_phase", currentPhase)
            if (error is Failure && error.controlTag != null) evidence.put("failure_ui_control", error.controlTag)
        } finally {
            try { if (original != null) {
                setPhase("voice_capture_stop_cleanup")
                if (mode == "wake" && wakeSettingChanged) {
                    try { stopWakeFromNotification() }
                    catch (_: Throwable) { evidence.put("wake_notification_stop_failed", true) }
                    restoreWakeSettings()
                }
                if (pressedView != null) touch(MotionEvent.ACTION_CANCEL)
                stopPlayback()
                captures.forEach(::waitReleased)
                val proof = physicalStopProof()
                File(testRoot, "voice_capture_stop.json").writeText(proof.toString())
                evidence.put("physical_stop", proof)
                if (hostArmAttempted && proof.optBoolean("capture_stopped")) {
                    hostRestored = hostPhase("voice_audio_restore").optBoolean("microphone_setting_restored")
                }
            } } catch (_: Throwable) { evidence.put("physical_stop_or_host_restore_failed", true) }
            try {
                if (observerBound) { call("voice_detach"); observerBound = false }
                if (original != null) {
                    cancelIncompletePermissionDialog()
                    check(main { property(state(), "activeRunId") == null && !(property(state(), "busy") as Boolean) },
                        "voice_restore_requires_original_idle_owner")
                    preferences(original!!.getJSONObject("preferences"), restore = true)
                    configureModels(true)
                    val restored = call("voice_restored")
                    settingsRestored = restored.optBoolean("verified")
                    if (mode == "wake") evidence.put("original_wake_preferences_restored",
                        restored.optBoolean("original_wake_preferences_restored"))
                }
            } catch (error: Throwable) {
                evidence.put("original_settings_restore_failed", true)
                    .put("settings_restore_error_code", if (error is Failure) error.code else "voice_original_restore_path_failed")
                    .put("settings_restore_error_type", error.javaClass.simpleName).put("settings_restore_failure_phase", currentPhase)
                if (error is Failure && error.controlTag != null) evidence.put("settings_restore_failure_ui_control", error.controlTag)
            }
            if (original != null) try {
                evidence.put("settings_after_cleanup", settings()).put("settings_after_cleanup_available", true)
            } catch (_: Throwable) { evidence.put("settings_after_cleanup_available", false) }
        }
        evidence.put("host_microphone_setting_restored", hostRestored).put("original_settings_restored", settingsRestored)
            .put("restore_required", hostArmAttempted && !hostRestored)
            .put("record_audio_permission_preserved", instrumentation.targetContext.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
        val wakeCleanupProven = mode != "wake" || (evidence.optBoolean("original_wake_preferences_restored") &&
            evidence.optBoolean("wake_notification_stop_dispatched") && !evidence.optBoolean("wake_notification_stop_failed"))
        if (evidence.optBoolean("business_verified") && hostRestored && settingsRestored && wakeCleanupProven) {
            evidence.put("source_execution", call("voice_finish")).put("verified", true)
        }
        return evidence
    }
}
