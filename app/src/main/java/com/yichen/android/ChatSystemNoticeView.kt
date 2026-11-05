package com.yichen.android

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView

internal fun isConfirmationNotice(message: ChatMessage): Boolean =
    message.role == MessageRole.SYSTEM && message.progress?.phase == "confirmation_request"

/** A host-generated request, not a reply attributed to the conversation persona. */
internal class ChatSystemNoticeView(context: Context, profile: UiDisplayProfile,
    message: ChatMessage) : LinearLayout(context) {
    init {
        require(isConfirmationNotice(message))
        orientation = VERTICAL
        tag = "chat:system:confirmation"
        val inset = dp(profile.spacing(12))
        setPadding(inset, inset, inset, inset)
        background = GradientDrawable().apply {
            setColor(Color.rgb(255, 244, 219))
            setStroke(dp(1), Color.rgb(204, 167, 99))
            cornerRadius = dp(6).toFloat()
        }
        addView(LinearLayout(context).apply {
            orientation = HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            addView(ImageView(context).apply {
                setImageResource(R.drawable.ic_ui_shield)
                imageTintList = ColorStateList.valueOf(Color.rgb(138, 87, 13))
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LayoutParams(dp(20), dp(20)).apply { marginEnd = dp(profile.spacing(8)) })
            addView(TextView(context).apply {
                setText(R.string.ui_system_confirmation)
                setTextColor(Color.rgb(104, 67, 15))
                textSize = profile.font(14)
                setTypeface(typeface, android.graphics.Typeface.BOLD)
            }, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        }, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        addView(TextView(context).apply {
            text = message.text
            textSize = profile.font(14)
            setTextColor(Color.rgb(30, 36, 41))
            setTextIsSelectable(true)
            setPadding(0, dp(profile.spacing(8)), 0, 0)
            breakStrategy = android.text.Layout.BREAK_STRATEGY_HIGH_QUALITY
        }, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density + .5f).toInt()
}
