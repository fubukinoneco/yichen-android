package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.content.ComponentName
import android.content.Context
import android.provider.Settings
import android.view.ViewGroup
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.util.concurrent.atomic.AtomicBoolean

internal enum class DeviceControlGrantState {
    UNKNOWN, NOT_GRANTED, GRANTED_NOT_CONNECTED, CONNECTED;

    val needsSettingsHelp: Boolean
        get() = this == NOT_GRANTED || this == GRANTED_NOT_CONNECTED

    fun labelResource(): Int = when (this) {
        UNKNOWN -> R.string.ui_device_control_state_unknown
        NOT_GRANTED -> R.string.ui_device_control_state_missing
        GRANTED_NOT_CONNECTED -> R.string.ui_device_control_state_unbound
        CONNECTED -> R.string.ui_device_control_state_connected
    }

    companion object {
        fun from(authorized: Boolean?, connected: Boolean): DeviceControlGrantState = when {
            authorized == null -> UNKNOWN
            !authorized -> NOT_GRANTED
            connected -> CONNECTED
            else -> GRANTED_NOT_CONNECTED
        }

        fun read(context: Context): DeviceControlGrantState {
            val component = ComponentName(context, YichenAccessibilityService::class.java)
            val authorized = runCatching {
                Settings.Secure.getString(context.contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES)
                    .orEmpty().split(':').any { ComponentName.unflattenFromString(it) == component }
            }.getOrNull()
            return from(authorized, YichenAccessibilityService.connected())
        }
    }
}

internal data class DevicePermissionGuidePlan(val images: Boolean, val directory: Boolean, val control: Boolean) {
    val needed: Boolean get() = images || directory || control
}

internal object DevicePermissionGuidePolicy {
    fun plan(imagesGranted: Boolean?, directoryGranted: Boolean?, state: DeviceControlGrantState): DevicePermissionGuidePlan {
        return DevicePermissionGuidePlan(imagesGranted == false, directoryGranted == false, state.needsSettingsHelp)
    }
}

internal class DevicePermissionStartupGate {
    private val handled = AtomicBoolean(false)
    private var activeSession: String? = null
    private var activePlan: DevicePermissionGuidePlan? = null
    fun claim(): Boolean = handled.compareAndSet(false, true)
    fun begin(session: String, plan: DevicePermissionGuidePlan) { activeSession = session; activePlan = plan }
    fun pending(session: String): DevicePermissionGuidePlan? = activePlan.takeIf { activeSession == session }
    fun finish(session: String) { if (activeSession == session) { activeSession = null; activePlan = null } }
}

// Activity recreation and repeated owner updates share one check for this app process.
internal val DEVICE_PERMISSION_STARTUP_GATE = DevicePermissionStartupGate()

/** An explanation and user-driven routes, never a system or business permission grant. */
internal class DevicePermissionStartupGuide(private val activity: Activity, private val profile: () -> UiDisplayProfile) {
    fun create(plan: DevicePermissionGuidePlan, state: DeviceControlGrantState, canAct: () -> Boolean,
        images: () -> Unit, directory: () -> Unit, control: () -> Unit,
        laterLabel: Int = R.string.ui_device_guide_close): AlertDialog {
        require(plan.needed)
        val content = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(profile().spacing(20)), dp(profile().spacing(4)), dp(profile().spacing(20)), dp(profile().spacing(8)))
        }
        fun note(resource: Int, muted: Boolean = false, tagValue: String = "") {
            content.addView(TextView(activity).apply {
                text = activity.getString(resource); tag = tagValue
                if (tagValue == "device:guide-feedback") visibility = View.GONE
                textSize = profile().font(14)
                setTextColor(if (muted) Palette.muted else Palette.ink)
                setPadding(0, dp(profile().spacing(10)), 0, dp(profile().spacing(8)))
            })
        }
        fun action(resource: Int, tagValue: String, callback: () -> Unit) {
            content.addView(Button(activity).apply {
                text = activity.getString(resource); tag = tagValue; isAllCaps = false
                textSize = profile().font(14); minimumHeight = dp(profile().touchTarget)
                setTextColor(Palette.accent)
                backgroundTintList = android.content.res.ColorStateList.valueOf(Palette.accentSoft)
                setOnClickListener { if (canAct()) callback() }
            }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        if (plan.images) {
            note(R.string.ui_device_guide_images_description)
            note(R.string.ui_device_guide_images_missing, true, "device:guide-images-state")
            action(R.string.ui_device_guide_images, "device:guide-images", images)
        }
        if (plan.directory) {
            note(R.string.ui_workfolder_guide_description)
            note(R.string.ui_workfolder_guide_missing, true, "device:guide-directory-state")
            action(R.string.ui_workfolder_choose, "device:guide-directory", directory)
        }
        if (plan.control) {
            note(R.string.ui_device_control_guide_description)
            note(state.labelResource(), true, "device:guide-control-state")
            action(R.string.ui_device_guide_control_settings, "device:guide-control", control)
        }
        note(R.string.ui_device_guide_empty_feedback, true, "device:guide-feedback")
        val popup = AlertDialog.Builder(activity).setTitle(R.string.ui_device_guide_title)
            .setView(ScrollView(activity).apply { addView(content) })
            .setNegativeButton(laterLabel, null).setCancelable(true).create()
        popup.setCanceledOnTouchOutside(false)
        return popup
    }

    fun refresh(popup: AlertDialog, imagesState: String, imagesGranted: Boolean?,
        directoryState: String, directoryGranted: Boolean?, controlState: DeviceControlGrantState,
        imagesPending: Boolean, directoryPending: Boolean) {
        val view = popup.window?.decorView ?: return
        view.findViewWithTag<TextView>("device:guide-images-state")?.text = imagesState
        view.findViewWithTag<TextView>("device:guide-directory-state")?.text = directoryState
        view.findViewWithTag<TextView>("device:guide-control-state")?.setText(controlState.labelResource())
        view.findViewWithTag<Button>("device:guide-images")?.isEnabled = imagesGranted == false && !imagesPending
        view.findViewWithTag<Button>("device:guide-directory")?.isEnabled = directoryGranted == false && !directoryPending
        view.findViewWithTag<Button>("device:guide-control")?.isEnabled = controlState.needsSettingsHelp
    }

    fun feedback(popup: AlertDialog, value: String) {
        popup.window?.decorView?.findViewWithTag<TextView>("device:guide-feedback")?.apply {
            text = value
            visibility = if (value.isBlank()) View.GONE else View.VISIBLE
        }
    }

    private fun dp(value: Int) = (value * activity.resources.displayMetrics.density).toInt()
}
