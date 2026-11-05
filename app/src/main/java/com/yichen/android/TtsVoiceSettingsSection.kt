package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject

internal object TtsVoiceUiContract {
    data class Model(val id: String, val name: String, val speakers: Int, val defaultSpeaker: Int, val builtin: Boolean)
    data class Snapshot(val revision: Long, val selectedModel: String, val selectedSpeaker: Int, val models: List<Model>)
    fun snapshot(value: JSONObject): Snapshot {
        val revision = TtsVoicePackage.integer(value, "revision", 0L until Long.MAX_VALUE)
        require(value.opt("profile") == TtsVoicePackage.PROFILE && value.opt("selection_scope") == "android_builtin_speech")
        val rows = value.getJSONArray("models")
        require(rows.length() in 1..TtsVoiceLibrary.MAX_MODELS + 1)
        val models = (0 until rows.length()).map { index ->
            val row = rows.getJSONObject(index)
            require(row.opt("model_id") is String && row.opt("name") is String && row.opt("builtin") is Boolean)
            val id = row.getString("model_id")
            val builtin = row.getBoolean("builtin")
            require(TtsVoicePackage.label(row.getString("name")) &&
                (if (builtin) id == TtsVoiceLibrary.BUILTIN else id.matches(Regex("[0-9a-f]{32}"))))
            val speakers = TtsVoicePackage.integer(row, "num_speakers", 1L..1024L).toInt()
            if (builtin) require(speakers == TtsVoiceLibrary.BUILTIN_SPEAKERS)
            Model(id, row.getString("name"), speakers,
                TtsVoicePackage.integer(row, "default_speaker", 0L until speakers.toLong()).toInt(), builtin)
        }
        require(models.count { it.builtin } == 1 && models.map { it.id }.distinct().size == models.size)
        val selected = value.getJSONObject("selected")
        require(selected.keys().asSequence().toSet() == setOf("model_id", "speaker_id") && selected.opt("model_id") is String)
        val model = models.single { it.id == selected.getString("model_id") }
        return Snapshot(revision, model.id, TtsVoicePackage.integer(selected, "speaker_id", 0L until model.speakers.toLong()).toInt(), models)
    }
    fun select(state: Snapshot, model: Model, speaker: Int): JSONObject {
        require(model in state.models && speaker in 0 until model.speakers)
        return JSONObject().put("expected_revision", state.revision).put("model_id", model.id).put("speaker_id", speaker)
    }
    fun remove(state: Snapshot, model: Model): JSONObject {
        require(model in state.models && !model.builtin && model.id != state.selectedModel)
        return JSONObject().put("expected_revision", state.revision).put("model_id", model.id)
    }
}

