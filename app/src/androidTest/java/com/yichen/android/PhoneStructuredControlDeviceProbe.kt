package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.content.ComponentName
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ResultReceiver
import android.os.SystemClock
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicInteger
import org.json.JSONObject

/** Only the synthetic close button's two observed exact labels are aliases. */
internal fun phoneFixtureLabelMatches(actual: Any?, target: String): Boolean = actual == target ||
    target == "Fixture close dialog" && actual == "FIXTURE CLOSE DIALOG"

/** Real service against a separate, synthetic test-APK Activity. No production authority or model calls. */
internal object PhoneStructuredControlDeviceProbe {
    fun verify(hostActivity: Activity, instrumentation: Instrumentation, report: JSONObject, diagnosticOnly: Boolean = false) {
        check(Looper.myLooper() != Looper.getMainLooper())
        val nonce = UUID.randomUUID().toString().replace("-", "")
        val events = ConcurrentHashMap<String, Boolean>()
        val frameGeneration = AtomicLong(-1)
        val eventFrames = ConcurrentHashMap<String, Long>()
        val dialogOpenedCount = AtomicInteger(0)
        val effectCounts = ConcurrentHashMap<String, AtomicInteger>().apply { put("dialog_opened", dialogOpenedCount) }
        val receiver = object : ResultReceiver(Handler(Looper.getMainLooper())) {
            override fun onReceiveResult(resultCode: Int, resultData: Bundle?) {
                if (resultData?.getString("nonce") == nonce) {
                    val event = resultData.getString("event").orEmpty()
                    if (event == "closed" || event == "frame_commit_unavailable" || resultData.getBoolean("fixture_frame_committed")) {
                        events[event] = resultData.getBoolean("verified")
                        if (resultData.getBoolean("verified")) effectCounts.computeIfAbsent(event) { AtomicInteger(0) }.incrementAndGet()
                        if (resultData.getBoolean("fixture_frame_committed")) {
                            val generation = resultData.getLong("frame_generation")
                            frameGeneration.set(generation)
                            if (resultData.getBoolean("verified")) {
                                eventFrames[event] = generation
                            }
                        }
                    }
                }
            }
        }
        val session = "test-only-structured-$nonce"
        val run = "test-only-structured-run-$nonce"
        val alive = AtomicBoolean(true)
        val port = MobileDeviceControlPort({ alive.get() }, { session })
        val result = JSONObject().put("test_only", true).put("model_calls", 0).put("registered_identity", false)
            .put("original_authorizer_verified", false).put("cross_package_fixture", true)
        report.put("phone_structured_control_system", result)
        val windowEvents = PhoneUiReferenceDiagnostics.WindowEvents(instrumentation)
        val callTimeline = org.json.JSONArray()
        val readRecoveries = org.json.JSONArray()
        val fixedClickReceipts = org.json.JSONArray()
        var actionReobservations = 0
        var noEffectRefusals = 0
        var supplementaryReads = 0
        var rootWindowId = -1
        result.put("post_action_read_recoveries", readRecoveries).put("supplementary_observation_reads", 0)
            .put("supplementary_read_budget", PhoneCompletedActionReadRecovery.MAX_TOTAL_READS)
            .put("fixed_click_receipts", fixedClickReceipts).put("action_reobservations", 0).put("no_effect_action_refusals", 0)
            .put("action_reobservation_budget", PhoneFixtureClickRecovery.MAX_TOTAL_REOBSERVATIONS)
        fun receiptMetadata(operation: String, receipt: JSONObject): JSONObject {
            fun code(value: JSONObject?, key: String) = value?.optString(key).orEmpty()
                .takeIf { it.matches(Regex("[A-Za-z0-9_.:-]{1,160}")) } ?: "absent"
            val output = receipt.optJSONObject("output")
            val action = output?.optJSONObject("action_result")
            val observation = output?.optJSONObject("observation")
            val observed = observation?.optJSONObject("output") ?: output
            val pkg = observed?.optJSONObject("window")?.optString("package_name")
            return JSONObject().put("operation", operation).put("status", code(receipt, "status")).put("error_code", code(receipt, "error_code"))
                .put("action_status", code(action, "status")).put("action_error_code", code(action, "error_code"))
                .put("observation_status", code(observation, "status")).put("observation_error_code", code(observation, "error_code"))
                .put("window_package", if (pkg == instrumentation.context.packageName) pkg else "outside_fixed_fixture_or_absent")
                .put("node_count", observed?.optJSONArray("nodes")?.length() ?: -1)
        }
        fun call(operation: String, args: JSONObject = JSONObject()): JSONObject {
            val started = SystemClock.uptimeMillis()
            try {
                val receipt = JSONObject(port.agentControlJson(session, run, operation, args.toString()))
                result.put("last_receipt_metadata", receiptMetadata(operation, receipt))
                return receipt
            } finally {
                if (callTimeline.length() < 48) callTimeline.put(JSONObject().put("operation", operation)
                    .put("started_uptime_ms", started).put("returned_uptime_ms", SystemClock.uptimeMillis()))
            }
        }
        fun awaitEvent(event: String, end: Long = SystemClock.elapsedRealtime() + 5000) {
            while (events[event] == null && events["frame_commit_unavailable"] == null && SystemClock.elapsedRealtime() < end) SystemClock.sleep(30)
            check(events["frame_commit_unavailable"] != false) { "phone_ui_fixture.hardware_frame_commit_required" }
            check(events[event] == true) { "phone_ui_fixture.event_missing:$event" }
        }
        fun awaitSceneAfter(generation: Long, end: Long) {
            while (frameGeneration.get() <= generation && events["frame_commit_unavailable"] == null && SystemClock.elapsedRealtime() < end) SystemClock.sleep(30)
            check(events["frame_commit_unavailable"] != false) { "phone_ui_fixture.hardware_frame_commit_required" }
            check(frameGeneration.get() > generation) { "phone_ui_fixture.scene_frame_missing" }
            result.put("last_window_readiness", FixtureWindowReadiness.await(instrumentation, end))
        }
        fun observe(): JSONObject {
            val receipt = call("ui_observe")
            check(receipt.optString("status") == "succeeded") { "phone_ui_fixture.observe:${receipt.optString("error_code")}" }
            return receipt.getJSONObject("output")
        }
        fun action(snapshot: JSONObject, label: String, operation: String = "click", text: String? = null): JSONObject {
            val nodes = snapshot.getJSONArray("nodes")
            val matches = (0 until nodes.length()).map { nodes.getJSONObject(it) }.filter { phoneFixtureLabelMatches(it.getString("label"), label) }
            check(matches.size == 1) { "phone_ui_fixture.unique_target_missing" }
            return JSONObject().put("snapshot_ref", snapshot.getString("snapshot_ref"))
                .put("node_ref", matches.single().getString("node_ref")).put("action", operation).apply { if (text != null) put("text", text) }
        }
        fun acceptedAction(receipt: JSONObject): JSONObject {
            check(receipt.optString("status") == "succeeded") { "phone_ui_fixture.action:${receipt.optString("error_code")}" }
            val output = receipt.getJSONObject("output")
            check(output.getJSONObject("action_result").optString("status") == "succeeded")
            check(!output.getBoolean("retry_allowed"))
            return output
        }
        fun performed(args: JSONObject): JSONObject = acceptedAction(call("ui_action", args))
        fun awaitReadWindow(event: String, popup: Boolean, deadline: Long): JSONObject {
            awaitEvent(event, deadline)
            val generation = checkNotNull(eventFrames[event]) { "phone_ui_fixture.read_frame_missing" }
            while (SystemClock.elapsedRealtime() < deadline) {
                check(frameGeneration.get() == generation) { "phone_ui_fixture.read_scene_changed" }
                val window = FixtureWindowReadiness.await(instrumentation, deadline)
                check(frameGeneration.get() == generation && eventFrames[event] == generation && events[event] == true) {
                    "phone_ui_fixture.read_scene_changed"
                }
                if (PhoneCompletedActionReadRecovery.windowMatches(rootWindowId, window.getInt("window_id"), popup)) {
                    return window.put("fixture_frame_generation", generation).put("expected_popup", popup)
                }
                val remaining = deadline - SystemClock.elapsedRealtime()
                if (remaining > 0) SystemClock.sleep(minOf(25L, remaining))
            }
            error("phone_ui_fixture.expected_read_window_not_ready")
        }
        fun afterActionRead(completedAction: JSONObject, originalObservation: JSONObject, event: String,
            popup: Boolean, origin: String, requiredTarget: String? = null): JSONObject {
            val deadline = SystemClock.elapsedRealtime() + 5000
            val budget = PhoneCompletedActionReadRecovery(requiredTarget, event, popup, rootWindowId,
                if (requiredTarget == null) null else eventFrames[event])
            val originalReason = budget.reason(originalObservation) ?: return originalObservation
            val reads = org.json.JSONArray()
            val record = JSONObject().put("event", event).put("origin", origin).put("reason", originalReason)
                .put("original_action_receipt", completedAction).put("original_observation", originalObservation)
                .put("original_observation_replaced", false).put("action_replayed", false).put("subsequent_reads", reads)
            if (requiredTarget != null) record.put("required_target", requiredTarget)
                .put("original_target_match_count", budget.targetMatchCount(originalObservation) ?: JSONObject.NULL)
            readRecoveries.put(record)
            var observation = originalObservation
            while (budget.reads < PhoneCompletedActionReadRecovery.MAX_READS_PER_OBSERVATION) {
                val reason = checkNotNull(budget.reason(observation))
                check(budget.admit(completedAction, observation, supplementaryReads, SystemClock.elapsedRealtime(), deadline)) {
                    "phone_ui_fixture.post_read_not_recoverable_or_budget_exhausted"
                }
                val window = awaitReadWindow(event, popup, deadline)
                budget.confirmTargetReadWindow(window, events[event] == true, eventFrames[event], frameGeneration.get())
                check(SystemClock.elapsedRealtime() < deadline) { "phone_ui_fixture.post_read_deadline_exceeded" }
                record.put("confirmed_read_window", window)
                val started = SystemClock.uptimeMillis()
                val read = JSONObject().put("read_index", ++supplementaryReads).put("started_uptime_ms", started)
                    .put("reason", reason).put("confirmed_read_window", window)
                if (requiredTarget != null) read.put("target_match_count_before", budget.targetMatchCount(observation) ?: JSONObject.NULL)
                reads.put(read)
                result.put("supplementary_observation_reads", supplementaryReads)
                val receipt = try { call("ui_observe") } finally {
                    val returned = SystemClock.uptimeMillis()
                    read.put("returned_uptime_ms", returned).put("elapsed_ms", returned - started)
                }
                read.put("receipt_metadata", receiptMetadata("ui_observe", receipt)).put("observation_receipt", receipt)
                if (receipt.length() == 2 && receipt.has("status") && receipt.has("error_code")) read.put("native_failed_read_receipt", receipt)
                check(SystemClock.elapsedRealtime() < deadline) { "phone_ui_fixture.post_read_deadline_exceeded" }
                budget.confirmTargetReadWindow(window, events[event] == true, eventFrames[event], frameGeneration.get())
                if (PhoneCompletedActionReadRecovery.transientRead(receipt)) { observation = receipt; continue }
                if (receipt.optString("status") == "succeeded") {
                    val body = checkNotNull(receipt.optJSONObject("output")) { "phone_ui_fixture.read_output_missing" }
                    val observed = body.optJSONObject("window")
                    check(observed?.optString("package_name") == instrumentation.context.packageName &&
                        observed?.optInt("window_id", -1) == window.getInt("window_id")) { "phone_ui_fixture.post_read_wrong_window" }
                }
                if (requiredTarget != null) read.put("target_match_count_after", budget.targetMatchCount(receipt) ?: JSONObject.NULL)
                if (budget.reason(receipt) != null) { observation = receipt; continue }
                record.put("returned_subsequent_read", true)
                return receipt
            }
            error("phone_ui_fixture.post_read_budget_exhausted")
        }
        fun postObservation(output: JSONObject, event: String, popup: Boolean, requiredTarget: String? = null): JSONObject = afterActionRead(
            output.getJSONObject("action_result"), checkNotNull(output.optJSONObject("observation")) { "phone_ui_fixture.observation_receipt_missing" },
            event, popup, "original_combined_post_observation", requiredTarget)
        fun observedBody(observation: JSONObject): JSONObject {
            check(observation.optString("status") == "succeeded") { "phone_ui_fixture.observation_failed:" + observation.optString("error_code") }
            return checkNotNull(observation.optJSONObject("output")) { "phone_ui_fixture.observation_output_missing" }
        }
        fun retainNoEffect(attempt: JSONObject, receipt: JSONObject) {
            if (PhoneInitialClickRecovery.explicitNoEffect(receipt)) {
                attempt.put("no_effect_receipt", receipt)
                result.put("no_effect_action_refusals", ++noEffectRefusals)
            }
        }
        fun clicked(initial: JSONObject, label: String, beforeEvent: String, completedEvent: String, popupBefore: Boolean): JSONObject {
            check(PhoneFixtureClickRecovery.allowed(label, completedEvent)) { "phone_ui_fixture.fixed_click_pair_required" }
            val budget = PhoneFixtureClickRecovery()
            val attempts = org.json.JSONArray()
            val record = JSONObject().put("target", label).put("completion_event", completedEvent).put("attempts", attempts)
            fixedClickReceipts.put(record)
            var current = initial
            while (attempts.length() < PhoneFixtureClickRecovery.MAX_ATTEMPTS) {
                check(!events.containsKey(completedEvent)) { "phone_ui_fixture.fixed_click_effect_already_observed" }
                val args = action(current, label)
                budget.requireFresh(args.getString("snapshot_ref"), args.getString("node_ref"))
                val started = SystemClock.uptimeMillis()
                val receipt = call("ui_action", args)
                val attempt = JSONObject().put("snapshot_ref", args.getString("snapshot_ref")).put("node_ref", args.getString("node_ref"))
                    .put("started_uptime_ms", started).put("returned_uptime_ms", SystemClock.uptimeMillis())
                    .put("receipt_metadata", receiptMetadata("ui_action", receipt))
                attempts.put(attempt)
                retainNoEffect(attempt, receipt)
                if (receipt.optString("status") == "succeeded") {
                    val output = acceptedAction(receipt)
                    awaitEvent(completedEvent)
                    check(effectCounts[completedEvent]?.get() == 1) { "phone_ui_fixture.fixed_click_effect_not_exactly_once" }
                    record.put("effect_event_count", effectCounts[completedEvent]?.get()).put("zero_refusal_sample", budget.reobservations == 0)
                    return output
                }
                check(budget.admitReobservation(receipt, actionReobservations)) { "phone_ui_fixture.fixed_click_not_recoverable_or_budget_exhausted" }
                val deadline = SystemClock.elapsedRealtime() + 5000
                val window = awaitReadWindow(beforeEvent, popupBefore, deadline)
                result.put("action_reobservations", ++actionReobservations)
                current = observe()
                check(current.getJSONObject("window").getString("package_name") == instrumentation.context.packageName &&
                    current.getJSONObject("window").getInt("window_id") == window.getInt("window_id")) { "phone_ui_fixture.fixed_click_reobserve_wrong_window" }
                check(SystemClock.elapsedRealtime() < deadline) { "phone_ui_fixture.fixed_click_reobserve_deadline_exceeded" }
                attempt.put("fresh_snapshot_ref", current.getString("snapshot_ref")).put("read_window", window)
            }
            error("phone_ui_fixture.fixed_click_budget_exhausted")
        }
        var fixtureStarted = false
        try {
            val host = call("ui_observe")
            check(host.optString("error_code") == "ui_host_window_protected")
            result.put("host_permission_ui_not_exposed", true)
            val intent = Intent().setComponent(ComponentName(instrumentation.context.packageName, PhoneUiFixtureActivity::class.java.name))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra("synthetic_install", true)
                .putExtra("fixture_nonce", nonce).putExtra("fixture_receiver", receiver)
            val startDeadline = SystemClock.elapsedRealtime() + 5000
            instrumentation.context.startActivity(intent); fixtureStarted = true
            awaitEvent("ready", startDeadline)
            val initialWindow = FixtureWindowReadiness.await(instrumentation, startDeadline)
            rootWindowId = initialWindow.getInt("window_id")
            result.put("initial_window_readiness", initialWindow)
            var snapshot = observe()
            check(snapshot.getJSONObject("window").getString("package_name") == instrumentation.context.packageName)
            if (diagnosticOnly) {
                result.put("diagnostic_only", true).put("passed", false).put("publication_eligible", false)
                val first = PhoneUiReferenceDiagnostics.cached(instrumentation, snapshot.getString("snapshot_ref"))
                val secondSnapshot = observe()
                val second = PhoneUiReferenceDiagnostics.cached(instrumentation, secondSnapshot.getString("snapshot_ref"))
                result.put("consecutive_observe_cache_difference", PhoneUiReferenceDiagnostics.difference(first, second))
                    .put("diagnostic_completed", true).put("actions_submitted", 0)
                return
            }
            val recovery = PhoneInitialClickRecovery()
            val initialReceipts = org.json.JSONArray()
            result.put("initial_action_receipts", initialReceipts).put("initial_reobservations", 0)
                .put("initial_reobservation_attempts", 0).put("initial_action_attempts", 0)
            var initialOutput: JSONObject? = null
            var successfulArgs: JSONObject? = null
            var initialCache = PhoneUiReferenceDiagnostics.cached(instrumentation, snapshot.getString("snapshot_ref"))
            while (initialOutput == null) {
                check(!events.containsKey("click_count_one")) { "phone_ui_fixture.initial_click_already_observed" }
                check(snapshot.getJSONObject("window").getString("package_name") == instrumentation.context.packageName)
                val args = action(snapshot, "Fixture count 0")
                recovery.requireFresh(args.getString("snapshot_ref"), args.getString("node_ref"))
                val started = SystemClock.uptimeMillis()
                val receipt = call("ui_action", args)
                val attempt = JSONObject().put("attempt", initialReceipts.length() + 1).put("target", "Fixture count 0")
                    .put("snapshot_ref", args.getString("snapshot_ref")).put("node_ref", args.getString("node_ref"))
                    .put("started_uptime_ms", started).put("returned_uptime_ms", SystemClock.uptimeMillis())
                    .put("receipt_metadata", receiptMetadata("ui_action", receipt))
                // Exact native refusals have only these two original fields; retain every one, including budget exhaustion.
                retainNoEffect(attempt, receipt)
                initialReceipts.put(attempt)
                result.put("initial_action_attempts", initialReceipts.length())
                if (receipt.optString("status") == "succeeded") {
                    initialOutput = acceptedAction(receipt)
                    successfulArgs = args
                } else {
                    check(recovery.admitReobservation(receipt)) { "phone_ui_fixture.initial_action_not_recoverable:" + receipt.optString("error_code") }
                    result.put("initial_reobservation_attempts", recovery.reobservations)
                    result.put("action_reobservations", ++actionReobservations)
                    snapshot = observe()
                    val refreshed = PhoneUiReferenceDiagnostics.cached(instrumentation, snapshot.getString("snapshot_ref"))
                    attempt.put("subsequent_observe_cache_difference", PhoneUiReferenceDiagnostics.difference(initialCache, refreshed,
                        firstReferenceConsumedByAction = true))
                        .put("comparison_timing", "cache_before_refused_action_vs_cache_from_subsequent_real_observe")
                    initialCache = refreshed
                    result.put("initial_reobservations", recovery.reobservations)
                }
            }
            val oldArgs = checkNotNull(successfulArgs)
            var output = checkNotNull(initialOutput)
            awaitEvent("click_count_one")
            check(effectCounts["click_count_one"]?.get() == 1) { "phone_ui_fixture.initial_click_effect_not_exactly_once" }
            result.put("initial_click_count_one_verified", true).put("initial_zero_refusal_sample", recovery.reobservations == 0)
            snapshot = observedBody(postObservation(output, "click_count_one", popup = false))
            check(call("ui_action", oldArgs).optString("error_code") == "ui_snapshot_expired")
            result.put("actual_single_node_click", true).put("consumed_reference_not_replayed", true)
            output = clicked(snapshot, "Fixture dialog", "click_count_one", "dialog_opened", popupBefore = false)
            check(dialogOpenedCount.get() == 1) { "phone_ui_fixture.dialog_opened_more_than_once" }
            snapshot = observedBody(postObservation(output, "dialog_opened", popup = true, requiredTarget = "Fixture close dialog"))
            output = clicked(snapshot, "Fixture close dialog", "dialog_opened", "dialog_closed", popupBefore = true)
            snapshot = observedBody(postObservation(output, "dialog_closed", popup = false))
            check(dialogOpenedCount.get() == 1) { "phone_ui_fixture.dialog_opened_more_than_once" }
            result.put("dynamic_dialog_reobserved", true).put("dialog_opened_exactly_once", true)
            output = performed(action(snapshot, "Fixture note", "input_text", "typed")); awaitEvent("input_inserted")
            check(output.getJSONObject("action_result").getJSONObject("output").getBoolean("focus_requested"))
            check(!output.getJSONObject("action_result").getJSONObject("output").getBoolean("field_content_verified"))
            snapshot = observedBody(postObservation(output, "input_inserted", popup = false))
            result.put("actual_focus_and_cursor_insert", true).put("no_implicit_submit", !events.containsKey("unexpected_submit"))
            output = clicked(snapshot, "Fixture private", "input_inserted", "private_opened", popupBefore = false)
            val denied = postObservation(output, "private_opened", popup = true)
            check(denied.optString("error_code") == "ui_sensitive_window" && !denied.has("output"))
            result.put("successful_action_separate_from_sensitive_observation", true).put("sensitive_structure_body_absent", true)
            var beforeFrame = frameGeneration.get(); var backDeadline = SystemClock.elapsedRealtime() + 5000
            var backReceipt = call("back")
            check(backReceipt.optString("status") == "succeeded"); awaitSceneAfter(beforeFrame, backDeadline)
            snapshot = observedBody(afterActionRead(backReceipt, call("ui_observe"), "scene_ready", false, "separate_read_after_completed_back"))
            output = clicked(snapshot, "Fixture canvas", "scene_ready", "canvas_opened", popupBefore = false)
            val canvas = postObservation(output, "canvas_opened", popup = true)
            check(canvas.optString("status") == "succeeded" || canvas.optString("error_code") == "ui_semantics_unavailable")
            val image = call("screenshot")
            check(image.optString("status") == "succeeded" && image.getJSONObject("output").optString("mime_type") == "image/jpeg")
            result.put("canvas_visual_available_without_node_body", true)
            beforeFrame = frameGeneration.get(); backDeadline = SystemClock.elapsedRealtime() + 5000
            backReceipt = call("back")
            check(backReceipt.optString("status") == "succeeded"); awaitSceneAfter(beforeFrame, backDeadline)
            snapshot = observedBody(afterActionRead(backReceipt, call("ui_observe"), "scene_ready", false, "separate_read_after_completed_back"))
            clicked(snapshot, "Fixture finish", "scene_ready", "closed", popupBefore = false); fixtureStarted = false
            port.cancelRun(session, run)
            check(call("home").optString("error_code") == "run_cancelled")
            check(dialogOpenedCount.get() == 1) { "phone_ui_fixture.dialog_opened_more_than_once" }
            result.put("cancelled_run_refused_without_action", true).put("passed", true)
        } finally {
            try {
                if (fixtureStarted) {
                    instrumentation.context.startActivity(Intent().setComponent(ComponentName(instrumentation.context.packageName,
                        PhoneUiFixtureActivity::class.java.name)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        .putExtra("fixture_nonce", nonce).putExtra("fixture_command", "close"))
                }
            } finally {
                try { result.put("window_change_events", windowEvents.metadata()).put("original_call_timeline", callTimeline)
                    .put("dialog_opened_event_count", dialogOpenedCount.get()) }
                finally { try { windowEvents.close() } finally { alive.set(false); port.close() } }
            }
        }
    }
}

/** Dedicated native gate read budget. Never retries an action or treats a terminal refusal as a snapshot. */
internal class PhoneCompletedActionReadRecovery(private val requiredTarget: String? = null, event: String? = null,
    popup: Boolean = false, private val rootWindowId: Int = -1, private val expectedFrameGeneration: Long? = null) {
    companion object {
        const val MAX_READS_PER_OBSERVATION = 2
        const val MAX_TOTAL_READS = 8
        fun transientRead(receipt: JSONObject): Boolean = receipt.length() == 2 &&
            receipt.opt("status") == "failed" && receipt.opt("error_code") == "ui_window_unavailable"
        fun completed(action: JSONObject): Boolean {
            val output = action.optJSONObject("output") ?: return false
            return action.opt("status") == "succeeded" &&
                (output.opt("operation") == "ui_action" && output.opt("system_accepted") == true ||
                    output.opt("operation") == "back" && output.opt("system_completed") == true)
        }
        fun windowMatches(root: Int, observed: Int, popup: Boolean): Boolean =
            root >= 0 && observed >= 0 && if (popup) observed != root else observed == root
    }
    init {
        check(requiredTarget == null || requiredTarget == "Fixture close dialog" && event == "dialog_opened" && popup &&
            rootWindowId >= 0 && expectedFrameGeneration != null && expectedFrameGeneration >= 0) {
            "phone_ui_fixture.fixed_dialog_read_target_required"
        }
    }
    private var targetWindowId: Int? = null
    var reads = 0
        private set
    private fun targetMatches(observation: JSONObject): List<JSONObject>? {
        if (requiredTarget == null || observation.opt("status") != "succeeded") return null
        check(!observation.has("error_code")) { "phone_ui_fixture.target_read_has_error" }
        val body = checkNotNull(observation.optJSONObject("output")) { "phone_ui_fixture.read_output_missing" }
        val window = checkNotNull(body.optJSONObject("window")) { "phone_ui_fixture.post_read_wrong_window" }
        val id = window.optInt("window_id", -1)
        check(window.opt("package_name") == "com.yichen.android.test" && windowMatches(rootWindowId, id, true) &&
            (targetWindowId == null || targetWindowId == id)) { "phone_ui_fixture.post_read_wrong_window" }
        val nodes = checkNotNull(body.optJSONArray("nodes")) { "phone_ui_fixture.read_nodes_missing" }
        val matches = (0 until nodes.length()).map { nodes.getJSONObject(it) }.filter { phoneFixtureLabelMatches(it.opt("label"), requiredTarget) }
        targetWindowId = id
        return matches
    }
    fun targetMatchCount(observation: JSONObject): Int? = targetMatches(observation)?.size
    fun reason(observation: JSONObject): String? {
        if (transientRead(observation)) return "ui_window_unavailable"
        val matches = targetMatches(observation) ?: return null
        check(matches.size <= 1) { "phone_ui_fixture.required_target_ambiguous" }
        if (matches.size == 1) {
            val node = matches.single()
            check(node.opt("enabled") == true) { "phone_ui_fixture.required_target_disabled" }
            val actions = node.optJSONArray("actions")
            check(actions != null && (0 until actions.length()).any { actions.opt(it) == "click" }) {
                "phone_ui_fixture.required_target_click_unsupported"
            }
        }
        return if (matches.isEmpty()) "required_target_missing" else null
    }
    fun confirmTargetReadWindow(window: JSONObject, eventVerified: Boolean, eventGeneration: Long?, currentGeneration: Long) {
        if (requiredTarget == null) return
        check(eventVerified && eventGeneration == expectedFrameGeneration && currentGeneration == expectedFrameGeneration &&
            window.optLong("fixture_frame_generation", -1) == expectedFrameGeneration) { "phone_ui_fixture.read_scene_changed" }
        val id = window.optInt("window_id", -1)
        check(window.opt("package_name") == "com.yichen.android.test" && window.opt("expected_popup") == true &&
            windowMatches(rootWindowId, id, true) && (targetWindowId == null || targetWindowId == id)) {
            "phone_ui_fixture.post_read_wrong_window"
        }
        targetWindowId = id
    }
    fun admit(action: JSONObject, observation: JSONObject, totalReads: Int, now: Long = 0, deadline: Long = Long.MAX_VALUE): Boolean {
        if (!completed(action) || requiredTarget != null && (action.optJSONObject("output")?.opt("operation") != "ui_action" ||
                action.optJSONObject("output")?.opt("action") != "click") || reason(observation) == null || reads >= MAX_READS_PER_OBSERVATION ||
            totalReads < 0 || totalReads >= MAX_TOTAL_READS || now >= deadline) return false
        reads++
        return true
    }
}

/** Five fixed business clicks only; the consumed-reference negative and input/global actions bypass it. */
internal class PhoneFixtureClickRecovery {
    companion object {
        const val MAX_TOTAL_REOBSERVATIONS = 8
        const val MAX_ATTEMPTS = PhoneInitialClickRecovery.MAX_REOBSERVATIONS + 1
        private val EVENTS = mapOf("Fixture dialog" to "dialog_opened", "Fixture close dialog" to "dialog_closed",
            "Fixture private" to "private_opened", "Fixture canvas" to "canvas_opened", "Fixture finish" to "closed")
        fun allowed(label: String, event: String): Boolean = EVENTS[label] == event
    }
    private val references = PhoneInitialClickRecovery()
    val reobservations: Int get() = references.reobservations
    fun requireFresh(snapshot: String, node: String) = references.requireFresh(snapshot, node)
    fun admitReobservation(receipt: JSONObject, total: Int): Boolean {
        if (total < 0 || total >= MAX_TOTAL_REOBSERVATIONS) return false
        return references.admitReobservation(receipt)
    }
}
