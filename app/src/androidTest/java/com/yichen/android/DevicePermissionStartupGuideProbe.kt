package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.os.Looper
import android.widget.Button
import android.widget.TextView
import org.json.JSONObject

/** Test APK only. Purpose/rendering callbacks never request or alter system grants. */
internal object DevicePermissionStartupGuideProbe {
    fun run(activity: Activity): JSONObject {
        check(Looper.myLooper() == Looper.getMainLooper())
        check(DeviceControlGrantState.from(null, true) == DeviceControlGrantState.UNKNOWN)
        check(DeviceControlGrantState.from(false, true) == DeviceControlGrantState.NOT_GRANTED)
        check(DeviceControlGrantState.from(true, false) == DeviceControlGrantState.GRANTED_NOT_CONNECTED)
        check(DeviceControlGrantState.from(true, true) == DeviceControlGrantState.CONNECTED)
        val fresh = DevicePermissionGuidePolicy.plan(false, false, DeviceControlGrantState.NOT_GRANTED)
        check(fresh.images && fresh.directory && fresh.control)
        val granted = DevicePermissionGuidePolicy.plan(true, true, DeviceControlGrantState.CONNECTED)
        check(!granted.needed)
        val unbound = DevicePermissionGuidePolicy.plan(true, true, DeviceControlGrantState.GRANTED_NOT_CONNECTED)
        check(unbound.needed && unbound.control && !unbound.images && !unbound.directory)
        val unknown = DevicePermissionGuidePolicy.plan(null, null, DeviceControlGrantState.UNKNOWN)
        check(!unknown.needed)
        check(!DevicePermissionGuidePolicy.plan(true, true, DeviceControlGrantState.UNKNOWN).needed)
        val directoryOnly = DevicePermissionGuidePolicy.plan(true, false, DeviceControlGrantState.CONNECTED)
        check(!directoryOnly.images && directoryOnly.directory && !directoryOnly.control)
        val imageOnly = DevicePermissionGuidePolicy.plan(false, true, DeviceControlGrantState.CONNECTED)
        check(imageOnly.images && !imageOnly.directory && !imageOnly.control)
        val controlOnly = DevicePermissionGuidePolicy.plan(true, true, DeviceControlGrantState.NOT_GRANTED)
        check(!controlOnly.images && !controlOnly.directory && controlOnly.control)
        val currentProcess = DevicePermissionStartupGate()
        check(currentProcess.claim())
        currentProcess.begin("guide-test-session", fresh)
        check(currentProcess.pending("guide-test-session") == fresh)
        check(currentProcess.pending("another-test-session") == null)
        currentProcess.finish("another-test-session")
        check(currentProcess.pending("guide-test-session") == fresh)
        currentProcess.finish("guide-test-session")
        check(currentProcess.pending("guide-test-session") == null)
        repeat(20) { check(!currentProcess.claim()) }
        check(DevicePermissionStartupGate().claim())
        val helper = DevicePermissionStartupGuide(activity) { UiDisplayProfile.resolve(100) }
        val calls = IntArray(3)
        var current = true
        fun create(plan: DevicePermissionGuidePlan) = helper.create(plan, DeviceControlGrantState.NOT_GRANTED,
            { current }, images = { calls[0]++ }, directory = { calls[1]++ }, control = { calls[2]++ })
        create(fresh).let { popup ->
            try {
                popup.show()
                check(popup.window!!.decorView.findViewWithTag<Button>("device:guide-images") != null)
                check(popup.window!!.decorView.findViewWithTag<Button>("device:guide-directory") != null)
                check(popup.window!!.decorView.findViewWithTag<Button>("device:guide-control") != null)
                check(calls.all { it == 0 })
                popup.getButton(AlertDialog.BUTTON_NEGATIVE).performClick()
                check(calls.all { it == 0 })
            } finally { popup.dismiss() }
        }
        create(fresh).let { popup ->
            try {
                popup.show()
                val images = popup.window!!.decorView.findViewWithTag<Button>("device:guide-images")
                val directory = popup.window!!.decorView.findViewWithTag<Button>("device:guide-directory")
                val control = popup.window!!.decorView.findViewWithTag<Button>("device:guide-control")
                images.performClick()
                check(popup.isShowing && calls.contentEquals(intArrayOf(1, 0, 0)))
                helper.refresh(popup, "仅允许读取选定图片", true, "未授权文件目录读取", false,
                    DeviceControlGrantState.NOT_GRANTED, false, false)
                check(!images.isEnabled && directory.isEnabled && control.isEnabled)
                check(popup.window!!.decorView.findViewWithTag<TextView>("device:guide-images-state").text == "仅允许读取选定图片")
                directory.performClick()
                check(popup.isShowing && calls.contentEquals(intArrayOf(1, 1, 0)))
                helper.refresh(popup, "仅允许读取选定图片", true, "只读目录 1 个", true,
                    DeviceControlGrantState.NOT_GRANTED, false, false)
                check(!directory.isEnabled && control.isEnabled)
                control.performClick()
                check(popup.isShowing && calls.contentEquals(intArrayOf(1, 1, 1)))
                helper.refresh(popup, "允许读取全部图片", true, "只读目录 1 个", true,
                    DeviceControlGrantState.GRANTED_NOT_CONNECTED, false, false)
                check(!images.isEnabled && !directory.isEnabled && control.isEnabled && popup.isShowing)
                control.performClick()
                check(calls.contentEquals(intArrayOf(1, 1, 2)))
                helper.refresh(popup, "允许读取全部图片", true, "只读目录 1 个", true,
                    DeviceControlGrantState.CONNECTED, false, false)
                check(!images.isEnabled && !directory.isEnabled && !control.isEnabled && popup.isShowing)
                popup.getButton(AlertDialog.BUTTON_NEGATIVE).performClick()
                check(!popup.isShowing)
                calls.fill(0)
            } finally { popup.dismiss() }
        }
        helper.create(directoryOnly, DeviceControlGrantState.CONNECTED, { current },
            images = { calls[0]++ }, directory = { calls[1]++ }, control = { calls[2]++ }).let { popup ->
            try {
                popup.show()
                check(popup.window!!.decorView.findViewWithTag<Button>("device:guide-images") == null)
                check(popup.window!!.decorView.findViewWithTag<Button>("device:guide-directory") != null)
                check(popup.window!!.decorView.findViewWithTag<Button>("device:guide-control") == null)
                check(calls.all { it == 0 })
            } finally { popup.dismiss() }
        }
        create(imageOnly).let { popup ->
            try {
                popup.show()
                check(popup.window!!.decorView.findViewWithTag<Button>("device:guide-images") != null)
                check(popup.window!!.decorView.findViewWithTag<Button>("device:guide-directory") == null)
                check(popup.window!!.decorView.findViewWithTag<Button>("device:guide-control") == null)
            } finally { popup.dismiss() }
        }
        create(controlOnly).let { popup ->
            try {
                popup.show()
                check(popup.window!!.decorView.findViewWithTag<Button>("device:guide-images") == null)
                current = false
                popup.window!!.decorView.findViewWithTag<Button>("device:guide-control").performClick()
                check(calls.all { it == 0 })
            } finally { popup.dismiss() }
        }
        current = true
        helper.create(unbound, DeviceControlGrantState.GRANTED_NOT_CONNECTED, { current },
            images = { calls[0]++ }, directory = { calls[1]++ }, control = { calls[2]++ }).let { popup ->
            try {
                popup.show()
                val decor = popup.window!!.decorView
                check(decor.findViewWithTag<Button>("device:guide-images") == null)
                check(decor.findViewWithTag<Button>("device:guide-directory") == null)
                check(decor.findViewWithTag<TextView>("device:guide-control-state").text ==
                    activity.getString(R.string.ui_device_control_state_unbound))
                check(calls.all { it == 0 })
                popup.window!!.decorView.findViewWithTag<Button>("device:guide-control").performClick()
                check(calls.contentEquals(intArrayOf(0, 0, 1)))
            } finally { popup.dismiss() }
        }
        return JSONObject().put("passed", true).put("scope", "device_guide_policy_and_mocked_callbacks")
            .put("startup_policy", "missing_or_unbound_once_per_process").put("granted_unbound_recovery_row", true)
            .put("platform_navigation_tested", false).put("system_grants_changed", false)
            .put("paid_calls", 0)
    }
}
