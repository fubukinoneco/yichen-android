package com.yichen.android

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.os.Handler
import android.os.Looper
import com.yichen.android.workspace.WorkspaceSnapshot

/** Ordinary, best-effort maintenance. Never wakes or unlocks the model owner. */
internal object WorkspaceMaintenanceSchedule {
    private const val JOB_ID = 74402

    fun reconcile(context: Context, state: WorkspaceSnapshot) {
        val scheduler = context.getSystemService(JobScheduler::class.java) ?: return
        if (!state.hasReceiveIntent) { scheduler.cancel(JOB_ID); return }
        val interval = state.backgroundIntervalMillis.coerceAtLeast(15L * 60_000L)
        if (scheduler.getPendingJob(JOB_ID)?.intervalMillis == interval) return
        val job = JobInfo.Builder(JOB_ID, ComponentName(context, WorkspaceMaintenanceJob::class.java))
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
            .setPeriodic(interval)
            .build()
        if (scheduler.schedule(job) != JobScheduler.RESULT_SUCCESS) {
            MobileDiagnosticLog.record("workspace.maintenance.deferred")
        }
    }
}

class WorkspaceMaintenanceJob : JobService() {
    private val main = Handler(Looper.getMainLooper())
    private var active: JobParameters? = null
    private var timeout: Runnable? = null

    override fun onStartJob(params: JobParameters): Boolean {
        active = params
        fun finish() {
            main.post {
                if (active !== params) return@post
                timeout?.let(main::removeCallbacks); timeout = null
                active = null
                jobFinished(params, false)
            }
        }
        timeout = Runnable { cancelYichenWorkspaceMaintenance(); finish() }.also { main.postDelayed(it, 110_000L) }
        maintainYichenWorkspaceIfRunning { finish() }
        return true
    }

    override fun onStopJob(params: JobParameters): Boolean {
        if (active === params) {
            active = null
            cancelYichenWorkspaceMaintenance()
            timeout?.let(main::removeCallbacks); timeout = null
        }
        return false
    }
}
