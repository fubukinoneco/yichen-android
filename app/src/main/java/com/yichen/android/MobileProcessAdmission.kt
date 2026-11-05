package com.yichen.android

import android.os.Process
import java.util.UUID

/** A process-only gate. Activity recreation and login do not reset it. */
object MobileProcessAdmission {
    private val processId = Process.myPid()
    private val token = UUID.randomUUID().toString()
    private var installation: String? = null
    private var phase = "new"

    @Synchronized
    fun claim(binding: String): String {
        checkProcess()
        check(binding.isNotBlank() && binding.length <= 8192 && phase == "new") {
            "mobile.cold_start.admission_unavailable"
        }
        installation = binding
        phase = "admitting"
        return token
    }

    @Synchronized
    fun checkPending(proof: String, binding: String) {
        checkBound(proof, binding)
        check(phase == "admitting") { "mobile.cold_start.admission_not_pending" }
    }

    @Synchronized
    fun complete(proof: String, binding: String) {
        checkPending(proof, binding)
        phase = "ready"
    }

    @Synchronized
    fun checkReady(proof: String, binding: String) {
        checkBound(proof, binding)
        check(phase == "ready") { "mobile.cold_start.admission_not_ready" }
    }

    @Synchronized
    fun fail(proof: String) {
        checkProcess()
        check(proof == token && phase != "new") { "mobile.cold_start.admission_invalid" }
        phase = "failed"
    }

    private fun checkBound(proof: String, binding: String) {
        checkProcess()
        check(proof == token && binding == installation) { "mobile.cold_start.admission_mismatch" }
    }

    private fun checkProcess() {
        check(Process.myPid() == processId) { "mobile.cold_start.process_changed" }
    }
}
