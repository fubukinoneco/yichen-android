package com.yichen.android

import android.app.AppOpsManager
import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import java.io.File

/** Owned by the original HubOwner, not an Activity, a task scheduler or a speech-input entry. */
internal class MobilePetRuntime(context: Context, private val binding: () -> MobilePetBinding?,
    private val legacyEnabled: () -> Boolean) {
    private val context = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val overlay = MobilePetOverlay(this.context) {
        if (!setQuickEnabled(false))
            android.widget.Toast.makeText(this.context, R.string.ui_pet_library_changed, android.widget.Toast.LENGTH_SHORT).show()
    }
    private val consumer = MobilePetReplyConsumer()
    private var closed = false
    private var appForeground = false
    private var enabled = false
    private var source: MobilePetSource? = null
    private var preferences: PetDisplayPreferences.Snapshot? = null
    private var loadedScope: MobilePetBinding? = null
    private var loadedHeads: List<Any?>? = null
    private var loadedMaterial: List<Any?>? = null
    private var replyScope: Pair<String, String>? = null
    private var confirmation: MobilePetConfirmation? = null
    private var watching = false
    private val appOps = this.context.getSystemService(AppOpsManager::class.java)
    private val grants = AppOpsManager.OnOpChangedListener { op, packageName ->
        if (op == AppOpsManager.OPSTR_SYSTEM_ALERT_WINDOW && (packageName == null || packageName == this.context.packageName))
            main.post { if (!closed) applyVisibility() }
    }
    private val screen = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (closed) return
            // Queued broadcasts describe past events; recheck current screen/lock state.
            when (intent?.action) {
                Intent.ACTION_SCREEN_OFF, Intent.ACTION_SCREEN_ON, Intent.ACTION_USER_PRESENT,
                Intent.ACTION_CONFIGURATION_CHANGED -> applyVisibility()
            }
        }
    }

    fun refresh(force: Boolean = false) {
        if (closed) return
        val scope = binding()
        if (scope == null || !scope.current()) { suspend(); return }
        val heads = runCatching { headStamp(scope) }.getOrElse { suspend(); return }
        val material = runCatching { materialStamp(source) }.getOrElse { suspend(); return }
        val sameScope = loadedScope?.matches(scope) == true
        if (!force && sameScope && heads == loadedHeads && material == loadedMaterial) { applyVisibility(); return }
        if (!sameScope || material != loadedMaterial) {
            if (sameScope) overlay.hide() else overlay.resetPlacement()
            replyScope = null
        }
        try {
            val store = MobilePetLibrary(context, scope, legacyEnabled).library
            val state = store.snapshot()
            preferences = MobilePetDisplayPreferences(context, scope).preferences.snapshot()
            source = store.selectedSource(state, scope)
            enabled = state.enabled
        } catch (_: Exception) { enabled = false; source = null; preferences = null }
        loadedScope = scope; loadedHeads = heads
        loadedMaterial = runCatching { materialStamp(source) }.getOrElse { suspend(); return }
        applyVisibility()
    }

    private fun headStamp(scope: MobilePetBinding): List<Any?> = listOf("desktop_pets/catalog.json", "desktop_pet_display.json").flatMap { name ->
        val file = File(scope.root, "native_preferences/$name")
        listOf(file.canonicalFile, file.exists(), file.length(), file.lastModified(),
            File(file.path + ".bak").exists(), File(file.path + ".new").exists())
    }

    private fun materialStamp(value: MobilePetSource?): List<Any?>? = value?.file?.let {
        listOf(it.canonicalFile, it.isFile, it.length(), it.lastModified())
    }

    fun setAppForeground(value: Boolean) {
        if (closed) return
        appForeground = value
        refresh()
    }

    fun inAppEnabled() = !closed && enabled && preferences?.mode?.inApp == true && source?.current?.invoke() == true
    fun powerMode() = preferences?.power ?: MobilePetPowerMode.PERFORMANCE
    fun externalVisible() = !closed && overlay.visible() && source?.current?.invoke() == true

    fun setQuickEnabled(value: Boolean): Boolean {
        val scope = binding() ?: return false
        if (closed || !scope.current()) return false
        val success = runCatching {
            val store = MobilePetLibrary(context, scope, legacyEnabled).library
            val before = store.snapshot()
            if (value) {
                MobilePetDisplayPreferences(context, scope).preferences.snapshot()
                store.selectedSource(before, scope)
            }
            if (before.enabled != value) store.setEnabled(before, value, scope.current)
            scope.matches(binding())
        }.getOrDefault(false)
        refresh(force = true)
        return success
    }

    private fun applyVisibility() {
        if (closed) return
        val enabled = enabled && source?.current?.invoke() == true
        val mode = preferences?.mode ?: MobilePetDisplayMode.IN_APP
        val monitored = watch(enabled && mode.outside)
        val interactive = context.getSystemService(PowerManager::class.java).isInteractive
        val unlocked = !context.getSystemService(KeyguardManager::class.java).isDeviceLocked
        val granted = Settings.canDrawOverlays(context)
        if (monitored && MobilePetVisibilityPolicy.outside(enabled, mode, appForeground, unlocked, interactive, granted))
            overlay.show(checkNotNull(source), powerMode()) else overlay.hide()
        overlay.showConfirmation(confirmation)
    }

    private fun watch(value: Boolean): Boolean {
        if (watching == value) return true
        if (value) {
            try {
                // System-protected actions only. NOT_EXPORTED can reject SystemUI's unlock event.
                context.registerReceiver(screen, IntentFilter().apply {
                    addAction(Intent.ACTION_SCREEN_OFF); addAction(Intent.ACTION_SCREEN_ON); addAction(Intent.ACTION_USER_PRESENT)
                    addAction(Intent.ACTION_CONFIGURATION_CHANGED)
                })
                appOps.startWatchingMode(AppOpsManager.OPSTR_SYSTEM_ALERT_WINDOW, context.packageName, grants)
                watching = true
            } catch (_: Exception) {
                runCatching { context.unregisterReceiver(screen) }
                runCatching { appOps.stopWatchingMode(grants) }
                overlay.hide()
            }
        } else {
            watching = false
            runCatching { context.unregisterReceiver(screen) }
            runCatching { appOps.stopWatchingMode(grants) }
        }
        return !value || watching
    }

    fun setDisplayProfile(value: UiDisplayProfile) { overlay.setDisplayProfile(value) }

    fun showReply(reply: MobilePetReply?, selectedSessionId: String, authScope: String) {
        val next = selectedSessionId to authScope
        if (replyScope != next) { replyScope = next; clearReply() }
        if (source?.current?.invoke() != true) { suspend(); return }
        consumer.accept(reply, selectedSessionId, authScope, externalVisible(), SystemClock.elapsedRealtime())
            ?.let { overlay.showReply(it) }
    }

    fun clearReply() { overlay.clearReply() }
    fun showConfirmation(value: MobilePetConfirmation?) {
        confirmation = value?.takeIf { it.valid() }
        overlay.showConfirmation(confirmation)
    }
    fun suspend() {
        enabled = false; source = null; preferences = null; replyScope = null; confirmation = null
        loadedScope = null; loadedHeads = null; loadedMaterial = null
        overlay.resetPlacement(); watch(false)
    }
    fun close() {
        if (closed) return
        suspend(); closed = true
        main.removeCallbacksAndMessages(null)
    }
}
