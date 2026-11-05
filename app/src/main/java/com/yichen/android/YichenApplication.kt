package com.yichen.android

import android.app.Application

class YichenApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        // An isolated candidate process must never construct the identity/harness owner.
        if (getProcessName() != packageName) return
        MobileDiagnosticLog.install(this)
        runCatching { AppDirectoryMediaMarker.ensure(dataDir) }.onFailure {
            android.util.Log.w("Yichen", "mobile.app_storage.media_marker_unavailable")
        }
        MobileAutomaticTaskAlarm.installColdAdmission { context, signal, recovering ->
            initializeYichenForScheduledAlarm(context, signal, recovering)
        }
        MobileAutomaticTaskAlarm.installRecoveryFailure { _, signal, code ->
            failYichenScheduledAlarmRecovery(signal, code)
        }
    }
}
