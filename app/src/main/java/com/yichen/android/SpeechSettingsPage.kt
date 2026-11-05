package com.yichen.android

import android.content.Context
import android.app.AlertDialog
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView
import android.widget.RadioButton
import android.widget.RadioGroup
import org.json.JSONObject

/** A projection of Beichen speech preferences, never a second speech owner. */
internal class SpeechSettingsPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
    private val openModels: () -> Unit,
    private val wakeState: () -> Pair<Boolean, String> = { false to "stopped" },
    private val wakeWord: () -> String? = { null },
    private val changeWake: (Boolean, String, (String?) -> Unit) -> Unit = { _, _, reply -> reply("mobile.wake.owner_unavailable") },
    private val invokeChannels: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit = { _, _, reply -> reply(null, "channels_unavailable") },
    private val onChannelsSaved: () -> Unit = {},
    private val invokeTtsVoices: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit = { _, _, reply -> reply(null, "mobile.speech.voices.owner_unavailable") },
    private val chooseTtsVoicePackage: (Long, (JSONObject?, String?) -> Unit) -> Unit = { _, reply -> reply(null, "mobile.speech.voices.owner_unavailable") },
    private val wakeAudioBinding: () -> MobileWakeAudioBinding? = { null },
    private val chooseWakeAudio: ((String?, Int?) -> Unit) -> Unit = { reply -> reply(null, R.string.ui_wake_audio_unavailable) },
) : LinearLayout(context) {
    private var scope: String? = null
    private var epoch = 0L
    private var foreground = false
    private var loaded = false
    private var pending = false
    private var rendering = false
    private var released = false
    private var restoredDraft: JSONObject? = null
    private var wordBaseline: String? = null
    private var wordDirty = false
    private val status = text("", 13)
    private var catalog: JSONObject? = null
    private var channelPending = false
    private var builtinModels: JSONObject? = null
    private val speechModels = text("", 13)
    private val channelStatus = text("", 13)
    private val sttModel = modelButton("stt", "语音识别模型")
    private val ttsModel = modelButton("tts", "语音合成模型")
    private val tts = option(R.string.ui_speech_tts_output, "tts_enabled")
    private val autoplay = option(R.string.ui_speech_auto_play, "auto_play_replies")
    private val together = option(R.string.ui_speech_with_text, "include_text_with_voice")
    private val controls = listOf(tts, autoplay, together)
    private val ttsVoices = TtsVoiceSettingsSection(context, profile, currentScope, invokeTtsVoices, chooseTtsVoicePackage) { enable() }
    private var wakeLoaded = false
    private var wakePending = false
    private var wakeOwnerReady = false
    private val wake = option(R.string.ui_wake_title, "wake_enabled")
    private val wakeStatus = text("", 13)
    private val wakeName = text("", 13)
    private var wakeAudioScope: MobileWakeAudioBinding? = null
    private var wakeAudioAvailable = false
    private var wakeAudioPending = false
    private data class WakeAudioImportTicket(val pageGeneration: Long, val scope: String, val binding: MobileWakeAudioBinding)
    private var wakeAudioPageGeneration = 0L
    private var wakeAudioImportTicket: WakeAudioImportTicket? = null
    private var wakeAudioCompletionNotice: Int? = null
    private var wakeAudioRendering = false
    private var wakeAudioDialog: AlertDialog? = null
    private val wakeAudioChoices = RadioGroup(context).apply { orientation = VERTICAL; tag = "speech:wake_audio" }
    private val wakeAudioStatus = text("", 13)
    private var wakeSilenceState: WakeCapturePreferences.Snapshot? = null
    private var wakeSilenceScope: MobileWakeAudioBinding? = null
    private var wakeSilenceDirty = false
    private val wakeSilenceStatus = text("", 13)
    private val wakeSilenceInput = EditText(context).apply {
        tag = "speech:wake_silence_seconds"
        inputType = android.text.InputType.TYPE_CLASS_NUMBER or android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL
        SettingsLayout.input(this, profile)
        setTextColor(Palette.ink)
        isSingleLine = true
        isSaveEnabled = false
        minimumHeight = dp(profile.touchTarget)
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
    }
    private val saveWakeSilence = ImageButton(context).apply {
        setImageResource(R.drawable.ic_ui_check)
        imageTintList = android.content.res.ColorStateList.valueOf(Palette.accent)
        contentDescription = context.getString(R.string.ui_wake_silence_save)
        tooltipText = contentDescription
        background = null
        SettingsLayout.icon(this, profile, UiSemantics.CommandRole.SECONDARY)
        tag = "speech:wake_silence_save"
        layoutParams = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
        setOnClickListener { saveWakeSilence() }
    }
    private val addWakeAudio = Button(context).apply {
        setText(R.string.ui_wake_audio_add)
        SettingsLayout.command(this, profile, R.drawable.ic_ui_volume)
        tag = "speech:wake_audio_add"
        setOnClickListener { addWakeAudio() }
    }
    private val removeWakeAudio = ImageButton(context).apply {
        setImageResource(R.drawable.ic_ui_trash)
        imageTintList = android.content.res.ColorStateList.valueOf(Palette.accent)
        contentDescription = context.getString(R.string.ui_wake_audio_remove)
        tooltipText = contentDescription
        background = null
        SettingsLayout.icon(this, profile, UiSemantics.CommandRole.DANGER)
        tag = "speech:wake_audio_remove"
        layoutParams = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
        setOnClickListener { removeWakeAudio() }
    }
    private val wakeWordInput = EditText(context).apply {
        tag = "speech:wake_word"
        setHint(R.string.ui_wake_follow_name)
        SettingsLayout.input(this, profile)
        setTextColor(Palette.ink)
        setHintTextColor(Palette.muted)
        isSingleLine = true
        isSaveEnabled = false
        minimumHeight = dp(profile.touchTarget)
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        filters = arrayOf(android.text.InputFilter.LengthFilter(12))
    }
    private val saveWord = Button(context).apply {
        text = context.getString(R.string.ui_wake_save_word)
        SettingsLayout.command(this, profile, R.drawable.ic_ui_check, UiSemantics.CommandRole.PRIMARY)
        tag = "speech:wake_save"
        setOnClickListener { changeWake(false) }
    }
    private val retrySpeech = retry("speech:retry", R.string.ui_speech_retry_settings) { load() }
    private val retryWake = retry("speech:wake_retry", R.string.ui_wake_retry_settings) { loadWake() }
    private val models = Button(context).apply {
        text = context.getString(R.string.ui_speech_channel_models)
        SettingsLayout.command(this, profile, R.drawable.ic_ui_settings, UiSemantics.CommandRole.SECONDARY)
        tag = "speech:models"
        setOnClickListener { if (!pending && !wakePending && !released) openModels() }
    }

    init {
        orientation = VERTICAL
        tag = "speech:settings"
        addView(UiSemantics.section(text("语音模型", 16), profile))
        addView(speechModels)
        addView(sttModel)
        addView(ttsModel)
        addView(channelStatus)
        addView(ttsVoices)
        addView(text(context.getString(R.string.ui_speech_reply_heading), 16).apply {
            setTextColor(Palette.ink)
            setPadding(0, dp(8), 0, dp(12))
        })
        controls.forEach { control ->
            addView(control, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            control.setOnCheckedChangeListener { _, _ -> if (!rendering) save() }
        }
        addView(status, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        addView(retrySpeech)
        addView(wake, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            topMargin = dp(profile.spacing(20))
        })
        addView(wakeStatus)
        addView(text("唤醒提示音", 13))
        addView(wakeAudioChoices)
        addView(SettingsActionRow(context, profile).apply {
            addView(addWakeAudio, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(removeWakeAudio)
        })
        addView(wakeAudioStatus)
        addView(text(context.getString(R.string.ui_wake_silence_label), 13))
        addView(SettingsActionRow(context, profile).apply {
            addView(wakeSilenceInput, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(saveWakeSilence)
        })
        addView(wakeSilenceStatus)
        addView(text(context.getString(R.string.ui_wake_capture_resource_note), 13))
        wakeSilenceInput.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun afterTextChanged(s: Editable?) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                if (!wakeAudioRendering) wakeSilenceDirty = true
            }
        })
        addView(retryWake)
        addView(wakeName)
        addView(wakeWordInput, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        addView(saveWord, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        wake.setOnCheckedChangeListener { _, enabled -> if (!rendering) changeWake(enabled) }
        wakeWordInput.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun afterTextChanged(s: Editable?) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                if (!rendering) wordDirty = s.toString() != wordBaseline
            }
        })
        addView(models, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            topMargin = dp(profile.spacing(16))
        })
        enable()
    }

    fun captureDraft(): JSONObject? = restoredDraft?.let { JSONObject(it.toString()) } ?: if (wordDirty)
        JSONObject().put("custom_word", wakeWordInput.text.toString()).put("baseline", wordBaseline ?: JSONObject.NULL) else null

    fun restoreDraft(value: JSONObject) {
        if (released) return
        require(value.opt("custom_word") is String && value.getString("custom_word").length <= 12 &&
            (value.isNull("baseline") || value.opt("baseline") is String))
        restoredDraft = JSONObject(value.toString())
        if (scope != null) consumeDraft()
    }

    private fun consumeDraft() {
        val retained = restoredDraft ?: return
        wordBaseline = retained.opt("baseline") as? String
        rendering = true
        wakeWordInput.setText(retained.getString("custom_word"))
        rendering = false
        wordDirty = true
        restoredDraft = null
    }

    fun project(value: String?) {
        if (released || scope == value) return
        val firstBind = scope == null
        if (!firstBind) restoredDraft = null
        scope = value
        ttsVoices.project(value)
        epoch++
        cancelWakeAudioImport()
        loaded = false
        pending = false
        wakeLoaded = false
        wakePending = false
        wakeOwnerReady = false
        wakeAudioScope = null
        wakeAudioDialog?.dismiss(); wakeAudioDialog = null
        wakeAudioAvailable = false
        wakeAudioPending = false
        wakeAudioChoices.removeAllViews()
        wakeAudioStatus.text = ""
        wakeSilenceScope = null; wakeSilenceState = null; wakeSilenceDirty = false
        wakeAudioRendering = true; wakeSilenceInput.setText(""); wakeAudioRendering = false
        wakeSilenceStatus.text = ""
        catalog = null
        channelPending = false
        builtinModels = null
        speechModels.text = ""
        channelStatus.text = ""
        rendering = true
        controls.forEach { it.isChecked = false }
        wake.isChecked = false
        wordBaseline = null
        wordDirty = false
        wakeWordInput.setText("")
        rendering = false
        if (firstBind && value != null) consumeDraft()
        status.text = ""
        if (foreground) refreshWakeAudio()
        enable()
        if (foreground && value != null) load()
    }

    fun setForeground(value: Boolean) {
        if (released || foreground == value) return
        foreground = value
        if (!value) { wakeAudioDialog?.dismiss(); wakeAudioDialog = null }
        ttsVoices.setForeground(value)
        wakeAudioPending = wakeAudioImportTicket != null
        if (value) { refreshWakeAudio(); showWakeAudioImportNotice() }
        if (!value) { epoch++; pending = false; loaded = false; wakeLoaded = false; wakePending = false; channelPending = false; catalog = null } else if (!loaded) load()
        enable()
    }

    fun cancelTtsVoiceImport() { ttsVoices.cancelImport() }

    fun release() {
        setForeground(false); epoch++; released = true; scope = null; loaded = false; wakeLoaded = false
        cancelWakeAudioImport()
        restoredDraft = null; wordBaseline = null; wordDirty = false
        ttsVoices.release()
        wakeAudioScope = null; wakeAudioAvailable = false; wakeAudioPending = false
        wakeAudioChoices.removeAllViews(); wakeAudioStatus.text = ""
        wakeSilenceScope = null; wakeSilenceState = null; wakeSilenceDirty = false
        wakeAudioRendering = true; wakeSilenceInput.text?.clear(); wakeAudioRendering = false
        wakeSilenceStatus.text = ""
        rendering = true; wakeWordInput.text?.clear(); rendering = false
        enable()
    }

    fun refreshNativeWake() {
        if (released) return
        if (foreground && wakeAudioScope != wakeAudioBinding()) refreshWakeAudio()
        val (enabled, phase) = wakeState()
        rendering = true
        wake.isChecked = enabled
        rendering = false
        if (enabled) wakeWord()?.let { wakeName.text = context.getString(R.string.ui_wake_current_word, it) }
        if (!wakePending) wakeStatus.setText(when {
            phase.startsWith("mobile.wake.prompt") -> R.string.ui_wake_audio_play_failed
            phase == "mobile.speech.wake_capture_resource_limit" -> R.string.ui_wake_capture_resource_failed
            else -> when (phase) {
            "starting" -> R.string.ui_wake_starting
            "listening" -> R.string.background_wake_listening
            "acknowledging", "arming_capture" -> R.string.background_wake_acknowledging
            "capturing" -> R.string.background_wake_capturing
            "transcribing" -> R.string.background_wake_transcribing
            "awaiting_response" -> R.string.background_wake_awaiting_response
            "paused" -> R.string.background_wake_paused
            "stopped" -> R.string.ui_wake_off
            else -> R.string.ui_wake_failed
            }
        })
        enable()
    }

    private fun refreshWakeAudio() {
        val binding = wakeAudioBinding()
        if (wakeAudioImportTicket?.binding?.let { it != binding } == true) cancelWakeAudioImport()
        wakeAudioScope = binding
        wakeAudioAvailable = false
        wakeAudioRendering = true
        wakeAudioChoices.removeAllViews()
        try {
            val binding = wakeAudioScope
            val snapshot = binding?.let { MobileWakeAudioLibrary(context, it).snapshot() }
            val selected = snapshot?.selected ?: WakeAudioLibrary.presetId(MobileWakePrompt.selection(context))
            val rows = MobileWakePrompt.labels.mapIndexed { index, label -> WakeAudioLibrary.presetId(index) to label } +
                snapshot?.entries.orEmpty().map { it.id to it.label }
            rows.forEach { (key, label) -> wakeAudioChoices.addView(RadioButton(context).apply {
                id = View.generateViewId()
                tag = "speech:wake_audio:$key"
                text = label
                SettingsLayout.text(this, profile, 16)
                setTextColor(Palette.ink)
                minimumHeight = dp(profile.touchTarget)
                isSaveEnabled = false
                isChecked = key == selected
                setOnCheckedChangeListener { _, checked -> if (checked && !wakeAudioRendering) selectWakeAudio(key) }
            }, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)) }
            wakeAudioAvailable = binding != null && scope != null && scope == currentScope()
            removeWakeAudio.visibility = if (snapshot?.entries.isNullOrEmpty()) View.GONE else View.VISIBLE
            wakeAudioStatus.setText(if (wakeAudioAvailable) R.string.ui_wake_audio_ready else R.string.ui_wake_audio_unavailable)
        } catch (_: Exception) { wakeAudioStatus.setText(R.string.ui_wake_audio_catalog_failed) }
        finally { wakeAudioRendering = false }
        refreshWakeSilence()
    }

    private fun refreshWakeSilence() {
        val binding = wakeAudioScope
        val changed = binding != wakeSilenceScope
        wakeSilenceScope = binding
        wakeSilenceState = null
        if (changed) {
            wakeSilenceDirty = false
            wakeAudioRendering = true; wakeSilenceInput.setText(""); wakeAudioRendering = false
        }
        if (binding == null) { wakeSilenceStatus.setText(R.string.ui_wake_audio_unavailable); return }
        try {
            val state = MobileWakeCapturePreferences(context, binding).snapshot()
            wakeSilenceState = state
            if (!wakeSilenceDirty) {
                wakeAudioRendering = true
                wakeSilenceInput.setText(state.silenceSeconds.toString())
                wakeAudioRendering = false
            }
            wakeSilenceStatus.text = ""
        } catch (_: Exception) { wakeSilenceStatus.setText(R.string.ui_wake_silence_record_failed) }
    }

    private fun saveWakeSilence() {
        val binding = wakeSilenceScope ?: return
        val state = wakeSilenceState ?: return
        val generation = epoch
        if (!wakeAudioCurrent(binding, generation)) return
        val seconds = wakeSilenceInput.text.toString().trim().toDoubleOrNull()
        if (seconds == null || !seconds.isFinite() || seconds !in WakeSilenceMonitor.MIN_SECONDS..WakeSilenceMonitor.MAX_SECONDS) {
            wakeSilenceStatus.setText(R.string.ui_wake_silence_invalid); return
        }
        try {
            wakeSilenceState = MobileWakeCapturePreferences(context, binding).save(seconds, state.revision) {
                wakeAudioCurrent(binding, generation)
            }
            wakeSilenceDirty = false
            wakeSilenceStatus.setText(R.string.ui_wake_silence_saved)
        } catch (_: Exception) {
            // Keep the exact edited text; reread revision, never auto-repeat an unknown write.
            refreshWakeSilence()
            wakeSilenceStatus.setText(R.string.ui_wake_silence_record_failed)
        }
        enable()
    }

    private fun wakeAudioCurrent(binding: MobileWakeAudioBinding, generation: Long) = !released && foreground &&
        generation == epoch && scope != null && scope == currentScope() && wakeAudioBinding() == binding

    private fun selectWakeAudio(key: String) {
        val binding = wakeAudioScope ?: return
        val generation = epoch
        if (!wakeAudioAvailable || wakeAudioPending || !wakeAudioCurrent(binding, generation)) return
        val failure = runCatching { MobileWakeAudioLibrary(context, binding).select(key) { wakeAudioCurrent(binding, generation) } }.isFailure
        refreshWakeAudio()
        if (failure) wakeAudioStatus.setText(R.string.ui_wake_audio_catalog_failed)
        enable()
    }

    private fun addWakeAudio() {
        val binding = wakeAudioScope ?: return
        val generation = epoch
        if (!wakeAudioAvailable || wakeAudioPending || !wakeAudioCurrent(binding, generation)) return
        val ticket = WakeAudioImportTicket(wakeAudioPageGeneration, checkNotNull(scope), binding)
        wakeAudioImportTicket = ticket
        wakeAudioCompletionNotice = null
        wakeAudioPending = true
        wakeAudioStatus.setText(R.string.ui_wake_audio_importing)
        enable()
        try {
            chooseWakeAudio wakeAudioReply@ { value, error ->
                // SAF stops the Activity; only a different page/identity invalidates its explicit import.
                if (!wakeAudioImportCurrent(ticket)) return@wakeAudioReply
                wakeAudioImportTicket = null
                wakeAudioPending = false
                wakeAudioCompletionNotice = error ?: if (value != null) R.string.ui_wake_audio_imported else null
                if (foreground) { refreshWakeAudio(); showWakeAudioImportNotice() }
                enable()
            }
        } catch (_: Exception) {
            if (wakeAudioImportCurrent(ticket)) {
                wakeAudioImportTicket = null
                wakeAudioPending = false
                wakeAudioCompletionNotice = R.string.ui_wake_audio_import_failed
                if (foreground) showWakeAudioImportNotice()
                enable()
            }
        }
    }

    private fun wakeAudioImportCurrent(ticket: WakeAudioImportTicket) = !released &&
        wakeAudioImportTicket === ticket && wakeAudioPageGeneration == ticket.pageGeneration &&
        scope == ticket.scope && currentScope() == ticket.scope && wakeAudioBinding() == ticket.binding

    private fun showWakeAudioImportNotice() {
        if (wakeAudioImportTicket != null) wakeAudioStatus.setText(R.string.ui_wake_audio_importing)
        else wakeAudioCompletionNotice?.let {
            if (it != R.string.ui_wake_audio_imported || wakeAudioAvailable) wakeAudioStatus.setText(it)
            wakeAudioCompletionNotice = null
        }
    }

    fun cancelWakeAudioImport() {
        wakeAudioPageGeneration++
        wakeAudioImportTicket = null
        wakeAudioCompletionNotice = null
        wakeAudioPending = false
    }

    private fun removeWakeAudio() {
        val binding = wakeAudioScope ?: return
        val generation = epoch
        if (!wakeAudioAvailable || wakeAudioPending || !wakeAudioCurrent(binding, generation)) return
        val entries = try { MobileWakeAudioLibrary(context, binding).snapshot().entries }
            catch (_: Exception) { wakeAudioStatus.setText(R.string.ui_wake_audio_catalog_failed); return }
        showWakeAudioDialog(AlertDialog.Builder(context).setTitle(R.string.ui_wake_audio_remove)
            .setItems(entries.map { it.label }.toTypedArray()) { _, index ->
                if (!wakeAudioCurrent(binding, generation)) return@setItems
                val entry = entries[index]
                showWakeAudioDialog(AlertDialog.Builder(context).setTitle(R.string.ui_wake_audio_remove)
                    .setMessage(context.getString(R.string.ui_wake_audio_remove_confirm, entry.label))
                    .setNegativeButton(android.R.string.cancel, null)
                    .setPositiveButton(R.string.ui_wake_audio_remove) { _, _ ->
                        if (!wakeAudioCurrent(binding, generation)) return@setPositiveButton
                        val failure = runCatching { MobileWakeAudioLibrary(context, binding).remove(entry.id) {
                            wakeAudioCurrent(binding, generation)
                        } }.isFailure
                        refreshWakeAudio()
                        if (failure) wakeAudioStatus.setText(R.string.ui_wake_audio_catalog_failed)
                        enable()
                    }.create())
            }.setNegativeButton(android.R.string.cancel, null).create())
    }

    private fun showWakeAudioDialog(dialog: AlertDialog) {
        wakeAudioDialog?.dismiss()
        wakeAudioDialog = dialog
        dialog.setOnDismissListener { if (wakeAudioDialog === dialog) wakeAudioDialog = null }
        dialog.show()
        SettingsLayout.dialog(dialog, profile)
    }

    private fun loadWake() {
        val captured = scope ?: return
        if (!foreground || wakePending || currentScope() != captured) return
        val generation = epoch
        wakePending = true
        enable()
        wakeStatus.setText(R.string.ui_b_loading)
        invoke("wake.status", JSONObject()) { result, error ->
            if (generation != epoch || !foreground || scope != captured || currentScope() != captured) return@invoke
            wakePending = false
            val preferences = result?.optJSONObject("preferences")
            if (error != null || result == null || result.has("_host_error") || preferences == null || preferences.opt("enabled") !is Boolean ||
                preferences.opt("custom_word") !is String || result.opt("owner_ready") !is Boolean) {
                wakeLoaded = false
                wakeStatus.setText(R.string.ui_wake_failed)
            } else {
                wakeLoaded = true
                wakeOwnerReady = result.getBoolean("owner_ready")
                val canonical = preferences.getString("custom_word")
                if (!wordDirty || wakeWordInput.text.toString() == canonical) {
                    rendering = true; wakeWordInput.setText(canonical); rendering = false
                    wordDirty = false
                }
                wordBaseline = canonical
                wakeName.text = context.getString(R.string.ui_wake_current_word, result.optString("effective_word"))
                refreshNativeWake()
            }
            enable()
        }
    }

    private fun changeWake(enabled: Boolean) {
        val captured = scope ?: return
        if (!foreground || !wakeLoaded || wakePending || pending || currentScope() != captured) {
            refreshNativeWake(); return
        }
        val generation = epoch
        wakePending = true
        enable()
        wakeStatus.setText(R.string.ui_speech_saving)
        changeWake(enabled, wakeWordInput.text.toString()) wakeReply@ { error ->
            if (generation != epoch || !foreground || scope != captured || currentScope() != captured) return@wakeReply
            wakePending = false
            if (error != null) {
                refreshNativeWake()
                wakeStatus.setText(when {
                    error.contains("mandarin_word") || error.contains("keyword_oov") || error.contains("keyword_invalid") -> R.string.ui_wake_word_unsupported
                    error.contains("permission") || error.contains("notification") -> R.string.ui_wake_permission_required
                    error.contains("owner_unavailable") -> R.string.ui_wake_owner_unavailable
                    error.contains("user_cancelled") -> R.string.ui_wake_off
                    else -> R.string.ui_wake_failed
                })
            } else {
                wordDirty = false
                loadWake()
            }
            enable()
        }
    }

    private fun load() {
        request("status", JSONObject())
        channelRequest("catalog.snapshot", JSONObject())
    }

    private fun modelButton(role: String, title: String) = Button(context).apply {
        text = title
        SettingsLayout.command(this, profile, R.drawable.ic_ui_volume)
        tag = "speech:role:$role"
        setOnClickListener { chooseModel(role, title) }
    }

    private fun chooseModel(role: String, title: String) {
        try { showModelChoices(role, title) } catch (_: Exception) {
            catalog = null
            channelStatus.text = "模型配置回执无效，请重新读取"
            enable()
        }
    }

    private fun showModelChoices(role: String, title: String) {
        val state = catalog ?: return
        if (channelPending || pending || wakePending || !foreground || released) return
        val labels = mutableListOf("不使用")
        val choices = mutableListOf<Pair<String, String>?>(null)
        val required = if (role == "stt") "speech_to_text" else "text_to_speech"
        for (key in listOf("builtin_speech_channels", "channels")) {
            val rows = state.optJSONArray(key) ?: continue
            for (i in 0 until rows.length()) {
                val row = rows.getJSONObject(i)
                val channel = row.getJSONObject("channel")
                val models = channel.getJSONArray("models")
                for (j in 0 until models.length()) {
                    val model = models.getJSONObject(j)
                    val operations = model.getJSONArray("operations")
                    if ((0 until operations.length()).none { operations.getString(it) == required }) continue
                    val id = channel.getString("channel_id")
                    val modelId = model.getString("model_id")
                    labels.add(if (id == "android_builtin_speech") "内置 · ${if (role == "stt") "SenseVoice 语音识别" else "VITS 语音合成"}" else "$id / $modelId")
                    choices.add(id to modelId)
                }
            }
        }
        val capturedScope = scope
        val generation = epoch
        AlertDialog.Builder(context).setTitle(title).setItems(labels.toTypedArray()) { _, index ->
            if (generation != epoch || scope != capturedScope || !foreground || channelPending ||
                currentScope() != capturedScope) return@setItems
            val choice = choices[index]
            channelRequest("model.bind", JSONObject().put("owner", "beichen").put("role", role)
                .put("channel_id", choice?.first ?: JSONObject.NULL).put("model_id", choice?.second ?: JSONObject.NULL)
                .put("expected_revision", state.getLong("catalog_revision")))
        }.setNegativeButton("取消", null).show()
    }

    private fun channelRequest(operation: String, payload: JSONObject, failureNotice: String? = null) {
        val captured = scope ?: return
        if (!foreground || channelPending || currentScope() != captured) return
        val generation = epoch
        channelPending = true
        channelStatus.text = if (operation == "catalog.snapshot") "读取模型配置…" else "保存模型配置…"
        enable()
        invokeChannels(operation, payload) channelReply@ { result, error ->
            if (generation != epoch || !foreground || scope != captured || currentScope() != captured) return@channelReply
            channelPending = false
            val failure = error ?: result?.optJSONObject("_host_error")?.optString("code")
            if (failure != null || result == null) {
                val message = if (result?.optJSONObject("_host_error")?.optBoolean("outcome_unknown") == true)
                    "模型配置保存结果尚未确认，请重新读取，勿重复提交"
                    else "模型配置未保存或无法读取：${failure ?: "invalid_response"}"
                channelStatus.text = message
                if (operation != "catalog.snapshot") channelRequest("catalog.snapshot", JSONObject(), failureNotice = message)
            } else try {
                if (operation == "catalog.snapshot") {
                    result.getJSONObject("bindings").getJSONObject("beichen")
                    result.getJSONObject("model_permissions").getBoolean("local_allowed")
                    result.getJSONObject("model_permissions").getBoolean("nonlocal_allowed")
                    result.getLong("catalog_revision")
                    val publication = ChannelConfigurationPublication.snapshot(MobileChannelOwner.BEICHEN, result)
                    catalog = result
                    channelStatus.text = failureNotice ?:
                        context.getString(publication.messageResource, publication.publicationError.orEmpty())
                    renderModels()
                } else {
                    val publication = ChannelConfigurationPublication.receipt(MobileChannelOwner.BEICHEN, result)
                    channelStatus.text = context.getString(publication.messageResource, publication.publicationError.orEmpty())
                    onChannelsSaved()
                    channelRequest("catalog.snapshot", JSONObject())
                    request("status", JSONObject())
                }
            } catch (_: Exception) {
                catalog = null
                channelStatus.text = "模型配置回执无效，请重新读取"
            }
            enable()
        }
    }

    private fun renderModels() {
        val state = catalog ?: return
        val bindings = state.getJSONObject("bindings").getJSONObject("beichen")
        fun label(role: String): String = bindings.optJSONObject(role)?.let {
            if (it.getString("channel_id") == "android_builtin_speech") "内置 ${if (role == "stt") "SenseVoice" else "VITS"}"
            else it.getString("channel_id") + " / " + it.getString("model_id")
        } ?: "未选择"
        sttModel.text = "语音识别：${label("stt")}"
        ttsModel.text = "语音合成：${label("tts")}"
        val assets = builtinModels?.optJSONObject("models")
        fun installed(id: String) = when (assets?.optJSONObject(id)?.opt("installed")) {
            true -> "已安装"; false -> "未安装"; else -> "待检查"
        }
        speechModels.text = "内置 SenseVoice：${installed("sensevoice_zh_int8")}\n内置 VITS：${installed("vits_aishell3_zh_int8")}\n" +
            (if (builtinModels?.optBoolean("runtime_available") == true) "语音引擎可用" else "语音引擎未就绪")
    }

    private fun save() {
        if (!loaded || pending || !foreground) return
        request("set_preferences", JSONObject().apply {
            controls.forEach { put(it.tag.toString().substringAfter("speech:"), it.isChecked) }
        })
    }

    private fun request(operation: String, payload: JSONObject) {
        val captured = scope ?: return
        if (!foreground || pending || currentScope() != captured) return
        val generation = epoch
        pending = true
        enable()
        status.setText(if (operation == "status") R.string.ui_b_loading else R.string.ui_speech_saving)
        invoke(operation, payload) { result, error ->
            if (generation != epoch || !foreground || scope != captured || currentScope() != captured) return@invoke
            pending = false
            val failure = error ?: result?.optJSONObject("_host_error")?.optString("code")
            val preferences = result?.optJSONObject("preferences")
            if (failure != null || preferences == null || controls.any {
                    preferences.opt(it.tag.toString().substringAfter("speech:")) !is Boolean }) {
                loaded = false
                status.setText(R.string.ui_speech_settings_failed)
            } else {
                rendering = true
                controls.forEach { it.isChecked = preferences.getBoolean(it.tag.toString().substringAfter("speech:")) }
                rendering = false
                loaded = true
                status.text = ""
                builtinModels = result?.optJSONObject("builtin_models")
                try { renderModels() } catch (_: Exception) { channelStatus.text = "模型配置回执无效" }
            }
            if (!wakeLoaded && !wakePending) loadWake()
            enable()
        }
    }

    private fun enable() {
        val ready = foreground && !released && !pending && !wakePending && !channelPending && scope != null && scope == currentScope()
        sttModel.isEnabled = ready && catalog != null
        ttsModel.isEnabled = ready && catalog != null
        controls.forEach { it.isEnabled = ready && loaded }
        retrySpeech.isEnabled = ready
        retryWake.isEnabled = ready
        models.isEnabled = foreground && !released && !pending && !wakePending
        val enabled = ready && wakeLoaded
        wake.isEnabled = enabled && (wakeOwnerReady || wakeState().first)
        wakeWordInput.isEnabled = enabled && !wakeState().first
        saveWord.isEnabled = wakeWordInput.isEnabled
        ttsVoices.setOwnerReady(ready)
        val audioReady = ready && wakeAudioAvailable && !wakeAudioPending && wakeAudioScope == wakeAudioBinding()
        for (index in 0 until wakeAudioChoices.childCount) wakeAudioChoices.getChildAt(index).isEnabled = audioReady
        addWakeAudio.isEnabled = audioReady
        removeWakeAudio.isEnabled = audioReady
        wakeSilenceInput.isEnabled = ready && wakeSilenceState != null && wakeSilenceScope == wakeAudioBinding()
        saveWakeSilence.isEnabled = wakeSilenceInput.isEnabled
    }

    private fun retry(key: String, label: Int, action: () -> Unit) = ImageButton(context).apply {
        tag = key
        contentDescription = context.getString(label)
        tooltipText = contentDescription
        setImageResource(android.R.drawable.ic_popup_sync)
        imageTintList = android.content.res.ColorStateList.valueOf(Palette.accent)
        background = null
        SettingsLayout.icon(this, profile)
        layoutParams = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
        setOnClickListener { if (isEnabled) action() }
    }

    @Suppress("DEPRECATION")
    private fun option(label: Int, key: String) = Switch(context).apply {
        text = context.getString(label)
        SettingsLayout.text(this, profile, 16)
        setTextColor(Palette.ink)
        gravity = Gravity.CENTER_VERTICAL
        minimumHeight = dp(profile.touchTarget)
        setPadding(0, dp(profile.spacing(8)), 0, dp(profile.spacing(8)))
        tag = "speech:$key"
        isSaveEnabled = false
    }

    private fun text(value: String, size: Int) = TextView(context).apply {
        text = value
        SettingsLayout.text(this, profile, size)
        setTextColor(if (size < 16) UiSemantics.Tone.NEUTRAL.ink else Palette.ink)
        setPadding(0, dp(profile.spacing(8)), 0, dp(profile.spacing(8)))
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}
