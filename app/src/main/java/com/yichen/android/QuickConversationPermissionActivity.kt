package com.yichen.android

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.widget.Toast

/** Only a user-clicked system permission/launch handoff, not a chat surface. */
class QuickConversationPermissionActivity : Activity() {
    private var launchDismissalGeneration = QuickConversationService.dismissalGeneration()
    private var waitingForOverlay = false
    private var waitingForMicrophone = false
    private var serviceDispatched = false
    private var resumed = false
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState != null) {
            launchDismissalGeneration = savedInstanceState.getLong("quick_dismissal_generation")
            waitingForOverlay = savedInstanceState.getBoolean("waiting_overlay")
            waitingForMicrophone = savedInstanceState.getBoolean("waiting_microphone")
            serviceDispatched = savedInstanceState.getBoolean("service_dispatched")
        } else launchDismissalGeneration = intent.getLongExtra(QuickConversationService.EXTRA_GENERATION,
            QuickConversationService.dismissalGeneration())
    }
    override fun onResume() {
        super.onResume()
        resumed = true
        if (!waitingForOverlay && !waitingForMicrophone && !isFinishing) open()
    }
    override fun onPause() { resumed = false; super.onPause() }
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        launchDismissalGeneration = intent.getLongExtra(QuickConversationService.EXTRA_GENERATION,
            QuickConversationService.dismissalGeneration())
        serviceDispatched = false
        if (resumed && !waitingForOverlay && !waitingForMicrophone) open()
    }
    override fun onSaveInstanceState(outState: Bundle) {
        outState.putLong("quick_dismissal_generation", launchDismissalGeneration)
        outState.putBoolean("waiting_overlay", waitingForOverlay)
        outState.putBoolean("waiting_microphone", waitingForMicrophone)
        outState.putBoolean("service_dispatched", serviceDispatched)
        super.onSaveInstanceState(outState)
    }
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 909) {
            waitingForOverlay = false
            if (!Settings.canDrawOverlays(this)) denied()
            else if (resumed) open()
        }
    }
    private fun open() {
        if (launchDismissalGeneration != QuickConversationService.dismissalGeneration()) {
            MobileDiagnosticLog.record("quick.permission_return_discarded", "window_closed")
            finishHandoff(); return
        }
        if (serviceDispatched) { finishHandoff(); return }
        if (!Settings.canDrawOverlays(this)) {
            waitingForOverlay = true
            try { startActivityForResult(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")), 909) }
            catch (_: Exception) { denied() }
            return
        }
        if (intent.getBooleanExtra("request_microphone", false) &&
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            waitingForMicrophone = true
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 910); return
        }
        // The resumed, isolated handoff satisfies background-service limits without an idle FGS.
        try { serviceDispatched = QuickConversationService.startFromHandoff(this, launchDismissalGeneration) }
        catch (_: Exception) { denied(); return }
        finishHandoff()
    }
    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, grants: IntArray) {
        super.onRequestPermissionsResult(code, permissions, grants)
        if (code == 910) {
            waitingForMicrophone = false
            if (grants.firstOrNull() != PackageManager.PERMISSION_GRANTED) denied()
            else if (resumed) open()
        }
    }
    private fun finishHandoff() {
        if (!serviceDispatched) QuickConversationService.abandonOpen(launchDismissalGeneration)
        if (isTaskRoot) finishAndRemoveTask() else finish()
        overridePendingTransition(0, 0)
    }
    private fun denied() { Toast.makeText(this, R.string.ui_quick_unavailable, Toast.LENGTH_LONG).show(); finishHandoff() }
}
