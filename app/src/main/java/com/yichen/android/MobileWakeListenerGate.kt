package com.yichen.android

/** Preserve the worker's exit reason across the main-thread handoff. */
internal class MobileWakeListenerGate(
    private val authorized: () -> Boolean,
    private val ownerIdle: () -> Boolean,
) {
    @Volatile var authorizationLost = false
        private set
    private var ownerPaused = false

    @Synchronized fun current(): Boolean {
        if (!authorized()) { authorizationLost = true; return false }
        if (authorizationLost || ownerPaused) return false
        if (!ownerIdle()) { ownerPaused = true; return false }
        return true
    }

    // Main can stop the port while native construction has not polled current().
    @Synchronized fun pauseForOwner() {
        if (!authorized()) authorizationLost = true else ownerPaused = true
    }

    @Synchronized fun pausedForOwner(): Boolean = ownerPaused && !authorizationLost && authorized()
}
