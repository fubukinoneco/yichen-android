package com.yichen.android.workspace.server

import org.json.JSONObject

internal interface ServerGuestControl {
    fun prepare(onReady: () -> Unit, onFailure: (String) -> Unit)
    fun call(operation: String, session: ServerMemberSession): JSONObject
}

internal enum class ServerGuestStatus(val wire: String? = null) {
    PREPARING, PREPARE_FAILED, STARTING, STOPPING,
    PROBE_FAILED("probe_failed"), PROFILE_FAILED("profile_failed"), STORAGE_FAILED("storage_failed"),
    REGISTRATION_FAILED("registration_failed"),
    ENABLED("enabled"), DISABLED("disabled"), IDLE("idle"), WORKING("working"), DRAINING("draining"),
    REVOKED("revoked"), BUSY("busy"), UNAVAILABLE("unavailable"), ACK_UNKNOWN("ack_unknown"),
    PUBLICATION_UNKNOWN("publication_unknown"), PUBLICATION_PARTIAL("publication_partial"),
    SOURCE_INVALID("source_invalid"), REGISTRATION_UNKNOWN("registration_unknown"),
    UNSUPPORTED("unsupported"), OUTPUT_UNSUPPORTED("output_unsupported"), BACKPRESSURE("backpressure"),
}

internal data class ServerGuestSnapshot(val selected: Boolean, val changeAllowed: Boolean,
    val status: ServerGuestStatus, val pendingCount: Int, val receivingPaused: Boolean)

