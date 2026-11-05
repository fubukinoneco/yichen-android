package com.yichen.android

import android.Manifest
import android.app.AlertDialog
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import org.json.JSONObject

/** Test APK only: choose the real guide's Later action, never grant a scope. */
internal object StartupPermissionTestSupport {
    fun chooseLaterIfShown(activity: MainActivity): JSONObject {
        check(Looper.myLooper() == Looper.getMainLooper())
        fun grants(): List<Any> = listOf(
            activity.checkSelfPermission(Manifest.permission.READ_MEDIA_IMAGES),
            activity.checkSelfPermission(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED),
            DeviceControlGrantState.read(activity),
            activity.contentResolver.persistedUriPermissions.map {
                Triple(it.uri.toString(), it.isReadPermission, it.isWritePermission)
            }.sortedBy { it.first },
        )
        val before = grants()
        val access = activity.javaClass.getDeclaredField("deviceAccess").apply { isAccessible = true }.get(activity)
        val popup = access.javaClass.getDeclaredField("dialog").apply { isAccessible = true }.get(access) as? AlertDialog
        val root = popup?.window?.decorView
        val guideShown = popup?.isShowing == true && root != null && descendants(root).any {
            it.tag in setOf("device:guide-images", "device:guide-directory", "device:guide-control")
        }
        if (guideShown) {
            val later = popup!!.getButton(AlertDialog.BUTTON_NEGATIVE)
            check(later.text.toString() == activity.getString(R.string.ui_device_guide_later))
            check(later.isEnabled && later.performClick())
            check(!popup.isShowing)
        }
        check(grants() == before)
        return JSONObject().put("startup_guide_observed", guideShown)
            .put("user_action", if (guideShown) "later" else "none")
            .put("system_grants_changed", false)
    }

    private fun descendants(view: View): Sequence<View> = sequence {
        yield(view)
        if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(descendants(view.getChildAt(index)))
    }
}
