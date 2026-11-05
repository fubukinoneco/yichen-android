package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.app.AlertDialog
import android.view.View
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/** Test-only native loading and silent WAV generation from a labeled copy of bundled assets, not a user identity/model. */
internal object TtsVoiceDeviceProbe {
    fun verifyNativeFixture(activity: Activity, instrumentation: Instrumentation, report: JSONObject) {
        check(android.os.Looper.myLooper() != android.os.Looper.getMainLooper())
        val context = activity.applicationContext
        val root = File(context.filesDir, "maintenance-validation/tts-${UUID.randomUUID()}").apply { check(mkdirs()) }
        val authenticated = AtomicBoolean(true)
        val session = "maintenance-test-only-tts-session"
        val port = MobileSpeechPort(context, { authenticated.get() }, { session }, { true })
        port.bindRoot(root)
        fun data(raw: String): JSONObject = JSONObject(raw).also {
            check(it.getBoolean("ok")) { "TTS fixture failed: ${it.optString("error_code")}" }
        }.getJSONObject("data")
        fun state() = data(port.ttsVoiceStatusJson(session))
        fun selected(value: JSONObject) = value.getJSONObject("selected")
        fun failed(raw: String, code: String) {
            val value = JSONObject(raw)
            check(!value.getBoolean("ok") && value.getString("error_code") == code) { "Unexpected TTS fixture rejection: $value" }
        }
        val milestones = JSONArray()
        val progress = JSONObject().put("milestones", milestones)
        report.put("tts_voice_native_progress", progress)
        fun milestone(stage: String) { progress.put("phase", stage); milestones.put(stage) }
        try {
            val callback = UserTtsGenerationCallback(64L)
            val callbackMethod = callback.javaClass.getDeclaredMethod("invoke", FloatArray::class.java)
            check(callbackMethod.returnType == java.lang.Integer::class.java &&
                callbackMethod.invoke(callback, FloatArray(10)) == 1 && callbackMethod.invoke(callback, FloatArray(1)) == 0 &&
                callback.limitExceeded && callbackMethod.invoke(callback, FloatArray(0)) == 0)
            milestone("jni_callback_abi_verified")
            var observed = state()
            check(observed.getLong("revision") == 0L && selected(observed).getString("model_id") == TtsVoiceLibrary.BUILTIN &&
                selected(observed).getInt("speaker_id") == 66)
            observed = data(port.selectTtsVoiceJson(session, 0L, TtsVoiceLibrary.BUILTIN, 7))
            check(selected(observed).getInt("speaker_id") == 7)
            milestone("original_default_and_builtin_selection_verified")
            val zip = File(root, "fixture-bundled-vits.zip")
            val specs = JSONObject()
            val sources = mapOf("model.onnx" to "model.int8.onnx", "tokens.txt" to "tokens.txt", "lexicon.txt" to "lexicon.txt")
            for ((name, asset) in sources) {
                val digest = MessageDigest.getInstance("SHA-256")
                var size = 0L
                context.assets.open("speech_models/vits-aishell3-zh-int8/$asset").use { input ->
                    val bytes = ByteArray(64 * 1024)
                    while (true) {
                        val count = input.read(bytes)
                        if (count < 0) break
                        digest.update(bytes, 0, count); size += count
                    }
                }
                specs.put(name, JSONObject().put("size_bytes", size).put("sha256",
                    digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) }))
            }
            val manifest = JSONObject().put("schema_version", 1).put("format", TtsVoicePackage.PROFILE)
                .put("runtime", "sherpa-onnx-1.13.4").put("name", "maintenance fixture bundled VITS copy")
                .put("num_speakers", 174).put("sample_rate", 8000).put("default_speaker", 66).put("files", specs)
            ZipOutputStream(FileOutputStream(zip)).use { output ->
                output.setLevel(0)
                output.putNextEntry(ZipEntry("voice.json"))
                output.write(manifest.toString().toByteArray(Charsets.UTF_8)); output.closeEntry()
                for ((name, asset) in sources) {
                    output.putNextEntry(ZipEntry(name))
                    context.assets.open("speech_models/vits-aishell3-zh-int8/$asset").use { it.copyTo(output) }
                    output.closeEntry()
                }
            }
            val beforeImport = observed.getLong("revision")
            observed = zip.inputStream().use { data(port.importTtsVoiceJson(session, beforeImport, it) { true }) }
            val imports = observed.getJSONArray("models")
            check(imports.length() == 2 && selected(observed).getString("model_id") == TtsVoiceLibrary.BUILTIN &&
                selected(observed).getInt("speaker_id") == 7)
            val imported = imports.getJSONObject(1)
            check(imported.getInt("num_speakers") == 174 && imported.getInt("sample_rate") == 8000)
            milestone("actual_import_and_metadata_verified")
            val id = imported.getString("model_id")
            observed = data(port.selectTtsVoiceJson(session, observed.getLong("revision"), id, 9))
            val canonical = observed.toString()
            val cold = MobileTtsVoiceLibrary(context, root).library.projection()
            check(selected(cold).toString() == selected(observed).toString() && cold.getLong("revision") == observed.getLong("revision"))
            milestone("selected_model_cold_retention_verified")

