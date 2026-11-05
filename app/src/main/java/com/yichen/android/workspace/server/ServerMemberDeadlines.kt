package com.yichen.android.workspace.server

/** Absolute process-owned deadlines. Publishing UI state never moves them. */
internal class ServerMemberDeadlines(private val clock: () -> Long) {
    var projectionAt = Long.MAX_VALUE
        private set
    var keepaliveAt = Long.MAX_VALUE
        private set
    var presenceAt = Long.MAX_VALUE
        private set
    var appearanceAt = Long.MAX_VALUE
        private set
    fun now() = clock()
    fun connect() {
        val now = now()
        projectionAt = now
        keepaliveAt = now + 60_000
        presenceAt = now
        appearanceAt = now
    }
    fun clear() { projectionAt = Long.MAX_VALUE; keepaliveAt = Long.MAX_VALUE; presenceAt = Long.MAX_VALUE; appearanceAt = Long.MAX_VALUE }
    fun shown() { projectionAt = minOf(projectionAt, now()) }
    fun projectionFinished(failures: Int) { projectionAt = now() + minOf(120_000L, 10_000L * (1L shl minOf(failures, 4))) }
    fun reserveKeepalive() { keepaliveAt = now() + 60_000 }
    fun reservePresence() { presenceAt = now() + 30_000 }
    fun appearanceFinished(failures: Int) { appearanceAt = now() + minOf(120_000L, 10_000L * (1L shl minOf(failures, 4))) }
    fun delay(until: Long) = (until - now()).coerceAtLeast(0)
}
