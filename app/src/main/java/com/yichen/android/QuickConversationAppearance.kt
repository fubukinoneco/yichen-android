package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.SharedPreferences
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.ViewGroup
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import java.util.Locale

internal object QuickConversationAppearance {
    private const val BACKGROUND = "background_color"
    private const val TRANSPARENCY = "transparency"
    private const val FONT_SIZE = "font_size"

    fun preferences(context: Context): SharedPreferences =
        context.getSharedPreferences("quick_conversation_appearance", Context.MODE_PRIVATE)

    fun read(context: Context): QuickConversationAppearanceValues {
        val prefs = preferences(context)
        val defaults = QuickConversationAppearanceValues()
        fun value(key: String, fallback: Int) = runCatching { prefs.getInt(key, fallback) }.getOrDefault(fallback)
        return QuickConversationAppearanceValues(
            value(BACKGROUND, defaults.backgroundColor).takeIf { it in 0..0xFFFFFF } ?: defaults.backgroundColor,
            value(TRANSPARENCY, defaults.transparency).coerceIn(0, 100),
            value(FONT_SIZE, defaults.fontSize).coerceIn(12, 24))
    }

    internal fun save(context: Context, values: QuickConversationAppearanceValues) {
        preferences(context).edit().putInt(BACKGROUND, values.backgroundColor)
            .putInt(TRANSPARENCY, values.transparency).putInt(FONT_SIZE, values.fontSize).apply()
    }

    fun showSettings(activity: Activity, profile: UiDisplayProfile): AlertDialog {
        fun dp(value: Int) = (value * activity.resources.displayMetrics.density + .5f).toInt()
        fun text(title: Int) = TextView(activity).apply {
            setText(title); SettingsLayout.text(this, profile, 14); setTextColor(Palette.ink)
            setPadding(0, dp(profile.spacing(8)), 0, dp(profile.spacing(4)))
        }
        val body = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(8), dp(20), dp(12))
        }
        lateinit var dialog: AlertDialog
        var picker: AlertDialog? = null
        var synchronizing = false
        val projections = mutableListOf<(QuickConversationAppearanceValues) -> Unit>()
        fun current() = !activity.isFinishing && !activity.isDestroyed && dialog.isShowing
        fun project() {
            synchronizing = true
            try { val values = read(activity); projections.forEach { it(values) } }
            finally { synchronizing = false }
        }
        fun change(update: (QuickConversationAppearanceValues) -> QuickConversationAppearanceValues) {
            if (!current()) return
            save(activity, update(read(activity)))
            project()
        }
        val colorRow = SettingsActionRow(activity, profile)
        colorRow.addView(text(R.string.ui_quick_background_color),
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        val swatch = ImageButton(activity).apply {
            tag = "settings:quick:background-color"; setImageResource(R.drawable.ic_ui_pencil)
            contentDescription = activity.getString(R.string.ui_quick_background_color); tooltipText = contentDescription
            SettingsLayout.icon(this, profile)
            setOnClickListener {
                picker?.dismiss()
                picker = MobileColorPicker.show(activity, profile, activity.getString(R.string.ui_quick_background_color),
                    read(activity).backgroundColor, current = ::current) { rgb ->
                    picker = null
                    if (rgb != null) change { it.copy(backgroundColor = rgb) }
                }
            }
        }
        projections.add { values ->
            swatch.background = GradientDrawable().apply {
                setColor(values.backgroundColor or (0xFF shl 24)); cornerRadius = dp(4).toFloat()
                setStroke(dp(1), Palette.divider)
            }
            swatch.imageTintList = ColorStateList.valueOf(if (values.darkBackground) Color.WHITE else Palette.ink)
            swatch.contentDescription = activity.getString(R.string.ui_quick_background_color) + " " +
                String.format(Locale.ROOT, "#%06X", values.backgroundColor)
        }
        colorRow.addView(swatch, LinearLayout.LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        body.addView(colorRow)

        fun slider(title: Int, key: String, min: Int, max: Int,
            get: (QuickConversationAppearanceValues) -> Int,
            set: (QuickConversationAppearanceValues, Int) -> QuickConversationAppearanceValues) {
            val label = text(title)
            body.addView(label)
            val seek = SeekBar(activity).apply {
                tag = "settings:quick:$key"; this.max = max - min
                minimumHeight = dp(profile.touchTarget); contentDescription = activity.getString(title)
            }
            var tracking = false
            fun updateLabel(value: Int) {
                label.text = activity.getString(title) + " " + value + if (max == 100) "%" else " sp"
            }
            projections.add { values ->
                if (!tracking) seek.progress = get(values) - min
                updateLabel(seek.progress + min)
            }
            seek.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onStartTrackingTouch(view: SeekBar?) { tracking = true }
                override fun onProgressChanged(view: SeekBar?, progress: Int, user: Boolean) {
                    if (synchronizing || !user) return
                    updateLabel(progress + min)
                    if (!tracking) change { set(it, progress + min) }
                }
                override fun onStopTrackingTouch(view: SeekBar?) {
                    tracking = false
                    change { set(it, seek.progress + min) }
                }
            })
            body.addView(seek, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        slider(R.string.ui_quick_background_transparency, "transparency", 0, 100, { it.transparency }) { value, amount ->
            value.copy(transparency = amount)
        }
        slider(R.string.ui_quick_font_size, "font-size", 12, 24, { it.fontSize }) { value, amount ->
            value.copy(fontSize = amount)
        }
        dialog = AlertDialog.Builder(activity).setTitle(R.string.ui_quick_appearance)
            .setView(SettingsLayout.dialogContent(activity, body))
            .setPositiveButton(android.R.string.ok, null).create()
        dialog.setOnDismissListener { picker?.dismiss(); picker = null }
        dialog.setOnShowListener { SettingsLayout.dialog(dialog, profile) }
        project()
        dialog.show()
        return dialog
    }
}
