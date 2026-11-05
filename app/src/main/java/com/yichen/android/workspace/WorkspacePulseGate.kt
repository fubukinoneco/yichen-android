package com.yichen.android.workspace

/** One physical batch and one coalesced, source-bound output wake; not a message queue. */
internal class WorkspacePulseGate<T : Any> {
    private var running = false
    private var output: T? = null

    @Synchronized fun beginBatch(): Boolean {
        if (running) return false
        running = true
        return true
    }

    @Synchronized fun requestOutput(ticket: T): Boolean {
        if (running) {
            output = ticket
            return false
        }
        running = true
        return true
    }

    // Reserve the follow-up before releasing the gate, so concurrent wakes cannot fall in a gap.
    @Synchronized fun finishBatch(): T? {
        check(running)
        val next = output
        output = null
        running = next != null
        return next
    }

    @Synchronized fun discardOutput() { output = null }
}
