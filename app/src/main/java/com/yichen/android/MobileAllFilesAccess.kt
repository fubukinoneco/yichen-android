package com.yichen.android

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.Settings
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView

/** The system owns this grant. This control cannot grant it or authorize an AI operation. */
internal class MobileAllFilesAccess(private val activity: Activity, private val profile: UiDisplayProfile) {
    private var toggle: Switch? = null
    private var status: TextView? = null

    fun build(contents: LinearLayout) {
        toggle = Switch(activity).apply {
            tag = "device:all-files-access"
            setText(R.string.ui_all_files_access)
            textSize = profile.font(16)
            setTextColor(Palette.ink)
            isSaveEnabled = false
            minimumHeight = dp(profile.touchTarget)
            setPadding(0, dp(profile.spacing(16)), 0, 0)
            setOnClickListener { refresh(); openSettings() }
        }.also(contents::addView)
        status = TextView(activity).apply {
            tag = "device:all-files-access-status"
            textSize = profile.font(13)
            setTextColor(Palette.muted)
        }.also(contents::addView)
        contents.addView(TextView(activity).apply {
            setText(R.string.ui_all_files_access_notice)
            textSize = profile.font(13)
            setTextColor(Palette.muted)
            setPadding(0, dp(profile.spacing(6)), 0, dp(profile.spacing(12)))
        })
        refresh()
    }

    fun refresh() {
        val supported = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R
        val granted = isGranted()
        toggle?.isChecked = granted
        toggle?.isEnabled = supported
        status?.setText(when {
            !supported -> R.string.ui_all_files_access_unavailable
            granted -> R.string.ui_all_files_access_enabled
            else -> R.string.ui_all_files_access_disabled
        })
    }

    private fun openSettings() {
        if (!request(activity)) status?.setText(R.string.ui_all_files_access_unavailable)
    }

    companion object {
        fun isGranted(): Boolean = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R &&
            runCatching { Environment.isExternalStorageManager() }.getOrDefault(false)

        fun request(activity: Activity): Boolean {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return false
            val intents = listOf(
                Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:${activity.packageName}")),
                Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION),
            )
            for (intent in intents) {
                try {
                    activity.startActivity(intent)
                    return true
                } catch (_: ActivityNotFoundException) {
                    // Some OEMs expose only the shared special-access list.
                } catch (_: SecurityException) {
                    break
                }
            }
            return false
        }
    }

    private fun dp(value: Int) = (value * activity.resources.displayMetrics.density).toInt()
}
