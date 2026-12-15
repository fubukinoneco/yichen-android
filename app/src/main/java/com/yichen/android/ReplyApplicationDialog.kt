package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.app.Application
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.graphics.Typeface
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.TextView
import kotlin.math.roundToInt
import kotlin.math.roundToLong

internal object ReplyApplicationDialog {
    private var active: Session? = null

    fun show(activity: Activity, block: String, isCurrent: () -> Boolean) =
        show(activity, block, UiDisplayProfile.resolve(UiDisplayProfile.DEFAULT_PERCENT), isCurrent)

    fun show(activity: Activity, block: String, display: UiDisplayProfile, isCurrent: () -> Boolean) {
        if (Looper.myLooper() != Looper.getMainLooper() || activity.isFinishing || activity.isDestroyed ||
            !runCatching(isCurrent).getOrDefault(false)) return
        active?.dismiss()
        val program = ReplyApplicationProgram.parse(block)
        val session = Session(activity, block, program, display, isCurrent)
        active = session
        session.show()
    }

    fun close(activity: Activity) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            active?.takeIf { it.activity === activity }?.dismiss()
        } else activity.runOnUiThread { close(activity) }
    }

    private class Session(
        val activity: Activity,
        private val source: String,
        private val program: ReplyApplicationProgram?,
        private val profile: UiDisplayProfile,
        private val isCurrent: () -> Boolean,
    ) : Application.ActivityLifecycleCallbacks {
        private val main = Handler(Looper.getMainLooper())
        private val programTitle = TextView(activity).apply {
            textSize = profile.font(18)
            setTypeface(null, Typeface.BOLD)
            text = program?.title.orEmpty()
            visibility = if (text.isEmpty()) View.GONE else View.VISIBLE
        }
        private val preview = TextView(activity).apply {
            textSize = profile.font(16)
            text = program?.preview.orEmpty()
            visibility = if (text.isEmpty()) View.GONE else View.VISIBLE
        }
        private val state = TextView(activity).apply {
            textSize = profile.font(14)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            visibility = View.GONE
        }
        private val content = column()
        private val layout = column().apply {
            val margin = dp(profile.spacing(20))
            setPadding(margin, dp(profile.spacing(8)), margin, margin)
            addView(programTitle, -1, -2)
            addView(preview, -1, -2)
            addView(state, -1, -2)
            addView(content, -1, -2)
        }
        private val scroll = ScrollView(activity).apply {
            addView(layout, -1, -2)
            isFocusableInTouchMode = true
        }
        private val dialog = AlertDialog.Builder(activity)
            .setTitle(if (program is ReplyApplicationProgram.App) "\u672c\u673a\u5c0f\u7a0b\u5e8f" else "\u9694\u79bb\u7a0b\u5e8f")
            .setView(scroll)
            .setNegativeButton("\u5173\u95ed", null)
            .setNeutralButton("\u6e90\u7801", null)
            .setPositiveButton(runLabel(), null)
            .create()
        private var running = false
        private var showingSource = false
        private var htmlUnavailable = false
        private var disposed = false
        private var generation = 0L
        private var sandbox: ReplyApplicationSandbox? = null
        private var htmlView: ReplyApplicationProjection? = null
        private var popup: PopupMenu? = null
        private val wake = object : Runnable {
            override fun run() {
                if (!allowed()) dismiss() else main.postDelayed(this, 100L)
            }
        }

        fun show() {
            activity.application.registerActivityLifecycleCallbacks(this)
            dialog.setOnDismissListener { dispose() }
            try {
                dialog.show()
                dialog.window?.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE or
                    WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN)
                scroll.requestFocus()
                dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                    if (!allowed()) dismiss()
                    else if (running) stop()
                    else start()
                }
                dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener {
                    if (!allowed()) dismiss() else if (showingSource) preview() else source(0)
                }
                if (program == null) source(0) else updateActions()
                main.postDelayed(wake, 100L)
            } catch (_: WindowManager.BadTokenException) { dispose() }
        }

        fun dismiss() {
            dispose()
            dialog.dismiss()
        }

        private fun allowed() = !disposed && active === this && !activity.isDestroyed && !activity.isFinishing &&
            runCatching(isCurrent).getOrDefault(false)

        private fun dispose() {
            if (disposed) return
            disposed = true
            generation++
            main.removeCallbacks(wake)
            sandbox?.close()
            sandbox = null
            htmlView?.close()
            htmlView = null
            popup?.dismiss()
            popup = null
            activity.application.unregisterActivityLifecycleCallbacks(this)
            if (active === this) active = null
        }

        private fun stop(message: String = "") {
            generation++
            sandbox?.close()
            sandbox = null
            htmlView?.close()
            htmlView = null
            popup?.dismiss()
            popup = null
            running = false
            content.removeAllViews()
            status(message)
            updateActions()
        }

        private fun preview() {
            showingSource = false
            stop(if (htmlUnavailable) "\u5f53\u524d\u8bbe\u5907\u65e0\u53ef\u7528\u7684\u9694\u79bb\u5f15\u64ce" else "")
        }

        private fun source(page: Int) {
            showingSource = true
            stop(if (program == null) "\u65e0\u6cd5\u8fd0\u884c\u8fd9\u4e2a\u7a0b\u5e8f\uff0c\u4ec5\u663e\u793a\u6e90\u7801" else "")
            val pageSize = 16_384
            val start = page * pageSize
            val end = (start + pageSize).coerceAtMost(source.length)
            content.addView(TextView(activity).apply {
                textSize = profile.font(14)
                typeface = Typeface.MONOSPACE
                setTextIsSelectable(true)
                text = source.substring(start, end)
            }, -1, -2)
            if (page > 0) content.addView(action("\u4e0a\u4e00\u9875") { source(page - 1) }, -1, -2)
            if (end < source.length) content.addView(action("\u4e0b\u4e00\u9875") { source(page + 1) }, -1, -2)
            scroll.scrollTo(0, 0)
        }

        private fun runLabel() = if (program is ReplyApplicationProgram.App) "\u8fd0\u884c" else "\u9694\u79bb\u8fd0\u884c"
        private fun updateActions() {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).apply {
                visibility = if (program != null && !showingSource && !htmlUnavailable) View.VISIBLE else View.GONE
                text = if (running) "\u505c\u6b62" else runLabel()
            }
            dialog.getButton(AlertDialog.BUTTON_NEUTRAL).apply {
                text = if (showingSource) "\u9884\u89c8" else "\u6e90\u7801"
                visibility = if (program == null) View.GONE else View.VISIBLE
            }
        }

        private fun status(message: String) {
            state.text = message
            state.visibility = if (message.isEmpty()) View.GONE else View.VISIBLE
        }

        private fun start() {
            val app = program ?: return
            if (!allowed() || running || showingSource || htmlUnavailable) return
            running = true
            updateActions()
            when (app) {
                is ReplyApplicationProgram.App -> showApp(app)
                is ReplyApplicationProgram.Html -> showHtml(app)
            }
        }

        private fun showHtml(app: ReplyApplicationProgram.Html) {
            val ticket = ++generation
            status("\u6b63\u5728\u542f\u52a8\u9694\u79bb\u5f15\u64ce")
            val projection = ReplyApplicationProjection(activity, profile) { event ->
                if (!allowed()) dismiss() else if (ticket == generation) sandbox?.submit(event)
            }
            htmlView = projection
            content.addView(projection.view, -1, -2)
            val runtime = ReplyApplicationSandbox(activity, onFrame = {
                if (!allowed()) dismiss()
                else if (running && ticket == generation) {
                    try {
                        status("")
                        projection.render(it)
                    } catch (_: RuntimeException) {
                        stop("\u65e0\u6cd5\u663e\u793a\u7a0b\u5e8f\u5185\u5bb9\uff0c\u5df2\u505c\u6b62")
                    }
                }
            }, onError = { reason ->
                if (!allowed()) dismiss()
                else if (running && ticket == generation) when (reason) {
                    ReplyApplicationSandbox.Failure.UNAVAILABLE -> {
                        htmlUnavailable = true
                        stop("\u5f53\u524d\u8bbe\u5907\u65e0\u53ef\u7528\u7684\u9694\u79bb\u5f15\u64ce")
                    }
                    ReplyApplicationSandbox.Failure.LIMIT -> stop("\u7a0b\u5e8f\u8d85\u51fa\u8fd0\u884c\u9650\u5236\uff0c\u5df2\u505c\u6b62")
                    ReplyApplicationSandbox.Failure.RUNTIME -> stop("\u7a0b\u5e8f\u8fd0\u884c\u51fa\u9519\uff0c\u5df2\u505c\u6b62")
                }
            })
            sandbox = runtime
            runtime.start(app.html)
        }

        private fun showApp(app: ReplyApplicationProgram.App) {
            val updates = mutableListOf<(List<Any>) -> Unit>()
            var updating = false
            var values = app.start()
            fun update() {
                updating = true
                try { updates.forEach { it(values) } } finally { updating = false }
            }
            fun set(index: Int, value: Any? = null) {
                if (!allowed()) { dismiss(); return }
                if (updating || !running) return
                val next = app.step(values, index, value)
                if (next == null) status("\u4e0d\u80fd\u5e94\u7528\u6b64\u6b21\u66f4\u6539")
                else {
                    values = next
                    status("")
                }
                update()
            }
            app.controls.forEachIndexed { index, row ->
                when (row) {
                    is ReplyApplicationProgram.App.Control.Output -> {
                        val result = label()
                        content.addView(result, -1, -2)
                        updates.add { result.text = row.label + ": " + replyApplicationValue(row.expression.read(it)) }
                    }
                    is ReplyApplicationProgram.App.Control.Button -> {
                        val button = action(row.label) { set(index) }
                        content.addView(button, -1, -2)
                        updates.add { button.isEnabled = row.enabled(it) }
                    }
                    is ReplyApplicationProgram.App.Control.Checkbox -> {
                        val check = CheckBox(activity).apply {
                            text = row.label
                            minHeight = dp(profile.touchTarget)
                            setOnClickListener { set(index, isChecked) }
                        }
                        content.addView(check, -1, -2)
                        updates.add { check.isChecked = it[row.slot] == true }
                    }
                    is ReplyApplicationProgram.App.Control.Choice -> {
                        val button = action(row.label) {}
                        button.setOnClickListener {
                            if (!allowed()) { dismiss(); return@setOnClickListener }
                            popup?.dismiss()
                            popup = PopupMenu(activity, button).apply {
                                row.options.forEachIndexed { position, option -> menu.add(0, position, position, option) }
                                setOnMenuItemClickListener { item -> set(index, row.options[item.itemId]); true }
                                show()
                            }
                        }
                        content.addView(button, -1, -2)
                        updates.add { button.text = row.label + ": " + it[row.slot] }
                    }
                    is ReplyApplicationProgram.App.Control.Slider -> {
                        val value = label()
                        content.addView(value, -1, -2)
                        val ticks = row.steps.coerceAtMost(10_000).toInt()
                        val slider = SeekBar(activity).apply {
                            max = ticks
                            minimumHeight = dp(profile.touchTarget)
                            contentDescription = row.label
                            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                                override fun onProgressChanged(bar: SeekBar, progress: Int, fromUser: Boolean) {
                                    if (fromUser) set(index, row.at((progress.toDouble() * row.steps / ticks).roundToLong()))
                                }
                                override fun onStartTrackingTouch(bar: SeekBar) = Unit
                                override fun onStopTrackingTouch(bar: SeekBar) = Unit
                            })
                        }
                        content.addView(slider, -1, -2)
                        updates.add {
                            value.text = row.label + ": " + replyApplicationValue(it[row.slot])
                            slider.progress = (row.position(it[row.slot]).toDouble() * ticks / row.steps).roundToInt()
                        }
                        if (row.steps > ticks) {
                            val field = EditText(activity).apply {
                                inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL or
                                    InputType.TYPE_NUMBER_FLAG_SIGNED
                                hint = row.label
                                minHeight = dp(profile.touchTarget)
                                importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
                            }
                            content.addView(field, -1, -2)
                            content.addView(action("\u5e94\u7528\u7cbe\u786e\u503c") {
                                val exact = field.text.toString().toDoubleOrNull()
                                if (exact == null || !row.accepts(exact)) field.error = "\u8bf7\u8f93\u5165\u6b64\u6ed1\u5757\u53ef\u7528\u7684\u503c"
                                else set(index, exact)
                            }, -1, -2)
                        }
                    }
                }
            }
            update()
        }

        private fun column() = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
            importantForContentCapture = View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS
        }
        private fun label() = TextView(activity).apply {
            textSize = profile.font(16)
            setPadding(0, dp(profile.spacing(8)), 0, dp(profile.spacing(4)))
        }
        private fun action(name: String, invoke: () -> Unit) = Button(activity).apply {
            text = name
            isAllCaps = false
            minHeight = dp(profile.touchTarget)
            setOnClickListener { if (allowed()) invoke() else dismiss() }
        }
        private fun dp(value: Int) = (value * activity.resources.displayMetrics.density).roundToInt()

        override fun onActivityPaused(other: Activity) { if (other === activity) dismiss() }
        override fun onActivityStopped(other: Activity) { if (other === activity) dismiss() }
        override fun onActivityDestroyed(other: Activity) { if (other === activity) dismiss() }
        override fun onActivityCreated(other: Activity, state: Bundle?) = Unit
        override fun onActivityStarted(other: Activity) = Unit
        override fun onActivityResumed(other: Activity) = Unit
        override fun onActivitySaveInstanceState(other: Activity, state: Bundle) = Unit
    }
}
