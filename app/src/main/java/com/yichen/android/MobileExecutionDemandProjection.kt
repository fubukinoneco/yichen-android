package com.yichen.android

/** Scoped execution counts and separate maintenance retention, never a task ledger. */
internal class MobileExecutionDemandProjection {
    data class Scope(val authSession: String, val generation: Long)
    private var scope: Scope? = null
    private var beichen = 0
    private var workbench = 0
    private var maintenance = false

    @Synchronized fun bind(value: Scope?) {
        if (scope == value) return
        scope = value
        beichen = 0
        workbench = 0
        maintenance = false
    }

    @Synchronized fun publishBeichen(activeCount: Int, expected: Scope, maintenancePending: Boolean = false): Boolean {
        require(activeCount in 0..100_000)
        if (scope == null || scope != expected) return false
        beichen = activeCount
        maintenance = maintenancePending
        return true
    }

    @Synchronized fun publishWorkbench(activeCount: Int, expected: Scope): Boolean {
        require(activeCount in 0..100_000)
        if (scope == null || scope != expected) return false
        workbench = activeCount
        return true
    }

    @Synchronized fun beichenCount(): Int = if (scope == null) 0 else beichen
    @Synchronized fun workbenchCount(): Int = if (scope == null) 0 else workbench
    @Synchronized fun totalCount(): Int = if (scope == null) 0 else beichen + workbench
    @Synchronized fun maintenancePending(): Boolean = scope != null && maintenance
}
