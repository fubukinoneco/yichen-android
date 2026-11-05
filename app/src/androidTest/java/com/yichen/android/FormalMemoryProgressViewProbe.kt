package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.app.UiAutomation
import android.graphics.Bitmap
import android.os.Handler
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.ImageButton
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.abs

/** Actual Android Views over literal fixtures. Never invokes an owner, driver or model. */
internal object FormalMemoryProgressViewProbe {
    private data class Request(val operation: String, val payload: JSONObject,
        val reply: (JSONObject?, String?) -> Unit, var answered: Boolean = false)

    fun verify(activity: Activity, instrumentation: Instrumentation, activeScreenshot: File? = null): JSONObject {
        var checks = 0
        var source = "TEST_ONLY_PROGRESS_SCOPE_A"
        var blocked = false
        val requests = ArrayList<Request>()
        val activeFrame = JSONObject()
        fun main(action: () -> Unit) {
            val failure = AtomicReference<Throwable?>()
            instrumentation.runOnMainSync { try { action() } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }
        }
        fun verify(condition: Boolean) { check(condition); checks++ }
        val requiredOnly = FormalMemoryUiContract.run(earlySuccess(13).put("process_cleanup_pending", false))
        verify(requiredOnly.completedSuccessfully && requiredOnly.closurePending && !requiredOnly.settled)
        val legacy = FormalMemoryUiContract.run(earlySuccess(13).put("boundary_required", false)
            .put("process_cleanup_pending", false))
        verify(legacy.settled)
        fun pending(operation: String) = requests.last { it.operation == operation && !it.answered }
        fun answer(request: Request, value: JSONObject) {
            main { request.answered = true; request.reply(value, null) }; instrumentation.waitForIdleSync()
        }
        val profile = UiDisplayProfile.resolve(125)
        lateinit var parent: ViewGroup
        lateinit var overlay: ScrollView
        lateinit var page: FormalMemoryPage
        main {
            parent = activity.window.decorView as ViewGroup
            overlay = ScrollView(activity).apply { setBackgroundColor(Palette.background) }
            page = FormalMemoryPage(activity, profile, { operation, payload, reply ->
                verify(operation in setOf("snapshot", "status"))
                requests.add(Request(operation, JSONObject(payload.toString()), reply))
            }, { source }, { error("TEST_ONLY_NAVIGATION_FORBIDDEN") }, { blocked }, { CHECKED_AT })
            overlay.addView(page, ViewGroup.LayoutParams(-1, -2))
            parent.addView(overlay, ViewGroup.LayoutParams(-1, -1))
            page.project(source); page.setForeground(true)
        }
        instrumentation.waitForIdleSync()
        fun timer() {
            main {
                val next = field<Runnable>(page, "next")
                field<Handler>(page, "handler").removeCallbacks(next)
                next.run()
            }
            instrumentation.waitForIdleSync()
        }
        try {
            answer(pending("snapshot"), snapshot(null))
            main {
                verify(page.findViewWithTag<TextView>("formal:current-task").text.toString().contains("没有待处理"))
                page.onFormalStateChanged(source, "TEST_ONLY_PROGRESS_RUN", 9)
            }
            answer(pending("snapshot"), snapshot(run()))
            main {
                val title = page.findViewWithTag<TextView>("formal:progress-title")
                val phase = page.findViewWithTag<TextView>("formal:phase")
                verify(title.text.toString() == "当前任务进度")
                verify(phase.text.toString().contains("模型处理中") && phase.text.toString().contains("2/5"))
                verify(page.findViewWithTag<TextView>("formal:last-checked").text.toString().contains("最近成功核对"))
                verify(!page.findViewWithTag<Button>("formal:history").isEnabled)
                val firstControl = page.findViewWithTag<Button>("formal:start:daily_event")
                var firstRow: View = firstControl
                while (firstRow.parent !== page) firstRow = firstRow.parent as View
                verify(page.indexOfChild(title) < page.indexOfChild(firstRow))
                val count = requests.size
                repeat(100) { page.project(source) }
                verify(requests.size == count && field<Boolean>(page, "statusScheduled"))
                fun bounds(view: View): JSONObject {
                    val location = IntArray(2); view.getLocationOnScreen(location)
                    return JSONObject().put("x", location[0]).put("y", location[1])
                        .put("width", view.width).put("height", view.height)
                }
                activeFrame.put("current_task", bounds(page.findViewWithTag<View>("formal:current-task")))
                    .put("phase", bounds(phase)).put("last_checked", bounds(page.findViewWithTag<View>("formal:last-checked")))
                    .put("literal_test_only", true)
            }
            activeScreenshot?.let { file ->
                val target = file.canonicalFile
                val directory = checkNotNull(target.parentFile)
                val roots = listOf(File(instrumentation.targetContext.cacheDir, "ui-shell-tests").canonicalFile,
                    File(instrumentation.targetContext.filesDir, "maintenance-validation").canonicalFile)
                val namespace = checkNotNull(roots.singleOrNull { it == directory.parentFile })
                require(directory.isDirectory && directory.name.matches(Regex("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")) &&
                    target.name == "formal-active.png" && target.toPath().startsWith(namespace.toPath()))
                val automation = checkNotNull(instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES))
                val bitmap = checkNotNull(automation.takeScreenshot())
                try { FileOutputStream(target).use { output -> check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, output)) } }
                finally { bitmap.recycle() }
                activeFrame.put("screenshot", target.name).put("screenshot_namespace", namespace.name)
            }
            timer()
            val timedOut = pending("status")
            main {
                field<Runnable>(page, "timeout").run()
                verify(!field<Boolean>(page, "pending") && field<Boolean>(page, "statusScheduled"))
                verify(page.findViewWithTag<ImageButton>("formal:refresh").isEnabled)
                verify(!page.findViewWithTag<Button>("formal:history").isEnabled)
            }
            timer(); answer(pending("status"), run(revision = 10))
            answer(timedOut, success(13))
            main {
                verify(field<FormalRunProjection>(page, "run").revision == 10L)
                verify(page.findViewWithTag<TextView>("formal:phase").text.toString().contains("模型处理中"))
                page.onFormalStateChanged(source, "TEST_ONLY_PROGRESS_RUN", 11)
            }
            answer(pending("snapshot"), snapshot(stopped("failed", 11).put("run_status", "running")
                .put("can_end_failed", true).put("terminal_exit_state", "pending_verification").put("process_cleanup_state", "retained")))
            main {
                verify(page.findViewWithTag<TextView>("formal:phase").text.toString().contains("等待后台收尾"))
                verify(!page.findViewWithTag<Button>("formal:history").isEnabled && field<Boolean>(page, "statusScheduled"))
                page.onFormalStateChanged(source, "TEST_ONLY_PROGRESS_RUN", 12)
            }
            answer(pending("snapshot"), snapshot(stopped("failed", 12)))
            main {
                verify(page.findViewWithTag<TextView>("formal:phase").text.toString().contains("整理失败"))
                verify(page.findViewWithTag<Button>("formal:history").isEnabled)
                verify(page.findViewWithTag<Button>("formal:start:daily_event").isEnabled)
                verify(page.findViewWithTag<TextView>("formal:through:daily_event").text.toString().contains("尚未完成整理"))
                page.onFormalStateChanged(source, "TEST_ONLY_PROGRESS_RUN", 13)
            }
            answer(pending("snapshot"), snapshot(earlySuccess(13), through = CUTOFF, eligible = false))
            main {
                verify(!blocked && page.findViewWithTag<TextView>("formal:phase").text.toString().contains("等待后台收尾"))
                verify(!page.findViewWithTag<Button>("formal:history").isEnabled)
                verify(!page.findViewWithTag<Button>("formal:automatic").isEnabled)
                verify(field<String?>(page, "completedProjectionRunId") == null && field<Boolean>(page, "statusScheduled"))
            }
            timer(); answer(pending("status"), earlySuccess(13))
            main {
                verify(field<FormalRunProjection>(page, "run").revision == 13L)
                verify(field<String?>(page, "completedProjectionRunId") == null)
                verify(!page.findViewWithTag<Button>("formal:history").isEnabled && field<Boolean>(page, "statusScheduled"))
            }
            timer(); answer(pending("status"), success(13))
            answer(pending("snapshot"), snapshot(success(13)))
            main {
                verify(page.findViewWithTag<Button>("formal:start:daily_event").isEnabled == false)
                verify(field<String?>(page, "completedProjectionRunId") == null)
                verify(page.findViewWithTag<ImageButton>("formal:refresh").isEnabled)
                page.findViewWithTag<ImageButton>("formal:refresh").performClick()
            }
            answer(pending("snapshot"), snapshot(success(13), through = CUTOFF, eligible = false))
            main {
                val phase = page.findViewWithTag<TextView>("formal:phase").text.toString()
                verify(phase.contains("已完成整理") && phase.contains("时间截至"))
                verify(page.findViewWithTag<Button>("formal:history").isEnabled)
                verify(!page.findViewWithTag<Button>("formal:start:daily_event").isEnabled)
                verify(page.findViewWithTag<TextView>("formal:reason:daily_event").text.toString().contains("22 小时"))
                verify(!phase.contains("%") && !phase.contains("未卡死") && !phase.contains("运行正常"))
                page.onFormalStateChanged(source, "TEST_ONLY_PROGRESS_RUN", 14)
            }
            answer(pending("snapshot"), snapshot(stopped("cancelled", 14).put("unknown_effects", true), through = CUTOFF))
            main {
                verify(page.findViewWithTag<TextView>("formal:phase").text.toString().contains("效果待确认"))
                verify(!page.findViewWithTag<Button>("formal:history").isEnabled)
                verify(!page.findViewWithTag<Button>("formal:automatic").isEnabled)
                verify(!page.findViewWithTag<Button>("formal:cancel").isEnabled)
                val count = requests.size
                page.setForeground(false)
                field<Runnable>(page, "next").run()
                verify(requests.size == count)
                page.setForeground(true)
                verify(requests.size == count + 1 && requests.last().operation == "snapshot")
            }
            val oldScope = pending("snapshot")
            main { source = "TEST_ONLY_PROGRESS_SCOPE_B"; blocked = false; page.project(source) }
            answer(pending("snapshot"), snapshot(null))
            answer(oldScope, snapshot(success(15), through = CUTOFF))
            main {
                verify(field<FormalRunProjection?>(page, "run") == null)
                verify(page.findViewWithTag<TextView>("formal:current-task").text.toString().contains("没有待处理"))
                val count = requests.size
                page.onFormalStateChanged("TEST_ONLY_PROGRESS_SCOPE_A", "TEST_ONLY_PROGRESS_RUN", 20)
                verify(requests.size == count)
                verify(requests.all { it.operation in setOf("snapshot", "status") })
            }

            val layouts = JSONArray()
            main {
                for (widthDp in listOf(320, 411)) {
                    val width = (widthDp * activity.resources.displayMetrics.density).toInt()
                    page.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                        View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
                    page.layout(0, 0, width, page.measuredHeight)
                    var textCount = 0
                    fun inspect(view: View) {
                        if (view.visibility == View.GONE) return
                        verify(view.width >= 0 && view.height >= 0)
                        if (view is TextView && view.text.isNotEmpty()) {
                            verify(view.letterSpacing == 0f && view.ellipsize == null)
                            val layout = checkNotNull(view.layout)
                            val available = view.width - view.compoundPaddingLeft - view.compoundPaddingRight
                            for (line in 0 until layout.lineCount) verify(layout.getLineWidth(line) <= available + 1f)
                            textCount++
                        }
                        if (view is ViewGroup) for (index in 0 until view.childCount) inspect(view.getChildAt(index))
                    }
                    inspect(page)
                    val checked = page.findViewWithTag<TextView>("formal:last-checked")
                    verify(abs(checked.textSize - profile.font(14) * activity.resources.displayMetrics.scaledDensity) < 1f)
                    layouts.put(JSONObject().put("width_dp", widthDp).put("display_percent", profile.percent)
                        .put("text_views", textCount).put("text_bounds_verified", true))
                }
            }
            return JSONObject().put("checks", checks).put("transport", "literal_test_only")
                .put("timeout_retry_view", true).put("queue_terminal_still_observed", true)
                .put("cutoff_snapshot_required", true).put("failure_eligibility_restored", true)
                .put("required_null_boundary_keeps_lock_at_zero_demand", true)
                .put("same_revision_cleanup_read_then_snapshot_verified", true).put("legacy_null_boundary_compatible", true)
                .put("scope_late_reply_rejected", true).put("unknown_effects_keep_lock", true)
                .put("layouts", layouts).put("active_frame", activeFrame).put("owner_calls", 0).put("model_calls", 0)
        } finally {
            main { page.release(); parent.removeView(overlay) }
        }
    }

    @Suppress("UNCHECKED_CAST")
    private fun <T> field(target: Any, name: String): T = target.javaClass.getDeclaredField(name)
        .apply { isAccessible = true }.get(target) as T

    private fun run(revision: Long = 9L) = JSONObject().put("run_id", "TEST_ONLY_PROGRESS_RUN")
        .put("job_id", "TEST_ONLY_PROGRESS_JOB").put("task_kind", "daily_event").put("period_key", "2026-10-12")
        .put("run_status", "running").put("job_state", "running").put("current_step_id", "03-daily-event")
        .put("job_revision", revision).put("completed_steps", 2).put("total_steps", 5).put("dispatch_state", "submitted")
        .put("failure_code", JSONObject.NULL).put("recovery_required", false).put("receipt_id", JSONObject.NULL)
        .put("automatic_organizing", false).put("unknown_effects", false)
    private fun stopped(status: String, revision: Long) = run(revision).put("run_status", status).put("job_state", status)
        .put("current_step_id", JSONObject.NULL).put("dispatch_state", "terminal_confirmed")
        .put("failure_code", if (status == "failed") "xingshi.formal.manual_step_failed" else JSONObject.NULL)
        .put("terminal_exit_state", "boundary_recorded").put("process_cleanup_state", "released")
    private fun success(revision: Long) = run(revision).put("run_status", "completed").put("job_state", "succeeded")
        .put("current_step_id", JSONObject.NULL).put("completed_steps", 5).put("dispatch_state", "terminal_confirmed")
        .put("receipt_id", "TEST_ONLY_PROGRESS_RECEIPT").put("organized_through_unix_ms", CUTOFF)
        .put("boundary_complete_state", "boundary_recorded").put("boundary_cleanup_state", "released")
        .put("boundary_required", true).put("process_cleanup_pending", false)
    private fun earlySuccess(revision: Long) = success(revision).put("boundary_complete_state", JSONObject.NULL)
        .put("boundary_cleanup_state", JSONObject.NULL).put("process_cleanup_pending", true)
    private fun snapshot(state: JSONObject?, through: Long? = null, eligible: Boolean = true) = JSONObject()
        .put("health", JSONObject().put("status", "ready").put("formal_business_status", "ready").put("m01_watermark", 0))
        .put("manual", JSONObject().put("ready", true).put("reason_code", JSONObject.NULL).put("automatic_organizing", false)
            .put("coordinator_initialized", true).put("supported_manual_kinds", JSONArray(FormalMemoryUiContract.kinds))
            .put("deferred_manual_kinds", JSONArray()).put("checked_at_unix_ms", CHECKED_AT).put("run", state ?: JSONObject.NULL)
            .put("chains", JSONArray().apply {
                FormalMemoryUiContract.kinds.forEach { kind ->
                    val period = when (kind) { "weekly_journal" -> "2026-W41"; "monthly_journal" -> "2026-09";
                        "yearly_journal" -> "2026"; else -> "2026-10-12" }
                    val allowed = eligible || kind != "daily_event"
                    put(JSONObject().put("task_kind", kind).put("period_key", period).put("eligible", allowed)
                        .put("reason_code", if (allowed) JSONObject.NULL else "xingshi.formal.manual_interval_too_short")
                        .put("last_completed_at_unix_ms", if (allowed) JSONObject.NULL else CHECKED_AT)
                        .put("organized_through_unix_ms", if (kind == "daily_event") through ?: JSONObject.NULL else JSONObject.NULL))
                }
            }))
    private const val CHECKED_AT = 1791800000000L
    private const val CUTOFF = 1791799900000L
}
