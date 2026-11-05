package com.yichen.android

import android.content.Context
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.LinearLayout

/** Sidebar identity and optional planning details retain their original views and listeners. */
internal class DrawerPersonalHeader(
    context: Context,
    profile: UiDisplayProfile,
    personal: View,
    dateWeather: View,
    planning: View,
    refresh: Button,
    settings: View,
) : LinearLayout(context) {
    val details = LinearLayout(context).apply {
        tag = "drawer:planning-details"
        orientation = HORIZONTAL
        isBaselineAligned = false
        gravity = Gravity.CENTER_VERTICAL
        addView(dateWeather, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        refresh.apply {
            text = "刷新天气"
            textSize = profile.font(12)
            isAllCaps = false
            isSingleLine = true
            minWidth = 0
            minimumWidth = dp(profile.touchTarget)
            minimumHeight = dp(profile.touchTarget)
            setPadding(dp(4), 0, dp(4), 0)
        }
        addView(refresh, LayoutParams(LayoutParams.WRAP_CONTENT, dp(profile.touchTarget)))
    }

    init {
        orientation = HORIZONTAL
        isBaselineAligned = false
        gravity = Gravity.CENTER_VERTICAL
        tag = "drawer:identity-band"
        minimumHeight = dp(profile.touchTarget)
        addView(personal, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        addView(planning, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        addView(settings, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}
