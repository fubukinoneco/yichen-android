package com.yichen.android

import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit

internal enum class MobileBridgeLane {
    BEICHEN, SPEECH_INPUT, USER_ATTACHMENT_IMPORT, LOCAL_METADATA, BEICHEN_CHANNELS, WORKBENCH_CHANNELS,
    WORKBENCH_CONTROL, WORKBENCH_EXECUTION, WORKBENCH_MAINTENANCE, RESPONSE_ATTACHMENT_EXPORT, IDENTITY,
    SERVER_MEMBER_CONTROL, SERVER_MEMBER_MAINTENANCE, SERVER_MEMBER_APPEARANCE, SERVER_MEMBER_GUEST,
}

/** Bounded per-domain FIFO queues. A blocked execution cannot occupy a metadata worker. */
internal class MobileBridgeRequestQueues(private val capacity: Int = 64) {
    private val executors = mutableMapOf<MobileBridgeLane, ThreadPoolExecutor>()

    init { require(capacity > 0) }

    @Synchronized fun execute(lane: MobileBridgeLane, action: Runnable) {
        val executor = executors.getOrPut(lane) {
            ThreadPoolExecutor(1, 1, 30L, TimeUnit.SECONDS, ArrayBlockingQueue(capacity),
                { runnable -> Thread(runnable, "yichen-${lane.name.lowercase()}") },
                ThreadPoolExecutor.AbortPolicy()).apply { allowCoreThreadTimeOut(true) }
        }
        executor.execute(action)
    }

    @Synchronized fun retireIdle() {
        val idle = executors.filterValues { it.activeCount == 0 && it.queue.isEmpty() }
        idle.forEach { (lane, executor) -> executor.shutdown(); executors.remove(lane) }
    }

    @Synchronized fun shutdownAfterDraining() {
        executors.values.forEach { it.shutdown() }
        executors.clear()
    }

    companion object {
        fun laneFor(module: String, operation: String, controlOperation: String = ""): MobileBridgeLane = when (module) {
            "channels", "beichen_channels" -> MobileBridgeLane.BEICHEN_CHANNELS
            "workbench_channels" -> MobileBridgeLane.WORKBENCH_CHANNELS
            "workbench" -> if (operation == "maintenance.run") MobileBridgeLane.WORKBENCH_MAINTENANCE
                else if (operation == "control.invoke" &&
                controlOperation in setOf("llm.control.task.cancel", "llm.control.task.fuse", "llm.control.diagnostics.capture"))
                MobileBridgeLane.WORKBENCH_EXECUTION else MobileBridgeLane.WORKBENCH_CONTROL
            "inspiration" -> MobileBridgeLane.WORKBENCH_EXECUTION
            "formal_memory" -> if (operation in setOf("enqueue", "advance", "recover")) MobileBridgeLane.BEICHEN
                else MobileBridgeLane.LOCAL_METADATA
            else -> MobileBridgeLane.LOCAL_METADATA
        }
    }
}

/** Submission and response fencing only; native authorization remains the effects authority. */
internal class MobileBridgeScopeFence {
    data class Scope(val session: String, val generation: Long)
    data class Ticket(val epoch: Long, val scope: Scope)
    private var scope: Scope? = null
    private var epoch = 0L

    @Synchronized fun bind(value: Scope?) {
        if (scope == value) return
        scope = value
        epoch++
    }

    @Synchronized fun invalidate() { scope = null; epoch++ }
    @Synchronized fun capture(): Ticket? = scope?.let { Ticket(epoch, it) }
    @Synchronized fun accepts(ticket: Ticket?) = ticket != null && ticket.epoch == epoch && ticket.scope == scope
}
