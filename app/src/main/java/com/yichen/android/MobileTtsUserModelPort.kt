package com.yichen.android

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Bundle
import android.os.IBinder
import android.os.Looper
import android.os.Message
import android.os.Messenger
import android.os.ParcelFileDescriptor
import org.json.JSONObject
import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

internal object UserTtsWorkerDiagnostics {
    val failureStages = setOf("input_descriptors", "native_load", "native_pointer", "native_metadata", "generate_request",
        "output_descriptor", "native_generate", "audio_validate", "wave_save", "wave_sync", "wave_hash", "native_release")
    private val failureCodes = setOf("mobile.speech.voices.worker_required", "mobile.speech.voices.scope_changed",
        "mobile.speech.voices.path_invalid", "mobile.speech.voices.user_worker_busy", "mobile.speech.voices.user_worker_bind_failed",
        "mobile.speech.voices.user_worker_request_invalid", "mobile.speech.voices.user_worker_output_invalid",
        "mobile.speech.voices.user_worker_input_invalid",
        "mobile.speech.voices.user_worker_timeout", "mobile.speech.voices.user_worker_failed",
        "mobile.speech.voices.user_worker_receipt_invalid", "mobile.speech.voices.user_worker_wav_invalid",
        "mobile.speech.voices.user_worker_exit_unknown")
    fun errorCode(error: Throwable?): String = if (error == null) "none" else
        error.message?.takeIf { it in failureCodes } ?: "mobile.speech.voices.user_worker_unclassified"
    fun failureStage(raw: Any?): String = (raw as? String)?.takeIf { it in failureStages } ?: "unavailable"
}

/** Private process transport only; authorization, trusted file lookup, CAS and publication stay in MobileSpeechPort. */
internal class MobileTtsUserModelPort(context: Context) {
    private val context = context.applicationContext
    private class Active(val callId: String, val operation: String) {
        val endpoint = AtomicReference<Messenger?>()
        val dead = AtomicBoolean()
        val death = CountDownLatch(1)
        @Volatile var phase = "admitted"
        @Volatile var outcomePhase = "unavailable"
        @Volatile var outcomeCode = "pending"
        @Volatile var transportFailure = "none"
        @Volatile var receiptBytes = -1
        @Volatile var workerFailureStage = "unavailable"
        @Volatile var registered = false
        @Volatile var deathLinked = false
        fun died() {
            dead.set(true)
            // Publish the released slot before waking a caller that may immediately admit another call.
            active.compareAndSet(this, null)
            death.countDown()
        }
    }
    private val observed = AtomicReference<Active?>()
    val busy: Boolean get() = active.get() != null

    // Fixed enums and bounded counts only; never serialize paths, input text, call IDs or exception messages.
    internal fun diagnosticJson(): JSONObject {
        val call = observed.get()
        return JSONObject().put("operation", call?.operation ?: "none").put("phase", call?.phase ?: "idle")
            .put("outcome_phase", call?.outcomePhase ?: "unavailable").put("outcome_code", call?.outcomeCode ?: "none")
            .put("transport_failure", call?.transportFailure ?: "none").put("receipt_bytes", call?.receiptBytes ?: -1)
            .put("worker_failure_stage", call?.workerFailureStage ?: "unavailable")
            .put("binding_registered", call?.registered == true).put("death_linked", call?.deathLinked == true)
            .put("physical_death_observed", call != null && call.deathLinked && call.dead.get())
            .put("never_registered_release", call != null && !call.registered && call.dead.get()).put("global_busy", busy)
            .put("own_call_busy", call != null && active.get() === call)
    }

