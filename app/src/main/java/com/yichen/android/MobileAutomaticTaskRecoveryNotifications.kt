package com.yichen.android

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager

/** A blocked native wake reminder, never a completion, task receipt or input. */
internal class MobileAutomaticTaskRecoveryNotifications(context: Context) {
    internal enum class Reason(val message: Int) {
        LOGIN(R.string.ui_automatic_recovery_login),
        CHANNEL(R.string.ui_automatic_recovery_channel),
        DISCONNECTED(R.string.ui_automatic_recovery_disconnected),
        FAILED(R.string.ui_automatic_recovery_failed),
    }

    private val context = context.applicationContext
    private val manager = this.context.getSystemService(NotificationManager::class.java)

    fun show(reason: Reason): Boolean = try {
        if (context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED ||
            manager == null || !manager.areNotificationsEnabled()) false
        else {
            val channel = MobileCompletionNotifications.CHANNEL_ID
            if (manager.getNotificationChannel(channel) == null) {
                manager.createNotificationChannel(NotificationChannel(channel,
                    context.getString(R.string.ui_completion_channel), NotificationManager.IMPORTANCE_LOW).apply {
                    setSound(null, null); enableVibration(false); enableLights(false)
                    lockscreenVisibility = Notification.VISIBILITY_PRIVATE
                })
            }
            if (manager.getNotificationChannel(channel)?.importance == NotificationManager.IMPORTANCE_NONE) false
            else {
                val open = PendingIntent.getActivity(context, ID, Intent(context, MainActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP),
                    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
                manager.notify(ID, Notification.Builder(context, channel).setSmallIcon(R.drawable.ic_ui_clock)
                    .setContentTitle(context.getString(R.string.ui_automatic_recovery_title))
                    .setContentText(context.getString(reason.message))
                    .setStyle(Notification.BigTextStyle().bigText(context.getString(reason.message)))
                    .setVisibility(Notification.VISIBILITY_PRIVATE).setOnlyAlertOnce(true).setAutoCancel(true)
                    .setCategory(Notification.CATEGORY_STATUS).setContentIntent(open).build())
                true
            }
        }
    } catch (_: Exception) { false }

    fun clear() { try { manager?.cancel(ID) } catch (_: Exception) { } }

    companion object { private const val ID = 4104 }
}
