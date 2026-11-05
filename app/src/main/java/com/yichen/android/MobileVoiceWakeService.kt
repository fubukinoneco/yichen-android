package com.yichen.android

import android.Manifest
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean

/** User-started microphone FGS, bound to the existing authenticated native owner. */
class MobileVoiceWakeService : Service() {
    internal data class Scope(val target: MicrophoneInputTarget, val generation: Long)

    internal interface Host {
        val speechPort: MobileSpeechPort
        fun foreground(): Boolean
        fun enabled(): Boolean
        fun currentScope(): Scope?
        fun mayListen(): Boolean
        fun onState(state: String)
        fun onStartRejected(scope: Scope, code: String)
        fun onMicrophoneReleased() { }
        fun onCapture(scope: Scope, permit: CapturePermit, captureJson: String, complete: () -> Unit)
    }

    internal class CapturePermit internal constructor(private val service: MobileVoiceWakeService,
        internal val scope: Scope, private val expires: Long) {
        private val consumed = AtomicBoolean()
        internal fun current(port: MobileSpeechPort): Boolean =
            SystemClock.elapsedRealtime() < expires && service.permitCurrent(this, port)
        internal fun claim(port: MobileSpeechPort): Boolean = current(port) && consumed.compareAndSet(false, true)
        internal fun holdForResponse(deliveryCurrent: () -> Boolean): ResponsePermit? =
            if (!consumed.get() || SystemClock.elapsedRealtime() >= expires) null
            else service.holdForResponse(this, deliveryCurrent)
    }

    internal class ResponsePermit internal constructor(private val service: MobileVoiceWakeService,
        internal val scope: Scope, private val deliveryCurrent: () -> Boolean) {
        internal fun current(port: MobileSpeechPort): Boolean =
            service.responseCurrent(this, port) && deliveryCurrent()
        internal fun complete() { service.main.post { service.completeResponse(this) } }
    }

    private data class Request(val host: Host, val scope: Scope,
        val configuration: MobileVoiceWakePort.Configuration, val expires: Long)

