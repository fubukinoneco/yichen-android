package com.yichen.android

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager

/** Work activity only; original durable completion facts use the existing notifier. */
internal class MobileTaskActivityNotifications(context: Context) {
    private val context = context.applicationContext
    private val manager = this.context.getSystemService(NotificationManager::class.java)
    private var currentScope: String? = null

    fun update(scope: String?, originalActiveRunCount: Int, silent: Boolean): String {
        require(originalActiveRunCount >= 0)
        if (scope == null || currentScope != scope || originalActiveRunCount == 0 || silent) {
            manager.cancel(ID)
            currentScope = scope
        }
        if (scope == null || originalActiveRunCount == 0 || silent) return "silent"
        if (context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
            || !manager.areNotificationsEnabled()) return "blocked_notification_permission"
        manager.createNotificationChannel(NotificationChannel(CHANNEL, context.getString(R.string.background_task_channel), NotificationManager.IMPORTANCE_LOW)
            .apply { setSound(null, null); enableVibration(false); setShowBadge(false) })
        manager.notify(ID, Notification.Builder(context, CHANNEL).setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle(context.getString(R.string.background_task_title))
            .setContentText(context.getString(R.string.background_task_count, originalActiveRunCount))
            .setVisibility(Notification.VISIBILITY_PRIVATE).setOnlyAlertOnce(true).setOngoing(true)
            .setCategory(Notification.CATEGORY_SERVICE).build())
        currentScope = scope
        return "shown"
    }

    fun close() { manager.cancel(ID); currentScope = null }

    companion object {
        private const val CHANNEL = "yichen_original_active_tasks"
        private const val ID = 4102
    }
}
