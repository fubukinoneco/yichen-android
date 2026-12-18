package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.graphics.drawable.StateListDrawable
import android.text.Layout
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.TextView
import kotlin.math.ceil

internal class BeichenTokenUsagePage(
    context: Context,
    private val profile: UiDisplayProfile,
    initialPeriod: Period,
    private val periodChanged: (Period) -> Unit,
    read: (MobileBridgeScopeFence.Ticket, (BeichenTokenUsageSnapshot?) -> Unit) -> Unit,
) : LinearLayout(context), SettingsPageHeaderProvider {
    enum class Period(val title: Int, val scope: Int) {
        TODAY(R.string.ui_beichen_usage_today, R.string.ui_beichen_usage_today_scope),
        SEVEN_DAYS(R.string.ui_beichen_usage_seven_days, R.string.ui_beichen_usage_seven_days_scope),
        ALL_TIME(R.string.ui_beichen_usage_all_time, R.string.ui_beichen_usage_all_time_scope),
    }

    private var period = initialPeriod
    private var exactDialog: AlertDialog? = null
    private val session = BeichenTokenUsageRead(read, ::render)
    private val refresh = ImageButton(context).apply {
        tag = "beichen-usage:refresh"
        setImageResource(R.drawable.ic_ui_refresh)
        scaleType = ImageView.ScaleType.FIT_CENTER
        contentDescription = context.getString(R.string.ui_beichen_usage_refresh)
        tooltipText = contentDescription
        imageTintList = ColorStateList.valueOf(Palette.ink)
        background = ripple(Color.TRANSPARENT)
        SettingsLayout.icon(this, profile)
        setOnClickListener { session.refresh() }
    }
    private val scopeLabel = text(13, Palette.muted).apply { setText(period.scope) }
    private val status = text(13).apply { tag = "beichen-usage:status" }
    private val retry = command(R.string.ui_beichen_usage_retry, R.drawable.ic_ui_refresh, "beichen-usage:retry") {
        session.refresh()
    }
    private val results = column().apply { tag = "beichen-usage:results" }

    init {
        tag = "beichen-usage:page"
        orientation = VERTICAL
        isSaveEnabled = false
        addView(periodControl(), fullWidth())
        addView(scopeLabel, fullWidth(gap(8)))
        addView(status, fullWidth(gap(16)))
        addView(retry, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { topMargin = gap(8) })
        addView(results, fullWidth(gap(14)))
        render(session.state)
    }

    override fun takeHeaderRefresh(): View = refresh

    fun project(visible: Boolean, authority: MobileBridgeScopeFence.Ticket?) = session.project(visible, authority)

    fun release() = session.project(false, null)

    private fun periodControl() = SettingsChoiceGroup(context, profile).apply {
        tag = "beichen-usage:period"
        background = surface(Palette.neutralSoft)
        setPadding(dp(2), dp(2), dp(2), dp(2))
        Period.entries.forEach { item ->
            val choice = RadioButton(context).apply {
                id = View.generateViewId()
                tag = item
                isSaveEnabled = false
                setText(item.title)
                SettingsLayout.text(this, profile, 14)
                setButtonDrawable(null)
                minimumHeight = dp(profile.touchTarget)
                setPadding(gap(8), gap(4), gap(8), gap(4))
                gravity = Gravity.CENTER
                setTextColor(ColorStateList(arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf()),
                    intArrayOf(Palette.accent, Palette.ink)))
                setTypeface(typeface, Typeface.BOLD)
                background = RippleDrawable(ColorStateList.valueOf(Palette.ripple), StateListDrawable().apply {
                    addState(intArrayOf(android.R.attr.state_checked), surface(Palette.accentSoft, Palette.accent))
                    addState(intArrayOf(), surface(Color.TRANSPARENT))
                }, surface(Palette.surface))
            }
            addView(choice, android.widget.RadioGroup.LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            if (item == period) check(choice.id)
        }
        setOnCheckedChangeListener { group, checked ->
            val selected = group.findViewById<RadioButton>(checked)?.tag as? Period ?: return@setOnCheckedChangeListener
            if (selected != period) {
                period = selected
                periodChanged(selected)
                scopeLabel.setText(selected.scope)
                render(session.state)
            }
        }
    }

    private fun selected(snapshot: BeichenTokenUsageSnapshot) = when (period) {
        Period.TODAY -> snapshot.today
        Period.SEVEN_DAYS -> snapshot.lastSevenDays
        Period.ALL_TIME -> snapshot.allTime
    }

    private fun render(state: BeichenTokenUsageRead.State) {
        exactDialog?.dismiss()
        results.removeAllViews()
        status.visibility = GONE
        retry.visibility = GONE
        results.visibility = GONE
        refresh.isEnabled = state is BeichenTokenUsageRead.State.Ready || state == BeichenTokenUsageRead.State.Failed
        refresh.alpha = if (refresh.isEnabled) 1f else .45f
        when (state) {
            BeichenTokenUsageRead.State.Hidden -> Unit
            BeichenTokenUsageRead.State.IdentityUnavailable -> showStatus(R.string.ui_beichen_usage_identity, UiSemantics.Tone.INFO)
            BeichenTokenUsageRead.State.Loading -> showStatus(R.string.ui_beichen_usage_loading, UiSemantics.Tone.INFO)
            BeichenTokenUsageRead.State.Failed -> {
                showStatus(R.string.ui_beichen_usage_failed, UiSemantics.Tone.ERROR)
                retry.visibility = VISIBLE
            }
            is BeichenTokenUsageRead.State.Ready -> {
                val window = selected(state.snapshot)
                if (window.requests == 0L) {
                    if (state.snapshot.incomplete) showStatus(R.string.ui_beichen_usage_incomplete_empty, UiSemantics.Tone.ATTENTION)
                    else showStatus(R.string.ui_beichen_usage_empty, UiSemantics.Tone.NEUTRAL)
                } else {
                    if (state.snapshot.incomplete) showStatus(R.string.ui_beichen_usage_incomplete, UiSemantics.Tone.ATTENTION)
                    showResults(window)
                }
            }
        }
    }

    private fun showStatus(message: Int, tone: UiSemantics.Tone) {
        UiSemantics.status(status, profile, context.getString(message), tone)
        status.visibility = VISIBLE
    }

    private fun showResults(window: BeichenTokenUsageWindow) {
        val rate = BeichenTokenUsageFormat.cacheRate(window)
        val cacheNotes = listOfNotNull(coverage(window.cached.requests, window.requests),
            context.getString(R.string.ui_beichen_usage_cache_zero_input)
                .takeIf { window.cached.requests > 0L && window.cacheInputTokens == 0L })
            .joinToString("\n").ifEmpty { null }
        val summary = pair(
            summaryMetric(R.string.ui_beichen_usage_total, number(window.total.reported),
                coverage(window.total.requests, window.requests)),
            summaryMetric(R.string.ui_beichen_usage_cache_rate, rate ?: unknown(), cacheNotes,
                if (rate == null) Palette.muted else Palette.accent),
            overview = true,
        )
        results.addView(summary, fullWidth())
        results.addView(separator(), LayoutParams(LayoutParams.MATCH_PARENT, dp(1)).apply { topMargin = gap(14) })
        results.addView(heading(R.string.ui_beichen_usage_details), fullWidth())
        val usage = usageRows(window)
        usage.forEach { row -> results.addView(metricRow(row), fullWidth()) }
        results.addView(heading(R.string.ui_beichen_usage_cache_details), fullWidth())
        val cache = cacheRows(window)
        cache.forEach { row -> results.addView(metricRow(row), fullWidth()) }
        results.addView(command(R.string.ui_beichen_usage_exact, R.drawable.ic_ui_file_text, "beichen-usage:exact") {
            showExact(window, usage + cache)
        }, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { topMargin = gap(16) })
        results.visibility = VISIBLE
    }

    private data class Metric(val title: Int, val value: Long?, val note: String? = null)

    private fun usageRows(window: BeichenTokenUsageWindow): List<Metric> = buildList {
        add(Metric(R.string.ui_beichen_usage_requests, window.requests))
        fun row(title: Int, counter: BeichenTokenCount) =
            Metric(title, counter.reported, coverage(counter.requests, window.requests))
        add(row(R.string.ui_beichen_usage_input, window.input))
        add(row(R.string.ui_beichen_usage_output, window.output))
        if (window.reasoning.reported != null) add(row(R.string.ui_beichen_usage_reasoning, window.reasoning))
    }

    private fun cacheRows(window: BeichenTokenUsageWindow) = listOf(
        Metric(R.string.ui_beichen_usage_cache_hits, window.cached.reported),
        Metric(R.string.ui_beichen_usage_cache_misses, window.uncached.reported),
    )

    private fun summaryMetric(title: Int, value: String, note: String?, color: Int = Palette.ink) = column().apply {
        isScreenReaderFocusable = true
        addView(text(14, Palette.muted).apply { setText(title) }, fullWidth())
        addView(text(20, color).apply {
            this.text = value
            fontFeatureSettings = "tnum"
            setTypeface(typeface, Typeface.BOLD)
        }, fullWidth(gap(4)))
        note?.let { addView(text(13, Palette.muted).apply { this.text = it }, fullWidth(gap(4))) }
    }

    private fun metricRow(metric: Metric) = column().apply {
        isScreenReaderFocusable = true
        setPadding(0, gap(4), 0, gap(4))
        addView(pair(text(16).apply { setText(metric.title) }, text(16).apply {
            text = number(metric.value)
            fontFeatureSettings = "tnum"
            if (metric.value == null) setTextColor(Palette.muted)
        }), fullWidth())
        metric.note?.let { addView(text(13, Palette.muted).apply { text = it }, fullWidth(gap(3))) }
    }

    private fun showExact(window: BeichenTokenUsageWindow, rows: List<Metric>) {
        val current = session.state as? BeichenTokenUsageRead.State.Ready ?: return
        if (selected(current.snapshot) !== window || exactDialog != null) return
        val body = column().apply {
            setPadding(gap(20), gap(8), gap(20), gap(12))
            val total = Metric(R.string.ui_beichen_usage_total, window.total.reported, coverage(window.total.requests, window.requests))
            val input = Metric(R.string.ui_beichen_usage_cache_input, window.cacheInputTokens.takeIf { window.cached.requests > 0L },
                coverage(window.cached.requests, window.requests))
            (listOf(total) + rows + input).forEach { metric ->
                addView(UiSemantics.labelValue(context, profile, context.getString(metric.title),
                    metric.value?.let(BeichenTokenUsageFormat::exact) ?: unknown()), fullWidth())
                metric.note?.let { addView(text(13, Palette.muted).apply { text = it }, fullWidth()) }
            }
        }
        val dialog = AlertDialog.Builder(context)
            .setTitle(context.getString(R.string.ui_beichen_usage_exact_title, context.getString(period.title)))
            .setView(SettingsLayout.dialogContent(context, body))
            .setPositiveButton(android.R.string.ok, null)
            .create()
        exactDialog = dialog
        dialog.setOnDismissListener { if (exactDialog === dialog) exactDialog = null }
        dialog.setOnShowListener { SettingsLayout.dialog(dialog, profile, UiSemantics.CommandRole.SECONDARY) }
        dialog.show()
    }

    private fun number(value: Long?): String {
        val display = value?.let(BeichenTokenUsageFormat::compact) ?: return unknown()
        return if (display.approximate) context.getString(R.string.ui_beichen_usage_approximate, display.text) else display.text
    }

    private fun coverage(count: Long, requests: Long): String? = when (count) {
        requests -> null
        0L -> context.getString(R.string.ui_beichen_usage_undisclosed)
        else -> context.getString(R.string.ui_beichen_usage_coverage, number(count), number(requests))
    }

    private fun unknown() = context.getString(R.string.ui_beichen_usage_unknown)
    private fun heading(title: Int) = UiSemantics.section(text(16).apply { setText(title) }, profile)
    private fun text(baseline: Int, color: Int = Palette.ink) = SettingsLayout.text(TextView(context), profile, baseline).apply {
        setTextColor(color)
    }
    private fun column() = LinearLayout(context).apply { orientation = VERTICAL }
    private fun separator() = View(context).apply {
        setBackgroundColor(Palette.divider)
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }
    private fun fullWidth(top: Int = 0) = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = top }
    private fun gap(baseline: Int) = dp(profile.spacing(baseline))
    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()

    private fun surface(fill: Int, stroke: Int? = null) = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = dp(profile.corner).toFloat()
        stroke?.let { setStroke(dp(1), it) }
    }
    private fun ripple(fill: Int) = RippleDrawable(ColorStateList.valueOf(Palette.ripple), surface(fill), surface(Palette.surface))

    private fun command(title: Int, icon: Int, key: String, action: () -> Unit) = Button(context).apply {
        setText(title)
        tag = key
        background = ripple(Palette.neutralSoft)
        SettingsLayout.command(this, profile, icon, UiSemantics.CommandRole.SECONDARY)
        setOnClickListener { action() }
    }

    // Stack the value with its label rather than clipping an amount or scaling type down.
    private fun pair(leading: View, trailing: View, overview: Boolean = false) = object : LinearLayout(context) {
        val gutter = gap(if (overview) 16 else 8)
        init {
            isBaselineAligned = false
            addView(leading, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(trailing, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
        }

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val left = desired(leading)
            val right = desired(trailing)
            val needed = if (overview) 2 * maxOf(left, right) else left + right
            val stack = MeasureSpec.getMode(widthMeasureSpec) != MeasureSpec.UNSPECIFIED &&
                needed + gutter > MeasureSpec.getSize(widthMeasureSpec)
            orientation = if (stack) VERTICAL else HORIZONTAL
            (leading.layoutParams as LayoutParams).apply {
                width = if (stack) LayoutParams.MATCH_PARENT else 0
                weight = if (stack) 0f else 1f
            }
            (trailing.layoutParams as LayoutParams).apply {
                width = if (stack) LayoutParams.MATCH_PARENT else if (overview) 0 else LayoutParams.WRAP_CONTENT
                weight = if (!stack && overview) 1f else 0f
                marginStart = if (stack) 0 else gutter
                topMargin = if (stack) gap(if (overview) 10 else 3) else 0
            }
            if (!overview && trailing is TextView) trailing.gravity = if (stack) Gravity.START else Gravity.END
            super.onMeasure(widthMeasureSpec, heightMeasureSpec)
        }

        private fun desired(view: View): Int = when (view) {
            is TextView -> ceil(Layout.getDesiredWidth(view.text, view.paint).toDouble()).toInt()
            is LinearLayout -> (0 until view.childCount).maxOfOrNull { desired(view.getChildAt(it)) } ?: 0
            else -> 0
        }
    }
}