/** A native-local library projection, separate from remote channel defaults and the running speech owner. */
internal class TtsVoiceSettingsSection(context: Context, private val profile: UiDisplayProfile,
    private val currentScope: () -> String?,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val choosePackage: (Long, (JSONObject?, String?) -> Unit) -> Unit,
    private val onStateChanged: () -> Unit) : LinearLayout(context) {
    private var scope: String? = null
    private var epoch = 0L
    private var scopeEpoch = 0L
    private var foreground = false
    private var released = false
    private var ownerReady = false
    private val dialogs = mutableSetOf<AlertDialog>()
    private var state: TtsVoiceUiContract.Snapshot? = null
    private data class ImportTicket(val scope: String, val scopeEpoch: Long)
    private var importTicket: ImportTicket? = null
    private var completionNotice: String? = null
    var pending = false
        private set
    private val summary = text("", 13)
    private val status = text("", 13)
    private val model = Button(context).apply {
        tag = "speech:tts-voice-model"
        SettingsLayout.command(this, profile, R.drawable.ic_ui_layers)
        isSaveEnabled = false
        setOnClickListener { chooseModel() }
    }
    private val speaker = Button(context).apply {
        tag = "speech:tts-voice-speaker"
        SettingsLayout.command(this, profile, R.drawable.ic_ui_volume)
        isSaveEnabled = false
        setOnClickListener { chooseSpeaker() }
    }
    private val add = icon("speech:tts-voice-import", R.string.ui_tts_voice_import, R.drawable.ic_ui_arrow_up) { importPackage() }
    private val remove = icon("speech:tts-voice-remove", R.string.ui_tts_voice_remove, R.drawable.ic_ui_trash) { removeModel() }
    private val refresh = icon("speech:tts-voice-refresh", R.string.ui_tts_voice_refresh, R.drawable.ic_ui_layers) { load() }

    init {
        orientation = VERTICAL
        tag = "speech:tts-voices"
        addView(SettingsActionRow(context, profile).apply {
            addView(text(context.getString(R.string.ui_tts_voice_heading), 16).apply { setTextColor(Palette.ink) },
                LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(add); addView(remove); addView(refresh)
        })
        addView(text(context.getString(R.string.ui_tts_voice_local_only), 13))
        addView(summary)
        addView(model, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        addView(speaker, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        addView(status)
        render()
    }

    fun project(value: String?) {
        if (released || scope == value) return
        dismissDialogs()
        scope = value; epoch++; scopeEpoch++; importTicket = null; pending = false; state = null; completionNotice = null
        status.text = ""
        render()
        if (foreground && value != null) load()
    }
    fun setForeground(value: Boolean) {
        if (released || foreground == value) return
        foreground = value
        if (!value) {
            dismissDialogs(); epoch++; pending = importTicket != null
            if (importTicket == null) state = null
            render()
        } else if (scope != null && importTicket == null) load()
    }
    fun release() {
        dismissDialogs()
        epoch++; scopeEpoch++; released = true; scope = null; foreground = false; state = null; pending = false
        importTicket = null; completionNotice = null
        render()
    }
    fun cancelImport() {
        if (released) return
        dismissDialogs()
        scopeEpoch++
        if (importTicket == null) return
        importTicket = null; pending = false; state = null; completionNotice = null
        status.text = ""
        render(); onStateChanged()
    }
    fun setOwnerReady(value: Boolean) { ownerReady = value; enable() }

    private fun current(captured: String?, generation: Long) = captured != null && !released && foreground &&
        epoch == generation && scope == captured && currentScope() == captured

    private fun load() { request("status", JSONObject()) }
    private fun request(operation: String, payload: JSONObject) {
        val captured = scope ?: return
        if (!current(captured, epoch) || pending) return
        val generation = epoch
        pending = true; enable(); onStateChanged()
        status.setText(if (operation == "status") R.string.ui_tts_voice_loading else R.string.ui_tts_voice_saving)
        invoke(operation, payload) { result, error ->
            if (!current(captured, generation)) return@invoke
            pending = false
            val failure = error ?: result?.optJSONObject("_host_error")?.optString("code")
            if (failure != null || result == null) {
                state = null
                status.text = failureNotice(failure ?: "invalid_response")
            } else try {
                state = TtsVoiceUiContract.snapshot(result)
                status.text = completionNotice ?: if (result.optBoolean("busy", false)) context.getString(R.string.ui_tts_voice_busy) else ""
                completionNotice = null
            } catch (_: Exception) {
                state = null; status.setText(R.string.ui_tts_voice_receipt_invalid)
            }
            render(); onStateChanged()
        }
    }

    private fun chooseModel() {
        val retained = state ?: return
        if (!model.isEnabled) return
        val generation = epoch; val captured = scope
        val labels = retained.models.map { context.getString(R.string.ui_tts_voice_model_item, it.name, it.speakers) }
        show(AlertDialog.Builder(context).setTitle(R.string.ui_tts_voice_model_title)
            .setSingleChoiceItems(labels.toTypedArray(), retained.models.indexOfFirst { it.id == retained.selectedModel }) { dialog, index ->
                if (current(captured, generation) && !pending && state == retained && ownerReady) {
                    val choice = retained.models[index]
                    request("select", TtsVoiceUiContract.select(retained, choice,
                        if (choice.id == retained.selectedModel) retained.selectedSpeaker else choice.defaultSpeaker))
                }
                dialog.dismiss()
            }.setNegativeButton(android.R.string.cancel, null))
    }

    private fun chooseSpeaker() {
        val retained = state ?: return
        if (!speaker.isEnabled) return
        val chosen = retained.models.single { it.id == retained.selectedModel }
        val generation = epoch; val captured = scope
        val labels = (0 until chosen.speakers).map { speakerLabel(it) }
        show(AlertDialog.Builder(context).setTitle(R.string.ui_tts_voice_speaker_title)
            .setSingleChoiceItems(labels.toTypedArray(), retained.selectedSpeaker) { dialog, index ->
                if (current(captured, generation) && !pending && state == retained && ownerReady)
                    request("select", TtsVoiceUiContract.select(retained, chosen, index))
                dialog.dismiss()
            }.setNegativeButton(android.R.string.cancel, null))
    }

    private fun removeModel() {
        val retained = state ?: return
        if (!remove.isEnabled) return
        val choices = retained.models.filter { !it.builtin && it.id != retained.selectedModel }
        val generation = epoch; val captured = scope
        show(AlertDialog.Builder(context).setTitle(R.string.ui_tts_voice_remove)
            .setItems(choices.map { it.name }.toTypedArray()) { _, index ->
                if (!current(captured, generation) || pending || state != retained || !ownerReady) return@setItems
                val chosen = choices[index]
                show(AlertDialog.Builder(context).setTitle(R.string.ui_tts_voice_remove)
                    .setMessage(context.getString(R.string.ui_tts_voice_remove_confirm, chosen.name))
                    .setNegativeButton(android.R.string.cancel, null)
                    .setPositiveButton(R.string.ui_tts_voice_remove) { _, _ ->
                        if (current(captured, generation) && !pending && state == retained && ownerReady)
                            request("remove", TtsVoiceUiContract.remove(retained, chosen))
                    })
            }.setNegativeButton(android.R.string.cancel, null))
    }

    private fun importPackage() {
        val retained = state ?: return
        if (!add.isEnabled) return
        val generation = epoch; val captured = scope
        show(AlertDialog.Builder(context).setTitle(R.string.ui_tts_voice_import)
            .setMessage(R.string.ui_tts_voice_import_notice).setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.ui_tts_voice_choose_file) { _, _ ->
                if (!current(captured, generation) || pending || state != retained || !ownerReady) return@setPositiveButton
                val ticket = ImportTicket(checkNotNull(captured), scopeEpoch)
                importTicket = ticket
                pending = true; enable(); onStateChanged()
                status.setText(R.string.ui_tts_voice_importing)
                choosePackage(retained.revision) imported@ { result, error ->
                    // SAF pauses the Activity, not this selected identity/page's explicit import intent.
                    if (released || importTicket !== ticket || scopeEpoch != ticket.scopeEpoch || scope != ticket.scope ||
                        currentScope() != ticket.scope) return@imported
                    importTicket = null
                    pending = false
                    if (error == "mobile.speech.voices.user_cancelled") {
                        completionNotice = ""
                    } else if (error != null || result == null) {
                        state = null; completionNotice = failureNotice(error ?: "invalid_response")
                    } else try {
                        state = TtsVoiceUiContract.snapshot(result)
                        completionNotice = context.getString(R.string.ui_tts_voice_imported)
                    } catch (_: Exception) {
                        state = null; completionNotice = context.getString(R.string.ui_tts_voice_receipt_invalid)
                    }
                    status.text = completionNotice.orEmpty()
                    render(); onStateChanged()
                    if (foreground) load()
                }
            })
    }

    private fun show(builder: AlertDialog.Builder) {
        if (!current(scope, epoch)) return
        val dialog = builder.create()
        dialogs.add(dialog)
        dialog.setOnDismissListener { dialogs.remove(dialog) }
        dialog.show()
        SettingsLayout.dialog(dialog, profile)
    }
    private fun dismissDialogs() {
        dialogs.toList().forEach { it.dismiss() }
        dialogs.clear()
    }

    private fun failureNotice(code: String): String = context.getString(when {
        code.contains("exit_unknown") -> R.string.ui_tts_voice_worker_unknown
        code.contains("user_worker") -> R.string.ui_tts_voice_worker_failed
        code.contains("publication_unknown") -> R.string.ui_tts_voice_outcome_unknown
        code.contains("revision_conflict") -> R.string.ui_tts_voice_revision_conflict
        code.contains("busy") -> R.string.ui_tts_voice_busy
        code.contains("scope_changed") || code.contains("identity_") -> R.string.ui_tts_voice_scope_changed
        code.contains("space_") -> R.string.ui_tts_voice_space
        code.contains("memory_") -> R.string.ui_tts_voice_memory
        code.contains("file_limit") || code.contains("onnx_limit") || code.contains("catalog_limit") -> R.string.ui_tts_voice_limit
        code.contains("selected_model_in_use") -> R.string.ui_tts_voice_selected_in_use
        code.contains("catalog_") || code.contains("files_") -> R.string.ui_tts_voice_library_invalid
        code.contains("package_invalid") || code.contains("manifest") || code.contains("profile") || code.contains("onnx") || code.contains("metadata") ||
            code.contains("archive") || code.contains("tokens") || code.contains("lexicon") || code.contains("file_invalid") ||
            code.contains("json_invalid") || code.contains("text_invalid") || code.contains("native_load") -> R.string.ui_tts_voice_package_invalid
        else -> R.string.ui_tts_voice_failed
    })

    private fun speakerLabel(id: Int) = context.getString(R.string.ui_tts_voice_speaker_item, id)
    private fun render() {
        val retained = state
        val chosen = retained?.models?.singleOrNull { it.id == retained.selectedModel }
        summary.text = if (chosen == null) context.getString(R.string.ui_tts_voice_not_loaded) else
            context.getString(R.string.ui_tts_voice_summary, chosen.name, speakerLabel(retained.selectedSpeaker))
        model.text = context.getString(R.string.ui_tts_voice_model_button, chosen?.name ?: context.getString(R.string.ui_tts_voice_not_loaded))
        speaker.text = context.getString(R.string.ui_tts_voice_speaker_button,
            retained?.let { speakerLabel(it.selectedSpeaker) } ?: context.getString(R.string.ui_tts_voice_not_loaded))
        enable()
    }
    private fun enable() {
        val ready = current(scope, epoch) && !pending && ownerReady
        model.isEnabled = ready && state != null
        speaker.isEnabled = ready && state != null
        add.isEnabled = ready && state != null && state!!.models.size <= TtsVoiceLibrary.MAX_MODELS
        remove.isEnabled = ready && state?.models?.any { !it.builtin && it.id != state?.selectedModel } == true
        refresh.isEnabled = current(scope, epoch) && !pending
    }
    private fun icon(key: String, label: Int, drawable: Int, action: () -> Unit) = ImageButton(context).apply {
        tag = key; contentDescription = context.getString(label); tooltipText = contentDescription
        setImageResource(drawable); background = null
        SettingsLayout.icon(this, profile)
        imageTintList = android.content.res.ColorStateList.valueOf(Palette.accent)
        layoutParams = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
        setOnClickListener { if (isEnabled) action() }
    }
    private fun text(value: String, size: Int) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, maxOf(size, 16)); setTextColor(Palette.muted)
        setPadding(0, dp(profile.spacing(6)), 0, dp(profile.spacing(6)))
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}
