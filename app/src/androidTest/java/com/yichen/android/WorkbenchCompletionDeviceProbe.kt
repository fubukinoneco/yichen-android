package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Test-only scope/counts; exercises the real native callback, not a business task. */
internal object WorkbenchCompletionDeviceProbe {
    fun verify(activity: Activity, instrumentation: Instrumentation): JSONObject {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>()
            val error = AtomicReference<Throwable?>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (failure: Throwable) { error.set(failure) } }
            error.get()?.let { throw it }
            return result.get()
        }
        val first = MobileExecutionDemandProjection.Scope("TEST_ONLY_COMPLETION_A", 1)
        val second = MobileExecutionDemandProjection.Scope("TEST_ONLY_COMPLETION_B", 2)
        var scope: MobileExecutionDemandProjection.Scope? = first
        val drain = WorkbenchCompletionDrain()
        var completions = 0
        val port = main {
            MobileAutomaticTaskPort(activity,
                scope = { scope?.let { MobileAutomaticTaskAlarm.Scope("TEST_ONLY_COMPLETION", "TEST_ONLY_WORKSPACE") } },
                executionScope = { scope }, foreground = { false },
                onAlarm = {}, onInvalidated = {}, onStateChanged = {}, onWorkbenchCompletion = {
                    completions++
                    drain.request()
                })
        }
        check(port.publishWorkbenchCompletion(first.authSession, first.generation))
        main {
            check(completions == 1 && drain.pending && port.workbenchActiveRunCount() == 0)
            drain.finish(checkNotNull(drain.begin()), retry = false)
            check(!drain.pending)
        }
        check(!port.publishWorkbenchCompletion("TEST_ONLY_OLD", 0))
        main {
            check(completions == 1)
            check(port.publishWorkbenchCompletion(first.authSession, first.generation))
            // The real posted callback must recheck scope before accepting it.
            scope = second
        }
        main { check(completions == 1 && !drain.pending) }
        check(port.publishWorkbenchCompletion(second.authSession, second.generation))
        main { check(completions == 2 && drain.pending && port.originalActiveRunCount() == 0) }
        main {
            // Set only a test-owned in-memory projection, never arm/refresh an FGS.
            val field = MobileAutomaticTaskPort::class.java.getDeclaredField("demand").apply { isAccessible = true }
            val demand = field.get(port) as MobileExecutionDemandProjection
            demand.bind(second)
            check(demand.publishWorkbench(1, second))
        }
        check(port.publishWorkbenchCompletion(second.authSession, second.generation))
        main {
            check(completions == 3 && port.workbenchActiveRunCount() == 1)
            val ticket = checkNotNull(drain.begin())
            drain.clear()
            drain.finish(ticket, retry = false)
            check(!drain.pending)
            scope = null
        }
        check(!port.publishWorkbenchCompletion(second.authSession, second.generation))
        main { check(completions == 3) }
        return JSONObject().put("passed", true).put("coverage", "actual_native_completion_callback_test_only_scope")
            .put("zero_to_zero_delivered", true).put("stale_and_late_scope_rejected", true)
            .put("completion_did_not_change_physical_count", true).put("late_old_drain_ticket_ignored", true)
            .put("business_tasks", 0).put("model_calls", 0).put("fgs_or_alarm_started", false)
            .put("registered_identity_read", false)
    }
}
