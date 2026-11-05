package com.yichen.android

/** One transient UI confirmation, never a runtime or identity action. */
internal class RootBackConfirmation {
    private var firstBackAt: Long? = null

    fun request(nowElapsedMillis: Long): Boolean {
        val first = firstBackAt
        firstBackAt = null
        if (nowElapsedMillis < 0) return false
        if (first != null && nowElapsedMillis >= first && nowElapsedMillis - first <= WINDOW_MILLIS) return true
        firstBackAt = nowElapsedMillis
        return false
    }

    fun reset() { firstBackAt = null }

    companion object { const val WINDOW_MILLIS = 2000L }
}