    fun execute(modelRoot: File, current: () -> Boolean, text: String? = null, speaker: Int = 0, output: File? = null): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper()) { "mobile.speech.voices.worker_required" }
        check(current()) { "mobile.speech.voices.scope_changed" }
        require((text == null) == (output == null)) { "mobile.speech.voices.user_worker_request_invalid" }
        val folder = modelRoot.absoluteFile
        require(folder.canonicalFile == folder && folder.toPath().startsWith(context.filesDir.canonicalFile.toPath()) &&
            folder.parentFile.name == "tts_voices" && folder.parentFile.parentFile.name == "native_preferences" &&
            folder.name.matches(Regex("(pending-)?[0-9a-f]{32}"))) { "mobile.speech.voices.path_invalid" }
        val operation = if (text == null) "validate" else "generate"
        if (text != null) require(text.isNotBlank() && text.toByteArray(Charsets.UTF_8).size <= MobileTtsUserModelService.MAX_TEXT_BYTES &&
            text.codePointCount(0, text.length) <= 4000 && speaker in 0..1023) { "mobile.speech.voices.user_worker_request_invalid" }
        output?.let {
            require(it.absoluteFile == it.canonicalFile && it.toPath().startsWith(context.filesDir.canonicalFile.toPath()) &&
                it.parentFile.name == "artifacts" && it.name.matches(Regex("speech-[0-9a-f]{32}\\.wav")) && it.isFile && it.length() == 0L) {
                "mobile.speech.voices.user_worker_output_invalid"
            }
        }
        val call = Active(UUID.randomUUID().toString().replace("-", ""), operation)
        check(active.compareAndSet(null, call)) { "mobile.speech.voices.user_worker_busy" }
        observed.set(call)
        val descriptors = mutableListOf<ParcelFileDescriptor>()
        var registered = false
        val completed = CountDownLatch(1)
        val receipt = AtomicReference<ByteArray?>()
        val transportError = AtomicBoolean()
        val reader = Executors.newSingleThreadExecutor()
        var pipe: Array<ParcelFileDescriptor>? = null
        var binder: IBinder? = null
        val deathRecipient = IBinder.DeathRecipient { call.died() }
        val connection = object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName, service: IBinder) {
                binder = service
                try {
                    call.phase = "linking_death"
                    service.linkToDeath(deathRecipient, 0)
                    call.deathLinked = true
                    val endpoint = Messenger(service)
                    call.endpoint.set(endpoint)
                    check(current()) { "mobile.speech.voices.scope_changed" }
                    call.phase = "sending_request"
                    endpoint.send(Message.obtain(null, MobileTtsUserModelService.EXECUTE).apply {
                        data = Bundle().apply {
                            putString("call_id", call.callId); putString("operation", operation)
                            putParcelable("model", descriptors[0]); putParcelable("tokens", descriptors[1]); putParcelable("lexicon", descriptors[2])
                            putParcelable("response", checkNotNull(pipe)[1]); putLong("timeout_ms", MobileTtsUserModelService.MAX_TIMEOUT_MS)
                            if (text != null) {
                                putString("text", text); putInt("speaker_id", speaker); putParcelable("wave", descriptors[3])
                            }
                        }
                    })
                    call.phase = "awaiting_receipt"
                } catch (_: Throwable) { call.transportFailure = "connection"; transportError.set(true); completed.countDown() }
                finally { runCatching { pipe?.get(1)?.close() } }
            }
            // EOF is the result boundary. A normal process exit can race the completed pipe read.
            override fun onServiceDisconnected(name: ComponentName) = Unit
            override fun onBindingDied(name: ComponentName) { call.transportFailure = "binding_died"; transportError.set(true); completed.countDown() }
            override fun onNullBinding(name: ComponentName) { call.transportFailure = "null_binding"; transportError.set(true); completed.countDown() }
        }
        try {
            call.phase = "opening_descriptors"
            for ((name, limit) in listOf("model.onnx" to TtsVoicePackage.MAX_MODEL_BYTES,
                "tokens.txt" to TtsVoicePackage.MAX_TEXT_BYTES.toLong(), "lexicon.txt" to TtsVoicePackage.MAX_TEXT_BYTES.toLong())) {
                val file = File(folder, name)
                require(file.canonicalFile == file.absoluteFile && file.isFile && file.length() in 1L..limit) {
                    "mobile.speech.voices.user_worker_input_invalid"
                }
                descriptors.add(ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY))
            }
            output?.let { descriptors.add(ParcelFileDescriptor.open(it, ParcelFileDescriptor.MODE_READ_WRITE)) }
            pipe = ParcelFileDescriptor.createPipe()
            val channels = checkNotNull(pipe)
            reader.execute {
                try {
                    val bytes = ParcelFileDescriptor.AutoCloseInputStream(channels[0]).use {
                        TtsVoicePackage.boundedBytes(it, MobileTtsUserModelService.MAX_RESPONSE_BYTES) { true }
                    }
                    call.receiptBytes = bytes.size
                    receipt.set(bytes)
                } catch (_: Throwable) { call.transportFailure = "receipt_read"; transportError.set(true) }
                finally { completed.countDown() }
            }
            call.phase = "binding"
            registered = context.bindService(Intent(context, MobileTtsUserModelService::class.java),
                Context.BIND_AUTO_CREATE or Context.BIND_NOT_FOREGROUND or Context.BIND_WAIVE_PRIORITY, context.mainExecutor, connection)
            call.registered = registered
            check(registered) { "mobile.speech.voices.user_worker_bind_failed" }
            val deadline = android.os.SystemClock.elapsedRealtime() + MobileTtsUserModelService.MAX_TIMEOUT_MS
            while (!completed.await(100, TimeUnit.MILLISECONDS)) {
                check(current()) { "mobile.speech.voices.scope_changed" }
                check(android.os.SystemClock.elapsedRealtime() < deadline) { "mobile.speech.voices.user_worker_timeout" }
            }
            check(current()) { "mobile.speech.voices.scope_changed" }
            check(!transportError.get() && receipt.get()?.isNotEmpty() == true) { "mobile.speech.voices.user_worker_failed" }
            call.phase = "validating_receipt"
            val result = TtsVoicePackage.strictJson(checkNotNull(receipt.get()))
            require(result.opt("ok") is Boolean && result.getString("call_id") == call.callId &&
                result.getString("profile") == MobileTtsUserModelService.PROFILE && result.getString("operation") == operation &&
                TtsVoicePackage.integer(result, "pid", 1L..Int.MAX_VALUE.toLong()) != android.os.Process.myPid().toLong() &&
                TtsVoicePackage.integer(result, "uid", 1L..Int.MAX_VALUE.toLong()) == android.os.Process.myUid().toLong()) {
                "mobile.speech.voices.user_worker_receipt_invalid"
            }
            val failureStage = result.opt("failure_stage")
            call.workerFailureStage = UserTtsWorkerDiagnostics.failureStage(failureStage)
            require(failureStage == null || call.workerFailureStage != "unavailable") { "mobile.speech.voices.user_worker_receipt_invalid" }
            check(result.getBoolean("ok")) { "mobile.speech.voices.user_worker_failed" }
            TtsVoicePackage.integer(result, "num_speakers", 1L..1024L)
            val rate = TtsVoicePackage.integer(result, "sample_rate", 8000L..96000L).toInt()
            output?.let { call.phase = "validating_wave"; validateWave(it, result, rate) }
            call.outcomeCode = "success"
            return result
        } catch (error: Throwable) {
            call.outcomeCode = UserTtsWorkerDiagnostics.errorCode(error)
            throw error
        } finally {
            call.outcomePhase = call.phase
            call.phase = "awaiting_physical_exit"
            // A cancelled/timed-out worker may still hold native tensors. Never release the physical lease on mere logical cancellation.
            runCatching { call.endpoint.get()?.send(Message.obtain(null, MobileTtsUserModelService.STOP).apply {
                data = Bundle().apply { putString("call_id", call.callId) }
            }) }
            if (registered) runCatching { context.unbindService(connection) }
            if (!registered) call.died()
            if (!call.dead.get()) call.death.await(5, TimeUnit.SECONDS)
            descriptors.forEach { runCatching { it.close() } }
            pipe?.forEach { runCatching { it.close() } }
            reader.shutdownNow()
            if (call.dead.get()) binder?.let { runCatching { it.unlinkToDeath(deathRecipient, 0) } }
            if (!call.dead.get()) {
                call.phase = "physical_exit_unknown"
                call.outcomeCode = "mobile.speech.voices.user_worker_exit_unknown"
                throw IllegalStateException("mobile.speech.voices.user_worker_exit_unknown")
            }
            call.phase = "physical_exit_confirmed"
        }
    }

    private fun validateWave(file: File, result: JSONObject, rate: Int) {
        val size = TtsVoicePackage.integer(result, "wav_bytes", 45L..MobileTtsUserModelService.MAX_WAV_BYTES)
        require(file.isFile && file.length() == size && result.opt("wav_sha256") is String &&
            result.getString("wav_sha256").matches(Regex("[0-9a-f]{64}"))) { "mobile.speech.voices.user_worker_wav_invalid" }
        RandomAccessFile(file, "r").use { input ->
            val header = ByteArray(44).also { input.readFully(it) }
            fun ascii(start: Int, length: Int) = String(header, start, length, Charsets.US_ASCII)
            val little = ByteBuffer.wrap(header).order(ByteOrder.LITTLE_ENDIAN)
            require(ascii(0, 4) == "RIFF" && ascii(8, 8) == "WAVEfmt " && ascii(36, 4) == "data" &&
                little.getInt(4).toLong() + 8L == size && little.getInt(16) == 16 && little.getShort(20).toInt() == 1 &&
                little.getShort(22).toInt() == 1 && little.getInt(24) == rate && little.getInt(28) == rate * 2 &&
                little.getShort(32).toInt() == 2 && little.getShort(34).toInt() == 16 && little.getInt(40).toLong() + 44L == size) {
                "mobile.speech.voices.user_worker_wav_invalid"
            }
        }
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val bytes = ByteArray(64 * 1024)
            while (true) { val count = input.read(bytes); if (count < 0) break; digest.update(bytes, 0, count) }
        }
        require(digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) } == result.getString("wav_sha256")) {
            "mobile.speech.voices.user_worker_wav_invalid"
        }
    }
    companion object { private val active = AtomicReference<Active?>() }
}
