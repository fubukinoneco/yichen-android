package com.yichen.android

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView

/** Presentation roles only. Callers own the state and command meaning. */
internal object UiSemantics {
    enum class Tone(val ink: Int, val surface: Int, val icon: Int) {
        NEUTRAL(Color.rgb(99, 108, 117), Color.rgb(241, 243, 245), R.drawable.ic_ui_info),
        INFO(Color.rgb(47, 96, 140), Color.rgb(234, 241, 247), R.drawable.ic_ui_info),
        SUCCESS(Color.rgb(40, 106, 73), Color.rgb(234, 244, 237), R.drawable.ic_ui_check),
        ATTENTION(Color.rgb(138, 87, 13), Color.rgb(255, 244, 219), R.drawable.ic_ui_info),
        ERROR(Color.rgb(164, 41, 50), Color.rgb(252, 237, 239), R.drawable.ic_ui_x),
    }

    enum class CommandRole { PRIMARY, SECONDARY, DANGER }

    fun status(view: TextView, profile: UiDisplayProfile, label: CharSequence, tone: Tone): TextView = view.apply {
        if (!android.text.TextUtils.equals(text, label)) text = label
        SettingsLayout.text(this, profile, 13)
        setTextColor(tone.ink)
        val glyph = context.getDrawable(tone.icon)?.mutate()?.apply {
            val edge = dp(context, 16)
            setBounds(0, 0, edge, edge); setTint(tone.ink)
        }
        setCompoundDrawablesRelative(glyph, null, null, null)
        compoundDrawablePadding = dp(context, profile.spacing(8))
        gravity = Gravity.CENTER_VERTICAL
        background = GradientDrawable().apply {
            setColor(tone.surface); cornerRadius = dp(context, profile.corner).toFloat()
        }
        setPadding(dp(context, profile.spacing(10)), dp(context, profile.spacing(6)),
            dp(context, profile.spacing(10)), dp(context, profile.spacing(6)))
        accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
    }

    fun labelValue(context: Context, profile: UiDisplayProfile, label: CharSequence, value: CharSequence): LinearLayout =
        LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, dp(context, profile.spacing(6)), 0, dp(context, profile.spacing(6)))
            addView(TextView(context).apply {
                text = label; SettingsLayout.text(this, profile, 13); setTextColor(Tone.NEUTRAL.ink)
            })
            addView(TextView(context).apply {
                text = value; SettingsLayout.text(this, profile, 16); setTextColor(Palette.ink)
                setTextIsSelectable(true); fontFeatureSettings = "tnum"
            })
        }

    fun section(view: TextView, profile: UiDisplayProfile): TextView = view.apply {
        SettingsLayout.text(this, profile, 16); setTextColor(Palette.ink)
        setTypeface(typeface, Typeface.BOLD)
        setPadding(0, dp(context, profile.spacing(16)), 0, dp(context, profile.spacing(6)))
        setAccessibilityHeading(true)
    }

    fun command(view: Button, profile: UiDisplayProfile, role: CommandRole) = view.apply {
        val ink = when (role) { CommandRole.PRIMARY -> Color.WHITE; CommandRole.SECONDARY -> Palette.accent; CommandRole.DANGER -> Tone.ERROR.ink }
        setTextColor(ink)
        backgroundTintList = ColorStateList.valueOf(when (role) {
            CommandRole.PRIMARY -> Palette.accent
            CommandRole.SECONDARY -> Tone.NEUTRAL.surface
            CommandRole.DANGER -> Tone.ERROR.surface
        })
        compoundDrawableTintList = ColorStateList.valueOf(ink)
    }

    fun icon(view: ImageButton, role: CommandRole): ImageButton = view.apply {
        imageTintList = ColorStateList.valueOf(if (role == CommandRole.DANGER) Tone.ERROR.ink else Palette.accent)
    }

    private fun dp(context: Context, value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
}
