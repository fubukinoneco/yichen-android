package com.yichen.android

import android.app.Activity
import android.app.PendingIntent
import android.app.StatusBarManager
import android.content.ComponentName
import android.graphics.drawable.Icon
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.widget.Toast

class QuickConversationTile : TileService() {
    override fun onStartListening() {
        super.onStartListening()
        qsTile?.apply { state = Tile.STATE_INACTIVE; updateTile() }
    }

    override fun onClick() {
        super.onClick()
        val open = Runnable {
            val intent = QuickConversationService.launchIntent(this)
            try {
                startActivityAndCollapse(PendingIntent.getActivity(this, 4109, intent,
                    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            } catch (_: Exception) {
                QuickConversationService.abandonOpen(intent.getLongExtra(QuickConversationService.EXTRA_GENERATION, -1))
                MobileDiagnosticLog.record("quick.open_failed", "tile_activity_launch")
                Toast.makeText(this, R.string.ui_quick_unavailable, Toast.LENGTH_SHORT).show()
            }
        }
        if (isLocked) unlockAndRun(open) else open.run()
    }

    companion object {
        fun requestAdd(activity: Activity) {
            try {
                activity.getSystemService(StatusBarManager::class.java).requestAddTileService(
                    ComponentName(activity, QuickConversationTile::class.java),
                    activity.getString(R.string.ui_quick_title),
                    Icon.createWithResource(activity, R.drawable.ic_ui_message), activity.mainExecutor) { result ->
                        if (result == StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_NOT_ADDED)
                            Toast.makeText(activity, R.string.ui_quick_unavailable, Toast.LENGTH_SHORT).show()
                    }
            } catch (_: Exception) {
                Toast.makeText(activity, R.string.ui_quick_unavailable, Toast.LENGTH_SHORT).show()
            }
        }
    }
}