    private val main = Handler(Looper.getMainLooper())
    private val microphoneCallbacks = Handler(Looper.getMainLooper())
    @Volatile private var promoted = false
    @Volatile private var request: Request? = null
    @Volatile private var permit: CapturePermit? = null
    @Volatile private var responsePermit: ResponsePermit? = null
    private var listener: MobileVoiceWakePort? = null
    private var listenerGate: MobileWakeListenerGate? = null
    private var worker: Thread? = null
    private var phase = "stopped"
    private val wakePrompt by lazy { MobileWakePrompt(this) }
    private var cueGeneration = 0L
    private var cueScope: Scope? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == STOP) { stopListener(); return START_NOT_STICKY }
        val key = intent?.getStringExtra("native_request")
        val next = if (key != null) pending.remove(key) else null
        if (request != null) {
            next?.host?.onStartRejected(next.scope, "mobile.wake.already_running")
            return START_NOT_STICKY
        }
        try {
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(NotificationChannel(CHANNEL, getString(R.string.background_wake_channel), NotificationManager.IMPORTANCE_LOW)
                .apply { setSound(null, null); enableVibration(false); setShowBadge(false) })
            startForeground(NOTIFICATION_ID, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            promoted = true
        } catch (error: Exception) {
            MobileDiagnosticLog.record("wake.promotion_failed", error.javaClass.simpleName)
            next?.host?.onStartRejected(next.scope, "mobile.wake.service_start_denied")
            stopListener(); return START_NOT_STICKY
        }
        val rejection = when {
            next == null -> null
            next.expires <= SystemClock.elapsedRealtime() -> "mobile.wake.lease_expired"
            !next.host.foreground() -> "mobile.wake.foreground_required"
            !next.host.enabled() -> "mobile.wake.disabled"
            next.host.currentScope() != next.scope -> "mobile.wake.capture_scope_changed"
            !MobileVoiceWakePort.permission(this) -> "mobile.wake.microphone_permission_required"
            !notificationsGranted(this) -> "mobile.wake.notification_permission_required"
            else -> null
        }
        if (next == null || rejection != null) {
            if (next != null && rejection != null) next.host.onStartRejected(next.scope, rejection)
            stopListener(); return START_NOT_STICKY
        }
        request = next
        try {
            current = this
            startListening()
        } catch (_: Exception) {
            next.host.onState("mobile.wake.service_start_denied")
            stopListener()
        }
        return START_NOT_STICKY
    }

    private fun sessionCurrent(): Boolean {
        val value = request ?: return false
        val now = value.host.currentScope() ?: return false
        // Submitting this utterance legitimately changes activeRun/inputWait.
        // Service residency is bound to identity, conversation and its generation.
        return promoted && value.host.enabled() && now.generation == value.scope.generation
            && now.target.sessionId == value.scope.target.sessionId
            && now.target.authSessionId == value.scope.target.authSessionId
            && MobileVoiceWakePort.permission(this) && notificationsGranted(this)
    }

    internal fun ownsPort(port: MobileSpeechPort): Boolean = sessionCurrent() && request?.host?.speechPort === port

    private fun permitCurrent(value: CapturePermit, port: MobileSpeechPort): Boolean =
        permit === value && value.scope == request?.host?.currentScope() && ownsPort(port)

    private fun responseCurrent(value: ResponsePermit, port: MobileSpeechPort): Boolean =
        responsePermit === value && ownsPort(port)

    private fun holdForResponse(value: CapturePermit, deliveryCurrent: () -> Boolean): ResponsePermit? {
        check(Looper.myLooper() == Looper.getMainLooper())
        val owner = request?.host ?: return null
        if (permit !== value || !sessionCurrent() || !deliveryCurrent()) return null
        // Called by the native owner only AFTER the original guarded input submit.
        // Delivery fence remains live. This is not another JSON permission.
        val next = ResponsePermit(this, value.scope, deliveryCurrent)
        owner.speechPort.revokeWakePermit(value)
        permit = null
        responsePermit = next
        state("awaiting_response")
        return next
    }

    internal fun refresh() {
        check(Looper.myLooper() == Looper.getMainLooper())
        if (!sessionCurrent()) stopListener()
        else {
            if (cueScope != null && cueScope != request?.host?.currentScope()) {
                cancelWakePrompt()
                state("paused")
            }
            if (request?.host?.mayListen() != true) {
                listenerGate?.pauseForOwner()
                listener?.stop()
            }
        }
    }

    internal fun resumeWhenIdle() {
        check(Looper.myLooper() == Looper.getMainLooper())
        if (!sessionCurrent()) { stopListener(); return }
        if (cueScope == null && permit == null && responsePermit == null && worker == null && request?.host?.mayListen() == true) startListening()
    }

    private fun startListening() {
        val value = request ?: return
        if (!sessionCurrent() || cueScope != null || worker != null || permit != null || responsePermit != null || !value.host.mayListen()) return
        if (!value.host.speechPort.reserveWakeMicrophone(this)) { state("paused"); return }
        val next = MobileVoiceWakePort(this)
        val gate = MobileWakeListenerGate({ request === value && sessionCurrent() }, { value.host.mayListen() })
        listener = next
        listenerGate = gate
        state("listening")
        val thread = Thread({
            var hit = false
            var error: String? = null
            try { hit = next.listen(value.configuration, gate::current) }
            catch (failure: Exception) { error = failure.message?.takeIf { it.startsWith("mobile.wake.") }
                ?: "mobile.wake.listener_failed" }
            finally {
                // listen() released AudioRecord, stream and model BEFORE this handoff.
                value.host.speechPort.releaseWakeMicrophone(this)
                // onDestroy may remove service timers, never this release proof.
                microphoneCallbacks.post { value.host.onMicrophoneReleased() }
                main.post {
                    if (listener !== next) return@post
                    listener = null; listenerGate = null; worker = null
                    if (!sessionCurrent() || gate.authorizationLost) { stopListener(); return@post }
                    if (error == "mobile.wake.revoked" && request === value &&
                        gate.pausedForOwner()) {
                        MobileDiagnosticLog.record("wake.listener.owner_paused")
                        state("paused")
                        resumeWhenIdle()
                    }
                    else if (error != null) { value.host.onState(error!!); stopListener() }
                    else if (hit) captureAfterWake(value)
                    else { state("paused"); resumeWhenIdle() }
                }
            }
        }, "yichen-native-keyword-spotter")
        worker = thread
        thread.start()
    }

    private fun cancelWakePrompt() {
        cueGeneration++
        cueScope = null
        wakePrompt.stop()
    }

    private fun captureAfterWake(value: Request) {
        if (!sessionCurrent() || !value.host.mayListen()) { state("paused"); return }
        val scope = value.host.currentScope() ?: return
        val binding = try { MobileWakeAudioBinding(value.host.speechPort.wakePromptRoot(scope.target.authSessionId),
            scope.target.authSessionId, scope.generation) } catch (_: Exception) {
            value.host.onState("mobile.wake.prompt_failed")
            stopListener()
            return
        }
        val generation = ++cueGeneration
        cueScope = scope
        state("acknowledging")
        val cueDone = AtomicBoolean()
        fun current() = cueGeneration == generation && cueScope == scope && request === value &&
            sessionCurrent() && value.host.currentScope() == scope && permit == null && responsePermit == null
        fun begin() {
            if (!cueDone.compareAndSet(false, true)) return
            if (!current()) return
            cueGeneration++
            cueScope = null
            wakePrompt.stop()
            if (!sessionCurrent() || value.host.currentScope() != scope || permit != null) return
            beginWakeCapture(value, scope)
        }
        wakePrompt.play(binding, ::current, done = { begin() }, failed = { error ->
            if (cueDone.compareAndSet(false, true) && current()) {
                value.host.onState(error)
                stopListener()
            }
        })
    }

    private fun beginWakeCapture(value: Request, scope: Scope) {
        val next = CapturePermit(this, scope, SystemClock.elapsedRealtime() + CAPTURE_PERMIT_MS)
        permit = next
        val result = JSONObject(value.host.speechPort.startWakeCaptureJson(next))
        if (!result.optBoolean("ok")) {
            MobileDiagnosticLog.record("wake.capture_failed", result.optString("error_code"))
            value.host.onState(result.optString("error_code")); complete(next); return
        }
        state("arming_capture")
        fun drain() {
            state("transcribing")
            Thread({
                val captureJson = value.host.speechPort.finishWakeCaptureJson(next)
                main.post {
                    if (permit !== next || !next.current(value.host.speechPort)) { complete(next); return@post }
                    val capture = JSONObject(captureJson)
                    if (!capture.optBoolean("ok")) {
                        MobileDiagnosticLog.record("wake.capture_failed", capture.optString("error_code"))
                        value.host.onState(capture.optString("error_code"))
                        if (capture.optString("error_code") == "mobile.speech.wake_capture_resource_limit") stopListener()
                        else complete(next)
                    }
                    else value.host.onCapture(next.scope, next, captureJson) { main.post { complete(next) } }
                }
            }, "yichen-wake-microphone-drain").start()
        }
        val observe = object : Runnable {
            override fun run() {
                if (permit !== next || !next.current(value.host.speechPort)) { complete(next); return }
                val (recording, finished) = value.host.speechPort.wakeCaptureState(next)
                if (recording && phase == "arming_capture") state("capturing")
                if (finished) drain()
                else main.postDelayed(this, 250)
            }
        }
        main.post(observe)
        main.postDelayed({
            if (permit === next) { state("mobile.wake.lease_expired"); stopListener() }
        }, CAPTURE_PERMIT_MS)
    }

    private fun complete(value: CapturePermit) {
        if (permit !== value) return
        request?.host?.speechPort?.revokeWakePermit(value)
        permit = null
        // Only an explicit owner-completion event restarts listening, never a timer.
        state("paused")
        resumeWhenIdle()
    }

    private fun completeResponse(value: ResponsePermit) {
        if (responsePermit !== value) return
        request?.host?.speechPort?.revokeWakeResponse(value)
        responsePermit = null
        state("paused")
        resumeWhenIdle()
    }

    private fun state(value: String) {
        phase = value
        MobileDiagnosticLog.record("wake.state", value)
        if (promoted) getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, notification())
        request?.host?.onState(value)
    }

    private fun notification(): Notification {
        val stopIntent = Intent(this, MobileVoiceWakeService::class.java).setAction(STOP)
        val stop = PendingIntent.getService(this, 0, stopIntent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val text = when (phase) {
            "acknowledging", "arming_capture" -> R.string.background_wake_acknowledging
            "listening" -> R.string.background_wake_listening
            "capturing" -> R.string.background_wake_capturing
            "transcribing" -> R.string.background_wake_transcribing
            "awaiting_response" -> R.string.background_wake_awaiting_response
            else -> R.string.background_wake_paused
        }
        return Notification.Builder(this, CHANNEL).setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle(getString(R.string.background_wake_title)).setContentText(getString(text))
            .setOngoing(true).setOnlyAlertOnce(true).setVisibility(Notification.VISIBILITY_PRIVATE)
            .setCategory(Notification.CATEGORY_SERVICE)
            .addAction(Notification.Action.Builder(null, getString(R.string.background_stop), stop).build()).build()
    }

    internal fun stopListener() {
        promoted = false
        cancelWakePrompt()
        listener?.stop()
        val host = request?.host
        permit?.let { host?.speechPort?.revokeWakePermit(it) }
        permit = null
        responsePermit?.let { host?.speechPort?.revokeWakeResponse(it) }
        responsePermit = null
        state("stopped")
        // onDestroy repeats cleanup; its old host must not stop a newly bound listener.
        request = null
        if (current === this) current = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onTaskRemoved(rootIntent: Intent?) { stopListener(); super.onTaskRemoved(rootIntent) }
    override fun onDestroy() { stopListener(); main.removeCallbacksAndMessages(null); super.onDestroy() }

    companion object {
        private const val CHANNEL = "yichen_voice_wake"
        private const val NOTIFICATION_ID = 4103
        private const val STOP = "com.yichen.android.VOICE_WAKE_STOP"
        private const val POST_CAPTURE_PERMIT_MS = 90_000L
        private const val CAPTURE_PERMIT_MS = MobileSpeechPort.WAKE_RESOURCE_SECONDS * 1000L + POST_CAPTURE_PERMIT_MS
        private val pending = ConcurrentHashMap<String, Request>()
        @Volatile private var current: MobileVoiceWakeService? = null

        private fun notificationsGranted(context: android.content.Context): Boolean {
            val manager = context.getSystemService(NotificationManager::class.java)
            return (android.os.Build.VERSION.SDK_INT < 33 ||
                context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) &&
                manager.areNotificationsEnabled() && manager.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
        }

        internal fun startFromVisibleActivity(activity: Activity, host: Host,
            configuration: MobileVoiceWakePort.Configuration): String {
            check(Looper.myLooper() == Looper.getMainLooper())
            val scope = host.currentScope() ?: return "mobile.wake.identity_unavailable"
            if (!host.foreground() || activity.isFinishing || activity.isDestroyed) return "mobile.wake.foreground_required"
            if (!host.enabled()) return "mobile.wake.disabled"
            if (!MobileVoiceWakePort.permission(activity)) return "mobile.wake.microphone_permission_required"
            if (!notificationsGranted(activity)) return "mobile.wake.notification_permission_required"
            val available = MobileVoiceWakePort.availability(activity)
            if (available != "ready") return "mobile.wake.$available"
            try { MobileVoiceWakePort.validateConfiguration(activity, configuration) }
            catch (_: Exception) { return "mobile.wake.keyword_invalid" }
            if (current != null) return "mobile.wake.already_running"
            val key = UUID.randomUUID().toString()
            pending.clear()
            pending[key] = Request(host, scope, configuration, SystemClock.elapsedRealtime() + 10_000)
            return try {
                activity.startForegroundService(Intent(activity, MobileVoiceWakeService::class.java).putExtra("native_request", key))
                "starting"
            } catch (_: Exception) { pending.remove(key); "mobile.wake.service_start_denied" }
        }

        internal fun refreshCurrent() { current?.refresh() }
        internal fun resumeCurrentWhenIdle() { current?.resumeWhenIdle() }
        internal fun stopCurrent() { pending.clear(); current?.stopListener() }
        internal fun stopForHost(host: Host) {
            check(Looper.myLooper() == Looper.getMainLooper())
            pending.entries.removeIf { it.value.host === host }
            current?.takeIf { it.request?.host === host }?.stopListener()
        }
        internal fun stopForPort(port: MobileSpeechPort) {
            val service = current ?: return
            if (service.request?.host?.speechPort !== port) return
            service.promoted = false
            service.listener?.stop()
            service.main.post { service.stopListener() }
        }
    }
}