            fun synthesize(voice: String): JSONObject {
                val path = File(root, "artifacts/speech-${UUID.randomUUID().toString().replace("-", "")}.wav")
                val payload = JSONObject().put("identity_session", session).put("audio_path", path.absolutePath)
                    .put("text", "一").put("voice", voice)
                val result = data(port.invokeJson(UUID.randomUUID().toString().replace("-", ""), "text_to_speech", payload.toString()))
                check(path.isFile && path.length() > 44L && result.getInt("sample_rate") == 8000)
                // Deliberately no MediaPlayer, AudioRecord, audio focus, network, real identity or model owner.
                return result
            }
            val native = synthesize("native-selected")
            check(native.getString("voice_model_id") == id && native.getInt("speaker_id") == 9)
            milestone("selected_user_model_silent_wav_verified")
            val explicit = synthesize("speaker-3")
            check(explicit.getString("voice_model_id") == TtsVoiceLibrary.BUILTIN && explicit.getInt("speaker_id") == 3)
            milestone("explicit_builtin_silent_wav_verified")
            failed(port.selectTtsVoiceJson(session, beforeImport, TtsVoiceLibrary.BUILTIN, 0), "mobile.speech.voices.revision_conflict")
            failed(port.removeTtsVoiceJson(session, observed.getLong("revision"), id), "mobile.speech.voices.selected_model_in_use")
            val bad = "not a voice archive".byteInputStream()
            failed(port.importTtsVoiceJson(session, observed.getLong("revision"), bad) { true }, "mobile.speech.voices.archive_invalid")
            failed(zip.inputStream().use { port.importTtsVoiceJson(session, observed.getLong("revision"), it) { false } },
                "mobile.speech.voices.scope_changed")
            val entered = CountDownLatch(1); val release = CountDownLatch(1)
            var cancellation: String? = null
            val revision = observed.getLong("revision")
            val worker = Thread {
                zip.inputStream().use { source ->
                    val blocked = object : InputStream() {
                        override fun read() = source.read()
                        override fun read(bytes: ByteArray, offset: Int, length: Int): Int {
                            entered.countDown()
                            check(release.await(20, TimeUnit.SECONDS))
                            return source.read(bytes, offset, length)
                        }
                    }
                    cancellation = port.importTtsVoiceJson(session, revision, blocked) { true }
                }
            }
            worker.start()
            try { check(entered.await(10, TimeUnit.SECONDS)); port.cancelTtsVoiceImports() }
            finally { release.countDown(); worker.join(20000) }
            check(!worker.isAlive)
            failed(checkNotNull(cancellation), "mobile.speech.voices.scope_changed")
            authenticated.set(false)
            failed(port.ttsVoiceStatusJson(session), "mobile.speech.identity_changed")
            authenticated.set(true)
            check(state().toString() == canonical)
            val cleanup = JSONObject(port.beginStorageCleanupJson(session, 0L))
            check(cleanup.getBoolean("ok"))
            try {
                failed(zip.inputStream().use { port.importTtsVoiceJson(session, revision, it) { true } }, "mobile.speech.voices.busy")
            } finally { check(port.endStorageCleanup(cleanup.getString("token"))) }
            check(state().toString() == canonical)
            milestone("cas_cancel_scope_and_cleanup_retention_verified")
            fun graphPackage(name: String, invalidOperator: Boolean): File {
                val model = faultGraph(invalidOperator)
                val graphSpecs = JSONObject(specs.toString()).put("model.onnx", JSONObject().put("size_bytes", model.size)
                    .put("sha256", MessageDigest.getInstance("SHA-256").digest(model).joinToString("") { "%02x".format(it.toInt() and 255) }))
                val graphManifest = JSONObject(manifest.toString()).put("name", name).put("files", graphSpecs)
                val archive = File(root, "$name.zip")
                ZipOutputStream(FileOutputStream(archive)).use { output ->
                    output.setLevel(0)
                    output.putNextEntry(ZipEntry("voice.json")); output.write(graphManifest.toString().toByteArray(Charsets.UTF_8)); output.closeEntry()
                    output.putNextEntry(ZipEntry("model.onnx")); output.write(model); output.closeEntry()
                    for (textFile in listOf("tokens.txt", "lexicon.txt")) {
                        output.putNextEntry(ZipEntry(textFile))
                        context.assets.open("speech_models/vits-aishell3-zh-int8/$textFile").use { it.copyTo(output) }; output.closeEntry()
                    }
                }
                return archive
            }
            val incompatible = graphPackage("test-only-load-rejection", true)
            failed(incompatible.inputStream().use { port.importTtsVoiceJson(session, revision, it) { true } }, "mobile.speech.voices.user_worker_failed")
            check(state().toString() == canonical)
            milestone("native_load_failure_not_published")
            // This tiny graph loads, but its data-dependent Reshape fails only during native Generate.
            // It is staged directly, never catalog-published; import deliberately does not synthesize a test phrase.
            val dynamic = graphPackage("test-only-dynamic-reshape-failure", false)
            val library = MobileTtsVoiceLibrary(context, root).library
            val prepared = dynamic.inputStream().use { library.prepare(it, revision) { true } }
            val userWorker = MobileTtsUserModelPort(context)
            try {
                val loaded = userWorker.execute(prepared.folder, { true })
                check(loaded.getInt("num_speakers") == 174 && loaded.getInt("pid") != android.os.Process.myPid())
                milestone("dynamic_graph_actual_load_verified")
                val output = File(root, "artifacts/speech-${UUID.randomUUID().toString().replace("-", "")}.wav").canonicalFile
                    .apply { check(createNewFile()) }
                milestone("dynamic_graph_generate_attempted")
                val attempt = runCatching { userWorker.execute(prepared.folder, { true }, "一", 9, output) }
                val rejected = attempt.exceptionOrNull()
                val code = UserTtsWorkerDiagnostics.errorCode(rejected)
                val workerBusy = userWorker.busy
                progress.put("dynamic_generate", JSONObject().put("result_returned", attempt.isSuccess).put("error_code", code)
                    .put("throwable_kind", when (rejected) { null -> "none"; is IllegalStateException -> "IllegalStateException"
                        is IllegalArgumentException -> "IllegalArgumentException"; else -> "other" })
                    .put("busy_after", workerBusy).put("wav_bytes", output.length().coerceAtMost(MobileTtsUserModelService.MAX_WAV_BYTES + 1L))
                    .put("transport", userWorker.diagnosticJson()))
                milestone("dynamic_graph_generate_outcome_recorded")
                check(rejected != null) { "TTS dynamic fixture unexpectedly returned success" }
                check(code == "mobile.speech.voices.user_worker_failed") { "TTS dynamic fixture rejection=$code busy=$workerBusy" }
                check(!workerBusy) { "TTS dynamic fixture physical exit not confirmed" }
                check(state().toString() == canonical)
                milestone("dynamic_graph_failure_and_physical_exit_verified")
                output.delete()
            } finally { if (!userWorker.busy) library.discard(prepared) }
            report.put("tts_voice_native_fixture", JSONObject().put("bundled_asset_copy_only", true)
                .put("loaded_speakers", imported.getInt("num_speakers")).put("sample_rate", 8000)
                .put("old_default_preserved", true).put("import_retains_selection", true).put("cold_selection_retained", true)
                .put("sentinel_used_imported_model", true).put("explicit_speaker_used_original_bundle", true)
                .put("cancel_scope_cas_cleanup_rejected_without_publication", true)
                .put("load_rejection_not_published", true).put("dynamic_graph_failure_worker_exit_confirmed", true)
                .put("dynamic_graph_fixture_staged_never_published", true).put("main_process_survived", true)
                .put("jni_callback_concrete_abi_and_limit_verified", true)
                .put("silent_wav_generation", true).put("playback_or_recording", false).put("user_identity_or_model", false))
            verifyUiFixture(activity, instrumentation, report)
        } finally {
            port.close()
            instrumentation.waitForIdleSync()
        }
    }

    private fun faultGraph(invalidOperator: Boolean): ByteArray {
        fun varint(value: Long): ByteArray {
            var remaining = value
            val output = ByteArrayOutputStream()
            while (remaining > 127L) { output.write((remaining.toInt() and 127) or 128); remaining = remaining ushr 7 }
            output.write(remaining.toInt()); return output.toByteArray()
        }
        fun scalar(number: Int, value: Long) = varint(number.toLong() shl 3) + varint(value)
        fun bytes(number: Int, value: ByteArray) = varint((number.toLong() shl 3) or 2L) + varint(value.size.toLong()) + value
        fun string(number: Int, value: String) = bytes(number, value.toByteArray(Charsets.UTF_8))
        fun info(name: String, type: Long, dimensions: List<Any>): ByteArray {
            val shape = dimensions.fold(ByteArray(0)) { result, dimension ->
                result + bytes(1, if (dimension is String) string(2, dimension) else scalar(1, (dimension as Number).toLong()))
            }
            return string(1, name) + bytes(2, bytes(1, scalar(1, type) + bytes(2, shape)))
        }
        fun attribute(name: String, value: Long) = string(1, name) + scalar(3, value) + scalar(20, 2L)
        fun node(inputs: List<String>, output: String, operator: String, attr: ByteArray = ByteArray(0)) =
            inputs.fold(ByteArray(0)) { result, input -> result + string(1, input) } + string(2, output) + string(4, operator) +
                if (attr.isEmpty()) ByteArray(0) else bytes(5, attr)
        val constant = scalar(1, 1L) + scalar(2, 7L) + string(8, "one") +
            bytes(9, ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN).putLong(1L).array())
        var graph = bytes(1, node(listOf("x"), "float_tokens", if (invalidOperator) "UnsupportedBuiltinOperator" else "Cast", attribute("to", 1L))) +
            bytes(1, node(listOf("one", "x_length", "x_length"), "target_shape", "Concat", attribute("axis", 0L))) +
            bytes(1, node(listOf("float_tokens", "target_shape"), "y", "Reshape")) + bytes(5, constant)
        for ((name, type, dims) in listOf(Triple("x", 7L, listOf("N", "L")), Triple("x_length", 7L, listOf("N")),
            Triple("noise_scale", 1L, listOf(1)), Triple("length_scale", 1L, listOf(1)), Triple("noise_scale_w", 1L, listOf(1)),
            Triple("sid", 7L, listOf(1)))) graph += bytes(11, info(name, type, dims))
        graph += bytes(12, info("y", 1L, listOf("N", 1, "L")))
        var model = scalar(1, 8L) + bytes(7, graph) + bytes(8, scalar(2, 13L))
        for ((key, value) in mapOf("model_type" to "vits", "language" to "Chinese", "comment" to "maintenance-native-fault-fixture",
            "n_speakers" to "174", "sample_rate" to "8000", "add_blank" to "0")) model += bytes(14, string(1, key) + string(2, value))
        return model
    }

    private fun verifyUiFixture(activity: Activity, instrumentation: Instrumentation, report: JSONObject) {
        fun main(block: () -> Unit) {
            val error = AtomicReference<Throwable?>()
            instrumentation.runOnMainSync { try { block() } catch (failure: Throwable) { error.set(failure) } }
            error.get()?.let { throw it }
        }
        fun snapshot(revision: Long = 0L) = JSONObject().put("revision", revision).put("profile", TtsVoicePackage.PROFILE)
            .put("selection_scope", "android_builtin_speech")
            .put("selected", JSONObject().put("model_id", TtsVoiceLibrary.BUILTIN).put("speaker_id", 66))
            .put("models", JSONArray().put(JSONObject().put("model_id", TtsVoiceLibrary.BUILTIN).put("builtin", true)
                .put("name", "test-only builtin projection").put("num_speakers", 174).put("default_speaker", 66)))
        var ui: TtsVoiceSettingsSection? = null
        fun dialogs(): List<AlertDialog> = TtsVoiceSettingsSection::class.java.getDeclaredField("dialogs")
            .apply { isAccessible = true }.get(checkNotNull(ui)).let { (it as Set<*>).map { row -> row as AlertDialog } }
        fun status(): String = (TtsVoiceSettingsSection::class.java.getDeclaredField("status").apply { isAccessible = true }
            .get(checkNotNull(ui)) as TextView).text.toString()
        var scope = "maintenance-test-only-ui-A"
        var canonical = snapshot()
        var reads = 0
        var completion: ((JSONObject?, String?) -> Unit)? = null
        fun create(profile: UiDisplayProfile = UiDisplayProfile.resolve(100)) {
            ui = TtsVoiceSettingsSection(activity, profile, { scope },
                { action, _, reply -> check(action == "status"); reads++; reply(JSONObject(canonical.toString()), null) },
                { revision, reply -> check(revision == canonical.getLong("revision")); completion = reply }, {})
            checkNotNull(ui).project(scope); checkNotNull(ui).setOwnerReady(true); checkNotNull(ui).setForeground(true)
        }
        fun beginImport() {
            main {
                checkNotNull(ui).findViewWithTag<View>("speech:tts-voice-import").performClick()
                dialogs().single().getButton(AlertDialog.BUTTON_POSITIVE).performClick()
            }
            instrumentation.waitForIdleSync()
            main { check(checkNotNull(ui).pending && completion != null && dialogs().isEmpty()) }
        }
        try {
            main {
                create()
                checkNotNull(ui).findViewWithTag<View>("speech:tts-voice-speaker").performClick()
                val dialog = dialogs().single()
                check(dialog.listView.count == 174)
                checkNotNull(ui).setForeground(false)
                check(dialogs().isEmpty() && !dialog.isShowing)
                checkNotNull(ui).setForeground(true)
            }
            beginImport()
            val before = reads
            main {
                checkNotNull(ui).setForeground(false); checkNotNull(ui).setForeground(true)
                check(checkNotNull(ui).pending && reads == before)
                canonical = snapshot(1L)
                checkNotNull(completion).invoke(JSONObject(canonical.toString()), null)
                check(!checkNotNull(ui).pending && reads == before + 1 && status() == activity.getString(R.string.ui_tts_voice_imported))
            }
            beginImport()
            main {
                checkNotNull(ui).setForeground(false)
                checkNotNull(completion).invoke(null, "mobile.speech.voices.package_invalid")
                check(!checkNotNull(ui).pending && dialogs().isEmpty())
                checkNotNull(ui).setForeground(true)
                check(status() == activity.getString(R.string.ui_tts_voice_package_invalid))
            }
            beginImport()
            main {
                checkNotNull(ui).setForeground(false); checkNotNull(ui).setForeground(true)
                checkNotNull(completion).invoke(null, "mobile.speech.voices.user_cancelled")
                check(!checkNotNull(ui).pending && status().isEmpty())
            }
            beginImport()
            main {
                val navigated = checkNotNull(completion)
                checkNotNull(ui).cancelImport(); checkNotNull(ui).setForeground(false)
                navigated.invoke(snapshot(99L), null)
                check(!checkNotNull(ui).pending && dialogs().isEmpty())
                checkNotNull(ui).setForeground(true)
                check(status().isEmpty())
            }
            beginImport()
            main {
                val old = checkNotNull(completion)
                scope = "maintenance-test-only-ui-B"; checkNotNull(ui).project(scope)
                old.invoke(snapshot(99L), null)
                check(status().isEmpty() && dialogs().isEmpty())
            }
            beginImport()
            main {
                val released = checkNotNull(completion)
                checkNotNull(ui).release()
                released.invoke(snapshot(99L), null)
                check(!checkNotNull(ui).pending && dialogs().isEmpty())
            }
            main {
                canonical = snapshot().apply { getJSONArray("models").getJSONObject(0).put("name",
                    "仅供布局验证的较长中文本地音色模型名称".repeat(3)) }
                for (percent in listOf(100, 150)) {
                    val profile = UiDisplayProfile.resolve(percent)
                    ui?.release(); create(profile)
                    val section = checkNotNull(ui)
                    for (widthDp in listOf(280, 360)) {
                        val width = (widthDp * activity.resources.displayMetrics.density + .5f).toInt()
                        section.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
                        section.layout(0, 0, width, section.measuredHeight)
                        val target = (profile.touchTarget * activity.resources.displayMetrics.density + .5f).toInt()
                        for (tag in listOf("speech:tts-voice-model", "speech:tts-voice-speaker", "speech:tts-voice-import",
                            "speech:tts-voice-remove", "speech:tts-voice-refresh")) {
                            val control = section.findViewWithTag<View>(tag)
                            check(control.measuredWidth >= target && control.measuredHeight >= target && control.measuredWidth <= width)
                            if (control is TextView) {
                                check(control.letterSpacing == 0f && control.maxLines > 1)
                                val layout = checkNotNull(control.layout)
                                for (line in 0 until layout.lineCount) check(layout.getEllipsisCount(line) == 0 &&
                                    layout.getLineMax(line) <= control.width - control.compoundPaddingLeft - control.compoundPaddingRight + 1f)
                            }
                        }
                    }
                }
            }
            report.put("tts_voice_ui_fixture", JSONObject().put("actual_section_view", true).put("literal_transport_only", true)
                .put("speaker_choices", 174).put("foreground_dialogs_dismissed", true)
                .put("saf_pause_resume_success_failure_cancel_canonical_refresh", true)
                .put("route_departure_cancels_ticket_late_completion", true)
                .put("long_name_layout_280_360dp_profiles_100_150", true).put("touch_targets_and_unclipped_text", true)
                .put("old_identity_and_released_callbacks_rejected", true).put("user_identity_or_model", false))
        } finally { main { ui?.release() } }
    }
}
