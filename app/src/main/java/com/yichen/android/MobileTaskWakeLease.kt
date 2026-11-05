package com.yichen.android

import android.content.Context
import android.os.Handler
import android.os.PowerManager

/** One finite native lease. Positive activity projections cannot extend it. */
internal class MobileTaskWakeLease(
    private val acquire: (Long) -> Unit,
    private val held: () -> Boolean,
    private val release: () -> Unit,
    private val schedule: (Runnable, Long) -> Unit,
    private val cancel: (Runnable) -> Unit,
    private val expired: () -> Unit,
) {
    private var started = false
    private var closed = false
    private var timeout: Runnable? = null

    fun acquireOnce(millis: Long): Boolean {
        require(millis > 0)
        if (started || closed) return false
        try {
            acquire(millis)
            started = true
            val task = Runnable {
                if (!closed) {
                    closed = true
                    timeout = null
                    try { if (held()) release() } finally { expired() }
                }
            }
            timeout = task
            schedule(task, millis)
        } catch (error: Exception) {
            close()
            throw error
        }
        return true
    }

    fun close() {
        if (closed) return
        closed = true
        timeout?.let(cancel)
        timeout = null
        if (held()) release()
    }

    companion object {
        const val HANDOFF_MS = 10_000L
        const val RECOVERY_MS = 120_000L
        const val EXECUTION_MS = 60 * 60_000L

        fun native(context: Context, handler: Handler, tag: String, expired: () -> Unit): MobileTaskWakeLease {
            val lock = requireNotNull(context.getSystemService(PowerManager::class.java))
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "com.yichen.android:$tag")
            lock.setReferenceCounted(false)
            return MobileTaskWakeLease({ lock.acquire(it) }, { lock.isHeld }, { lock.release() },
                { task, delay -> handler.postDelayed(task, delay) }, { handler.removeCallbacks(it) }, expired)
        }
    }
}
