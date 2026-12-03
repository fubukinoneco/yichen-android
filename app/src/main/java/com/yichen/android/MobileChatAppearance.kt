package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.util.AtomicFile
import android.view.View
import android.view.ViewGroup
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.SeekBar
import android.widget.TextView
import org.json.JSONObject
import java.io.File

internal class ChatAppearanceStore(context: Context, workspace: File) {
    data class Snapshot(val revision: Long = 0, val values: ChatAppearanceValues = ChatAppearanceValues())
    private val root = workspace.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory &&
            it.toPath().startsWith(context.filesDir.canonicalFile.toPath()) && it != context.filesDir.canonicalFile)
    }
    private fun checked(file: File) = file.absoluteFile.also {
        require(it == it.canonicalFile && it.toPath().startsWith(root.toPath()))
    }
    private val directory = checked(File(root, "native_preferences/chat_appearance"))
    private val head = AtomicFile(checked(File(directory, "head.json")))

    fun snapshot(): Snapshot = synchronized(lock) {
        checked(directory); checked(head.baseFile)
        val pending = checked(File(directory, "head.json.new"))
        val backup = checked(File(directory, "head.json.bak"))
        check(!pending.exists() && !backup.exists()) { "mobile.chat.appearance_publication_unknown" }
        if (!head.baseFile.exists()) return@synchronized Snapshot()
        try {
            val bytes = head.openRead().use { it.readNBytes(4097) }
            require(bytes.isNotEmpty() && bytes.size <= 4096)
            val json = TtsVoicePackage.strictJson(bytes)
            require(json.keys().asSequence().toSet() == setOf("schema_version", "revision", "values"))
            require(json.opt("schema_version") is Int && json.getInt("schema_version") == 1)
            require(json.opt("revision") is Int || json.opt("revision") is Long)
            val revision = json.getLong("revision")
            require(revision in 1 until Long.MAX_VALUE)
            Snapshot(revision, ChatAppearanceValues.fromJson(json.getJSONObject("values")))
        } catch (_: Exception) { error("mobile.chat.appearance_invalid") }
    }

    fun change(before: Snapshot, values: ChatAppearanceValues, current: () -> Boolean): Snapshot = synchronized(lock) {
        check(current() && snapshot() == before) { "mobile.chat.appearance_changed" }
        require(before.revision < Long.MAX_VALUE - 1)
        checked(directory)
        check(directory.isDirectory || directory.mkdirs())
        val next = Snapshot(before.revision + 1, values)
        val bytes = JSONObject().put("schema_version", 1).put("revision", next.revision)
            .put("values", values.toJson()).toString().toByteArray(Charsets.UTF_8)
        var output: java.io.FileOutputStream? = null
        try {
            output = head.startWrite()
            output.write(bytes)
            check(current()) { "mobile.chat.appearance_changed" }
            head.finishWrite(output)
            output = null
        } catch (failure: Exception) {
            output?.let { head.failWrite(it) }
            throw failure
        }
        check(snapshot() == next) { "mobile.chat.appearance_publication_unknown" }
        next
    }

    companion object { private val lock = Any() }
}

