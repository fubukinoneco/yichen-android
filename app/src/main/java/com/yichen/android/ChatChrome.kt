package com.yichen.android

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.Space

/** Shared native chat controls; conversation state and sending remain with each owner. */
internal object ChatChrome {
    fun toolbar(context: Context, profile: UiDisplayProfile) = LinearLayout(context).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        setPadding(gap(context, profile, 8), gap(context, profile, 6),
            gap(context, profile, 8), gap(context, profile, 6))
        setBackgroundColor(Palette.surface)
    }

    fun icon(context: Context, profile: UiDisplayProfile, resource: Int, label: String,
        primary: Boolean = false) = ImageButton(context).apply {
        setImageResource(resource)
        contentDescription = label
        tooltipText = label
        imageTintList = ColorStateList.valueOf(if (primary) Color.WHITE else Palette.ink)
        scaleType = ImageView.ScaleType.FIT_CENTER
        background = RippleDrawable(ColorStateList.valueOf(Palette.ripple), GradientDrawable().apply {
            setColor(if (primary) Palette.accent else Color.TRANSPARENT)
            cornerRadius = dp(context, profile.corner).toFloat()
        }, null)
        minimumWidth = dp(context, profile.touchTarget)
        minimumHeight = dp(context, profile.touchTarget)
        val padding = dp(context, profile.toolbarPadding)
        setPadding(padding, padding, padding, padding)
    }

    fun unopenedMicrophone(context: Context, profile: UiDisplayProfile, tag: String) =
        icon(context, profile, android.R.drawable.ic_btn_speak_now, context.getString(R.string.ui_speech_microphone)).apply {
            this.tag = tag
            imageTintList = ColorStateList.valueOf(Palette.muted)
            isEnabled = false
            isClickable = false
        }

    fun editor(view: EditText, profile: UiDisplayProfile): EditText = view.apply {
        setTextColor(Palette.ink)
        setHintTextColor(Palette.muted)
        textSize = profile.font(16)
        minLines = 1
        maxLines = if (resources.configuration.screenHeightDp < 520 ||
            resources.configuration.fontScale > 1.3f) 2 else 4
        minHeight = dp(context, profile.touchTarget)
        gravity = Gravity.TOP or Gravity.START
        setPadding(gap(context, profile, 12), gap(context, profile, 10),
            gap(context, profile, 12), gap(context, profile, 10))
        background = SettingsLayout.fieldBackground(context, profile)
    }

    fun composer(context: Context, profile: UiDisplayProfile, editor: View,
        leading: List<View> = emptyList(), trailing: List<View>): LinearLayout =
        LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            val inset = profile.outerInset + ((resources.configuration.screenWidthDp - 840) / 2).coerceAtLeast(0)
            setPadding(dp(context, inset), gap(context, profile, 8), dp(context, inset), gap(context, profile, 10))
            setBackgroundColor(Palette.background)
            addView(editor, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            addView(SettingsActionRow(context, profile).apply {
                gravity = Gravity.END or Gravity.CENTER_VERTICAL
                setPadding(0, gap(context, profile, 4), 0, 0)
                leading.forEach { view ->
                    addView(view, LinearLayout.LayoutParams(dp(context, profile.touchTarget), dp(context, profile.touchTarget)))
                }
                addView(Space(context), LinearLayout.LayoutParams(0, 0, 1f))
                addView(LinearLayout(context).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    trailing.forEachIndexed { index, view ->
                        addView(view, LinearLayout.LayoutParams(dp(context, profile.touchTarget), dp(context, profile.touchTarget)).apply {
                            if (index > 0) marginStart = gap(context, profile, 4)
                        })
                    }
                }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }

    private fun dp(context: Context, value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
    private fun gap(context: Context, profile: UiDisplayProfile, value: Int) = dp(context, profile.spacing(value))
}