/** Main-thread state attached to a single Human session; the owner supplies the only timer. */
internal class ServerMemberGuest(private val control: ServerGuestControl, private val scheduler: ServerMemberScheduler,
    private val now: () -> Long, private val changed: () -> Unit) {
    private enum class Operation(val key: String) { ENABLE("enable"), DISABLE("disable"), TICK("tick") }
    private class Binding(val session: ServerMemberSession) {
        @Volatile var retired = false
        var touched = false
    }
    private class Flight(val binding: Binding, val operation: Operation, val receiving: Boolean) {
        @Volatile var authenticationReplaced = false
    }
    private data class Receipt(val status: ServerGuestStatus, val enabled: Boolean, val draining: Boolean, val pending: Int) {
        companion object {
            fun parse(value: JSONObject): Receipt {
                require(value.length() == 6)
                val wire = value.opt("status") as? String
                val status = requireNotNull(ServerGuestStatus.entries.singleOrNull { wire != null && it.wire == wire })
                fun count(key: String): Int = when (val number = value.opt(key)) {
                    is Int -> number.also { require(it >= 0) }
                    is Long -> number.also { require(it in 0..Int.MAX_VALUE.toLong()) }.toInt()
                    else -> throw IllegalArgumentException("Invalid count")
                }
                count("accepted_count"); count("published_count")
                val enabled = requireNotNull(value.opt("enabled") as? Boolean)
                val draining = requireNotNull(value.opt("draining") as? Boolean)
                require(!(enabled && draining))
                return Receipt(status, enabled, draining, count("pending_count"))
            }
        }
    }

    private var binding: Binding? = null
    @Volatile private var flight: Flight? = null
    @Volatile private var receiving = false
    private var selected = false
    private var preparing: Any? = null
    private var status = ServerGuestStatus.DISABLED
    private var pendingCount = 0
    private var stopping = false
    private var unknownRegistration = false
    private var queued: Operation? = null
    private var queuedAt = Long.MAX_VALUE
    private var failures = 0

    val deadline: Long get() = if (flight == null) queuedAt else Long.MAX_VALUE
    fun snapshot(): ServerGuestSnapshot? = binding?.let {
        val command = if (queued == Operation.DISABLE) queued else flight?.operation ?: queued
        ServerGuestSnapshot(selected, !it.retired && preparing == null && !stopping && !unknownRegistration &&
            status != ServerGuestStatus.UNSUPPORTED &&
            command != Operation.ENABLE && command != Operation.DISABLE, status, pendingCount, selected && !receiving)
    }
    fun connect(session: ServerMemberSession) {
        val prior = binding?.session
        if (prior != null && prior.ownerHandle == session.ownerHandle && prior.epoch == session.epoch &&
            prior.nativeGeneration == session.nativeGeneration && prior.source == session.source) return
        disconnect()
        binding = Binding(session)
    }
    fun disconnect() {
        revoke(notify = false)
        binding = null
        reset()
    }
    private fun reset() {
        flight = null; selected = false; receiving = false; preparing = null; status = ServerGuestStatus.DISABLED; pendingCount = 0
        stopping = false; unknownRegistration = false; queued = null; queuedAt = Long.MAX_VALUE; failures = 0
    }
    fun authenticationReplaced(notify: Boolean = true) {
        if (binding?.retired != false) return
        flight?.authenticationReplaced = true
        // Renewal does not opt in a Human member or carry an unsent opt-in across generations.
        if (preparing != null || queued == Operation.ENABLE) {
            preparing = null; queued = null; queuedAt = Long.MAX_VALUE
            status = ServerGuestStatus.DISABLED
        }
        if (notify) changed()
    }
    fun revoke(notify: Boolean = true) {
        val old = binding?.takeUnless { it.retired } ?: return
        old.retired = true
        reset()
        status = ServerGuestStatus.REVOKED
        if (old.touched) scheduler.executeRetirement { control.call("revoke", old.session); Unit }
        if (notify) changed()
    }
    fun setEnabled(wanted: Boolean) {
        val scope = binding ?: return
        if (snapshot()?.changeAllowed != true || selected == wanted) return
        failures = 0
        if (!wanted) {
            receiving = false
            stopping = true
            status = ServerGuestStatus.STOPPING
            queue(Operation.DISABLE, 0)
            changed()
            return
        }
        val preparation = Any()
        preparing = preparation
        status = ServerGuestStatus.PREPARING
        changed()
        fun finishPreparation(ready: Boolean) {
            if (scope.retired || preparing !== preparation) return
            preparing = null
            if (ready) {
                status = ServerGuestStatus.STARTING
                queue(Operation.ENABLE, 0)
            } else {
                status = ServerGuestStatus.PREPARE_FAILED
            }
            changed()
        }
        if (scope.retired) return
        try { control.prepare({ finishPreparation(true) }, { finishPreparation(false) }) }
        catch (_: Exception) { finishPreparation(false) }
    }
    private fun queue(operation: Operation, delay: Long) { queued = operation; queuedAt = now() + delay }
    private fun backoff(): Long {
        failures = (failures + 1).coerceAtMost(6)
        return (1_000L shl failures).coerceAtMost(60_000L)
    }
    fun runDue() {
        val scope = binding?.takeUnless { it.retired } ?: return
        val operation = queued ?: return
        if (now() < deadline) return
        val work = Flight(scope, operation, operation == Operation.TICK && receiving)
        flight = work
        queued = null; queuedAt = Long.MAX_VALUE
        scope.touched = true
        scheduler.executeGuest({
            check(!scope.retired && flight === work && !work.authenticationReplaced && (!work.receiving || receiving))
            Receipt.parse(control.call(operation.key, scope.session))
        }, { result -> complete(work, result.getOrNull()) }, { complete(work, null) })
        changed()
    }
    private fun complete(work: Flight, receipt: Receipt?) {
        if (work.binding.retired || flight !== work) return
        flight = null
        if (receipt?.status == ServerGuestStatus.REVOKED) { revoke(); return }
        // A user stop supersedes an older tick, but still waits for the same serialized lane.
        if (work.operation == Operation.TICK && queued == Operation.DISABLE) { changed(); return }
        if (work.authenticationReplaced) {
            // The native relay must renew its own proof; old results cannot change this switch.
            if (work.operation == Operation.TICK) queue(Operation.TICK, backoff())
            else {
                unknownRegistration = true
                status = ServerGuestStatus.REGISTRATION_UNKNOWN
            }
            changed()
            return
        }
        if (receipt == null) {
            if (work.operation == Operation.TICK) {
                if (!unknownRegistration) status = ServerGuestStatus.UNAVAILABLE
                queue(Operation.TICK, backoff())
            } else {
                // A discarded/invalid reply is not proof that a registration mutation did not run.
                unknownRegistration = true
                status = ServerGuestStatus.REGISTRATION_UNKNOWN
            }
            changed()
            return
        }
        if (receipt.status == ServerGuestStatus.BUSY || receipt.status == ServerGuestStatus.UNAVAILABLE ||
            receipt.status == ServerGuestStatus.PROBE_FAILED || receipt.status == ServerGuestStatus.PROFILE_FAILED ||
            receipt.status == ServerGuestStatus.STORAGE_FAILED || receipt.status == ServerGuestStatus.REGISTRATION_FAILED) {
            if (!unknownRegistration) status = receipt.status
            if (work.operation == Operation.TICK) queue(Operation.TICK, backoff())
            else {
                stopping = false
                // Only an explicit local stop proof permits draining. Never repeat the switch mutation.
                if (work.operation == Operation.DISABLE && !receipt.enabled && receipt.draining) {
                    pendingCount = receipt.pending
                    queue(Operation.TICK, backoff())
                }
            }
            changed()
            return
        }
        if (receipt.status == ServerGuestStatus.UNSUPPORTED) {
            revoke(notify = false)
            status = ServerGuestStatus.UNSUPPORTED
            changed()
            return
        }
        pendingCount = receipt.pending
        if (receipt.status == ServerGuestStatus.REGISTRATION_UNKNOWN) {
            unknownRegistration = true
            status = receipt.status
        }
        if (unknownRegistration) {
            // Only a proven stopped receiver can drain after an uncertain registration.
            if (!receiving && !receipt.enabled && receipt.draining) queue(Operation.TICK, backoff())
            changed()
            return
        }
        if (work.operation == Operation.TICK && selected && !work.receiving) {
            // A failed remote stop still needs a user action, even after the last ACKed reply.
            if (receipt.enabled) { revoke(); return }
            status = ServerGuestStatus.REGISTRATION_FAILED
            if (receipt.draining) queue(Operation.TICK, backoff())
            changed()
            return
        }
        if (work.operation == Operation.TICK && selected != receipt.enabled) {
            revoke()
            return
        }
        if (work.operation == Operation.DISABLE && receipt.enabled) {
            unknownRegistration = true; status = ServerGuestStatus.REGISTRATION_UNKNOWN
            changed()
            return
        }
        if (work.operation != Operation.TICK) {
            selected = receipt.enabled
            receiving = receipt.enabled
        }
        status = receipt.status
        stopping = receipt.draining
        if (receipt.enabled || receipt.draining) {
            val delay = when (status) {
                ServerGuestStatus.ACK_UNKNOWN, ServerGuestStatus.PUBLICATION_UNKNOWN, ServerGuestStatus.SOURCE_INVALID,
                ServerGuestStatus.BACKPRESSURE -> backoff()
                ServerGuestStatus.IDLE -> 8_000L
                else -> 2_000L
            }
            if (status != ServerGuestStatus.ACK_UNKNOWN && status != ServerGuestStatus.PUBLICATION_UNKNOWN &&
                status != ServerGuestStatus.SOURCE_INVALID && status != ServerGuestStatus.BACKPRESSURE) failures = 0
            queue(Operation.TICK, delay)
        }
        changed()
    }
}
