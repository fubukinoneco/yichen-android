package com.yichen.android

/** Main-thread completion edges; never contribute to a physical execution lease. */
internal class WorkbenchCompletionDrain(private val maxAttempts: Int = 3) {
    private var requested = 0L
    private var consumed = 0L
    private var active: Long? = null
    private var attempts = 0
    var paused = false
        private set
    val pending: Boolean get() = requested > consumed

    init { require(maxAttempts > 0) }

    fun request() { requested++ }

    fun begin(): Long? {
        if (!pending || paused || active != null) return null
        return requested.also { active = it }
    }

    fun finish(ticket: Long, retry: Boolean) {
        if (active != ticket) return
        active = null
        if (retry) {
            attempts++
            paused = attempts >= maxAttempts
        } else {
            consumed = ticket
            attempts = 0
        }
    }

    fun fail(ticket: Long) {
        if (active != ticket) return
        active = null
        paused = true
    }

    fun retry() { paused = false; attempts = 0 }

    fun clear() {
        // Advance rather than reuse a ticket from a previous identity.
        requested++
        consumed = requested
        active = null
        attempts = 0
        paused = false
    }
}