internal class MobileChatAppearance(private val activity: Activity,
    private val binding: () -> ChatBackgroundBinding?, private val settingsVisible: () -> Boolean,
    private val changed: (ChatAppearanceValues) -> Unit) {
    private var scope: ChatBackgroundBinding? = null
    private var state: ChatAppearanceStore.Snapshot? = null
    private var displayed = ChatAppearanceValues()
    private var synchronizing = false
    private var closed = false
    private var notice: String? = null
    private var dialog: AlertDialog? = null
    private var status: TextView? = null
    private val controls = mutableListOf<View>()
    private val projections = mutableListOf<(ChatAppearanceValues) -> Unit>()

    fun refresh() {
        if (closed) return
        val current = binding()
        if (scope?.matches(current) != true) { dialog?.dismiss(); dialog = null; notice = null }
        if (!settingsVisible()) { dialog?.dismiss(); dialog = null }
        val read = try { current?.let { ChatAppearanceStore(activity, it.root).snapshot() } } catch (_: Exception) { null }
        val accepted = read?.takeIf { current?.matches(binding()) == true }
        scope = current; state = accepted
        val values = accepted?.values ?: ChatAppearanceValues()
        controls.forEach { it.isEnabled = current != null && accepted != null }
        synchronizing = true
        try { projections.forEach { it(values) } } finally { synchronizing = false }
        status?.text = notice ?: when {
            current == null -> activity.getString(R.string.ui_chat_appearance_locked)
            accepted == null -> activity.getString(R.string.ui_chat_appearance_failed)
            else -> ""
        }
        status?.visibility = if (status?.text.isNullOrEmpty()) View.GONE else View.VISIBLE
        if (values != displayed) { displayed = values; changed(values) }
    }

    fun restoreDefaults(source: ChatBackgroundBinding): Boolean = change(source, state, ChatAppearanceValues())

    private fun change(source: ChatBackgroundBinding?, before: ChatAppearanceStore.Snapshot?, values: ChatAppearanceValues): Boolean {
        if (closed || source == null || before == null || !settingsVisible() ||
            scope?.matches(source) != true || !source.matches(binding())) return false
        try {
            ChatAppearanceStore(activity, source.root).change(before, values, source.current)
            notice = null
        } catch (_: Exception) { notice = activity.getString(R.string.ui_chat_appearance_failed) }
        refresh()
        return notice == null && source.matches(binding())
    }

    fun addSettings(contents: LinearLayout, profile: UiDisplayProfile) {
        dialog?.dismiss(); dialog = null; controls.clear(); projections.clear()
        fun text(title: Int, bold: Boolean = false) = TextView(activity).apply {
            setText(title); SettingsLayout.text(this, profile, if (bold) 17 else 14)
            setTextColor(Palette.ink)
            if (bold) setTypeface(typeface, android.graphics.Typeface.BOLD)
            setPadding(0, dp(profile.spacing(12)), 0, dp(profile.spacing(6)))
        }
        contents.addView(text(R.string.ui_chat_appearance, true))
        status = text(R.string.ui_chat_appearance_failed).also { contents.addView(it) }

        fun color(title: Int, key: String, get: (ChatAppearanceValues) -> Int,
                  set: (ChatAppearanceValues, Int) -> ChatAppearanceValues) {
            val row = SettingsActionRow(activity, profile)
            row.addView(text(title), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            val swatch = ImageButton(activity).apply {
                tag = "display:chat:$key"; setImageResource(R.drawable.ic_ui_pencil)
                contentDescription = activity.getString(title); tooltipText = contentDescription
                SettingsLayout.icon(this, profile)
                setOnClickListener { pickColor(title, get, set, profile) }
            }
            row.addView(swatch, LinearLayout.LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
            controls.add(swatch)
            projections.add { values ->
                val rgb = get(values)
                swatch.background = GradientDrawable().apply {
                    setColor(rgb or (0xFF shl 24)); cornerRadius = dp(4).toFloat()
                    setStroke(dp(1), Palette.divider)
                }
                val luminance = ((rgb shr 16) and 255) * 299 + ((rgb shr 8) and 255) * 587 + (rgb and 255) * 114
                swatch.imageTintList = android.content.res.ColorStateList.valueOf(if (luminance > 150000) Color.BLACK else Color.WHITE)
                swatch.contentDescription = activity.getString(title) + " " + String.format(java.util.Locale.ROOT, "#%06X", rgb)
            }
            contents.addView(row)
        }

        fun slider(title: Int, key: String, min: Int, max: Int, get: (ChatAppearanceValues) -> Int,
                   set: (ChatAppearanceValues, Int) -> ChatAppearanceValues) {
            val label = text(title)
            contents.addView(label)
            val seek = SeekBar(activity).apply {
                tag = "display:chat:$key"; this.max = max - min
                minimumHeight = dp(profile.touchTarget); contentDescription = activity.getString(title)
            }
            var editScope: ChatBackgroundBinding? = null
            var editBefore: ChatAppearanceStore.Snapshot? = null
            var tracking = false
            projections.add { values ->
                if (!tracking) seek.progress = get(values) - min
                label.text = activity.getString(title) + " " + (seek.progress + min) + if (max == 100) "%" else ""
            }
            seek.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onStartTrackingTouch(view: SeekBar?) {
                    tracking = true; editScope = scope; editBefore = state
                }
                override fun onProgressChanged(view: SeekBar?, progress: Int, user: Boolean) {
                    if (synchronizing || !user) return
                    label.text = activity.getString(title) + " " + (progress + min) + if (max == 100) "%" else ""
                    if (!tracking) state?.let { change(scope, it, set(it.values, progress + min)) }
                }
                override fun onStopTrackingTouch(view: SeekBar?) {
                    tracking = false
                    editBefore?.let { change(editScope, it, set(it.values, seek.progress + min)) }
                    editScope = null; editBefore = null; refresh()
                }
            })
            controls.add(seek)
            contents.addView(seek, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }

        color(R.string.ui_chat_user_color, "user-color", { it.userColor }) { value, rgb -> value.copy(userColor = rgb) }
        slider(R.string.ui_chat_user_transparency, "user-transparency", 0, 100, { it.userTransparency }) { value, amount -> value.copy(userTransparency = amount) }
        color(R.string.ui_chat_hub_color, "hub-color", { it.hubColor }) { value, rgb -> value.copy(hubColor = rgb) }
        slider(R.string.ui_chat_hub_transparency, "hub-transparency", 0, 100, { it.hubTransparency }) { value, amount -> value.copy(hubTransparency = amount) }
        contents.addView(text(R.string.ui_chat_font, true))
        color(R.string.ui_chat_font_color, "font-color", { it.fontColor }) { value, rgb -> value.copy(fontColor = rgb) }
        slider(R.string.ui_chat_font_size, "font-size", 12, 32, { it.fontSize }) { value, amount -> value.copy(fontSize = amount) }
        contents.addView(text(R.string.ui_chat_font_weight))
        val weights = SettingsChoiceGroup(activity, profile).apply { tag = "display:chat:font-weight" }
        for ((weight, title) in listOf(400 to R.string.ui_chat_font_regular, 500 to R.string.ui_chat_font_medium,
            600 to R.string.ui_chat_font_semibold, 700 to R.string.ui_chat_font_bold)) {
            val option = RadioButton(activity).apply {
                id = View.generateViewId(); tag = "display:chat:weight:$weight"; setText(title)
                SettingsLayout.text(this, profile, 14); minimumHeight = dp(profile.touchTarget)
                setOnClickListener { if (!synchronizing) state?.let { change(scope, it, it.values.copy(fontWeight = weight)) } }
                isSaveEnabled = false
            }
            projections.add { values -> option.isChecked = values.fontWeight == weight }
            controls.add(option); weights.addView(option)
        }
        contents.addView(weights)
        val reset = ImageButton(activity).apply {
            tag = "display:chat:reset"; setImageResource(android.R.drawable.ic_menu_revert)
            contentDescription = activity.getString(R.string.ui_chat_appearance_reset); tooltipText = contentDescription
            SettingsLayout.icon(this, profile)
            setOnClickListener { change(scope, state, ChatAppearanceValues()) }
        }
        controls.add(reset)
        contents.addView(reset, LinearLayout.LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        refresh()
    }

    private fun pickColor(title: Int, get: (ChatAppearanceValues) -> Int,
        set: (ChatAppearanceValues, Int) -> ChatAppearanceValues, profile: UiDisplayProfile) {
        val source = scope ?: return
        val before = state ?: return
        if (!settingsVisible() || !source.matches(binding())) return
        dialog?.dismiss()
        dialog = MobileColorPicker.show(activity, profile, activity.getString(title), get(before.values),
            current = { !closed && settingsVisible() && source.matches(binding()) }) { rgb ->
            dialog = null
            if (rgb != null) change(source, before, set(before.values, rgb))
        }
    }

    fun release() { closed = true; dialog?.dismiss(); dialog = null; controls.clear(); projections.clear(); status = null }
    private fun dp(value: Int) = (value * activity.resources.displayMetrics.density + .5f).toInt()
}
