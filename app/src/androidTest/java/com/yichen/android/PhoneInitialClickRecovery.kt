package com.yichen.android

import org.json.JSONObject

/** Only the initial synthetic count-zero click. No uncertain or dispatched action is replayable. */
internal class PhoneInitialClickRecovery {
    companion object {
        const val MAX_REOBSERVATIONS = 2
        fun explicitNoEffect(receipt: JSONObject): Boolean = receipt.length() == 2 &&
            receipt.opt("status") == "failed" && receipt.opt("error_code") == "ui_window_changed"
    }
    private val snapshots = mutableSetOf<String>()
    private val nodes = mutableSetOf<String>()
    var reobservations = 0
        private set

    fun requireFresh(snapshotRef: String, nodeRef: String) {
        check(snapshotRef.matches(Regex("ui-snapshot-[a-f0-9]{32}")) && nodeRef.matches(Regex("ui-node-[a-f0-9]{32}"))) {
            "phone_ui_fixture.initial_reference_invalid"
        }
        check(snapshotRef !in snapshots && nodeRef !in nodes) { "phone_ui_fixture.initial_reference_reused" }
        snapshots.add(snapshotRef); nodes.add(nodeRef)
    }

    fun admitReobservation(receipt: JSONObject): Boolean {
        if (!explicitNoEffect(receipt) || reobservations >= MAX_REOBSERVATIONS) return false
        reobservations++
        return true
    }
}
