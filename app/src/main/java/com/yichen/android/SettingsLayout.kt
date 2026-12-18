package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.Layout
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.ImageButton
import android.widget.HorizontalScrollView
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.RadioGroup
import android.widget.RadioButton
import android.widget.ScrollView
import android.widget.TextView
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min

/** Shared presentation only; the pages retain their original owners and listeners. */
internal object SettingsLayout {
    fun <T : View> choiceItem(view: T, profile: UiDisplayProfile): T = view.apply {
        (this as? TextView)?.let { text(it, profile, 14) }
        minimumHeight = dp(context, profile.touchTarget)
        // Android's dropdown template supplies a fixed row height even after singleLine is cleared.
        layoutParams?.let { params -> params.height = ViewGroup.LayoutParams.WRAP_CONTENT; layoutParams = params }
    }

    fun <T : TextView> text(view: T, profile: UiDisplayProfile, baseline: Int = 16): T = view.apply {
        textSize = profile.font(baseline)
        letterSpacing = 0f
        setAutoSizeTextTypeWithDefaults(TextView.AUTO_SIZE_TEXT_TYPE_NONE)
        setSingleLine(false)
        maxLines = Int.MAX_VALUE
        ellipsize = null
    }

    fun navigationLabel(context: Context, resource: Int, sizeSp: Float, heading: Boolean = false): TextView =
        TextView(context).apply {
            setText(resource)
            textSize = sizeSp
            letterSpacing = 0f
            setTextColor(Palette.ink)
            breakStrategy = Layout.BREAK_STRATEGY_HIGH_QUALITY
            if (heading) {
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                setAccessibilityHeading(true)
            }
        }

    class NavigationGroup(context: Context, profile: UiDisplayProfile) : LinearLayout(context) {
        // Let large text use the extra width instead of growing both outer and inner margins.
        private val inset = dp(context, profile.spacing(12).coerceAtMost(12))
        private val labelStart = inset + dp(context, profile.headingIcon) + dp(context, profile.spacing(12))

        init {
            orientation = VERTICAL
            background = fieldBackground(context, profile)
            clipToOutline = true
        }

        fun addRow(row: View) {
            if (childCount > 0) addView(View(context).apply {
                setBackgroundColor(Palette.divider)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LayoutParams(LayoutParams.MATCH_PARENT, dp(context, 1)).apply {
                marginStart = labelStart
                marginEnd = inset
            })
            row.setPaddingRelative(inset, row.paddingTop, inset, row.paddingBottom)
            addView(row, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        }
    }

    fun input(view: EditText, profile: UiDisplayProfile): EditText = view.apply {
        textSize = profile.font(16)
        letterSpacing = 0f
        minimumHeight = dp(context, profile.touchTarget)
        setPadding(dp(context, profile.spacing(12)), dp(context, profile.spacing(8)),
            dp(context, profile.spacing(12)), dp(context, profile.spacing(8)))
    }

    fun command(view: Button, profile: UiDisplayProfile, drawable: Int? = null,
        role: UiSemantics.CommandRole? = null): Button = view.apply {
        text(this, profile, 14)
        isAllCaps = false
        minWidth = 0
        minimumWidth = dp(context, profile.touchTarget)
        minimumHeight = dp(context, profile.touchTarget)
        minHeight = dp(context, profile.touchTarget)
        elevation = 0f
        stateListAnimator = null
        gravity = Gravity.CENTER
        setPadding(dp(context, profile.spacing(12)), dp(context, profile.spacing(8)),
            dp(context, profile.spacing(12)), dp(context, profile.spacing(8)))
        drawable?.let { resource ->
            val glyph = context.getDrawable(resource)?.mutate()?.apply {
                val edge = dp(context, profile.toolbarGlyph)
                setBounds(0, 0, edge, edge)
                setTint(Palette.accent)
            }
            setCompoundDrawablesRelative(glyph, null, null, null)
            compoundDrawablePadding = dp(context, profile.spacing(8))
        }
        role?.let { UiSemantics.command(this, profile, it) }
    }

    fun icon(view: ImageButton, profile: UiDisplayProfile, role: UiSemantics.CommandRole? = null): ImageButton = view.apply {
        val inset = dp(context, (profile.touchTarget - profile.toolbarGlyph) / 2)
        setPadding(inset, inset, inset, inset)
        minimumWidth = dp(context, profile.touchTarget)
        minimumHeight = dp(context, profile.touchTarget)
        role?.let { UiSemantics.icon(this, it) }
    }

    fun dialogContent(context: Context, content: View): ScrollView = ScrollView(context).apply {
        isFillViewport = false
        isVerticalScrollBarEnabled = true
        addView(content, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
    }

    fun dialog(dialog: AlertDialog, profile: UiDisplayProfile,
        positiveRole: UiSemantics.CommandRole = UiSemantics.CommandRole.PRIMARY) {
        dialog.findViewById<TextView>(android.R.id.message)?.let { text(it, profile) }
        listOf(AlertDialog.BUTTON_POSITIVE, AlertDialog.BUTTON_NEGATIVE, AlertDialog.BUTTON_NEUTRAL)
            .forEach { which -> dialog.getButton(which)?.let {
                val role = if (which == AlertDialog.BUTTON_POSITIVE) positiveRole else UiSemantics.CommandRole.SECONDARY
                command(it, profile, role = role)
                // Native dialog buttons are borderless; tinting a transparent drawable leaves white text invisible.
                val fill = when (role) {
                    UiSemantics.CommandRole.PRIMARY -> Palette.accent
                    UiSemantics.CommandRole.SECONDARY -> UiSemantics.Tone.NEUTRAL.surface
                    UiSemantics.CommandRole.DANGER -> UiSemantics.Tone.ERROR.surface
                }
                it.backgroundTintList = null
                it.background = RippleDrawable(ColorStateList.valueOf(0x22000000), GradientDrawable().apply {
                    setColor(fill); cornerRadius = dp(it.context, profile.corner).toFloat()
                }, null)
            } }
    }

    fun fieldBackground(context: Context, profile: UiDisplayProfile) = GradientDrawable().apply {
        setColor(Palette.surface)
        cornerRadius = dp(context, profile.corner).toFloat()
        setStroke(dp(context, 1), Palette.divider)
    }

    private fun dp(context: Context, value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
}

/** Exposes existing, same-scope controls; owners keep their listeners and lifecycle. */
internal interface SettingsPageHeaderProvider {
    fun takeHeaderNavigation(): View? = null
    fun takeHeaderRefresh(): View? = null
}

internal object SettingsPageHeader {
    fun merge(header: LinearLayout, title: View, page: SettingsPageHeaderProvider,
        profile: UiDisplayProfile): Boolean {
        val navigation = page.takeHeaderNavigation()
        val refresh = page.takeHeaderRefresh()
        if (navigation == null && refresh == null) return false
        if (navigation != null) {
            (navigation.parent as? ViewGroup)?.removeView(navigation)
            val index = header.indexOfChild(title)
            check(index >= 0)
            header.removeView(title)
            val scroll = HorizontalScrollView(header.context).apply {
                tag = "settings-header:navigation"
                isHorizontalScrollBarEnabled = false
                addView(navigation, ViewGroup.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                fun revealSelection() {
                    fun selected(view: View): View? {
                        if (view is RadioButton && view.isChecked || view.isSelected && view.isClickable) return view
                        return (view as? ViewGroup)?.let { group ->
                            (0 until group.childCount).firstNotNullOfOrNull { selected(group.getChildAt(it)) }
                        }
                    }
                    selected(navigation)?.let { active ->
                        active.requestRectangleOnScreen(android.graphics.Rect(0, 0, active.width, active.height), false)
                    }
                }
                addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> post { revealSelection() } }
            }
            val center = object : FrameLayout(header.context), android.view.ViewTreeObserver.OnPreDrawListener {
                init {
                    addView(scroll, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
                    addView(title, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT, Gravity.CENTER_VERTICAL))
                }
                override fun onAttachedToWindow() {
                    super.onAttachedToWindow(); viewTreeObserver.addOnPreDrawListener(this)
                }
                override fun onDetachedFromWindow() {
                    if (viewTreeObserver.isAlive) viewTreeObserver.removeOnPreDrawListener(this)
                    super.onDetachedFromWindow()
                }
                override fun onPreDraw(): Boolean {
                    val showNavigation = navigation.visibility == View.VISIBLE
                    val nextTitle = if (showNavigation) View.GONE else View.VISIBLE
                    val nextScroll = if (showNavigation) View.VISIBLE else View.GONE
                    if (title.visibility == nextTitle && scroll.visibility == nextScroll) return true
                    title.visibility = nextTitle; scroll.visibility = nextScroll
                    return false
                }
            }
            header.addView(center, index, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        }
        refresh?.let {
            (it.parent as? ViewGroup)?.removeView(it)
            header.addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        header.tag = "settings-header:merged"
        header.minimumHeight = dp(header.context, profile.touchTarget)
        return true
    }

    private fun dp(context: Context, value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
}

/** Wrap existing toolbar/actions by their measured width, without shrinking text or touch targets. */
internal class SettingsActionRow(context: Context, private val profile: UiDisplayProfile) : LinearLayout(context) {
    private data class Item(val view: View, val params: LayoutParams, val preferred: Int)
    private data class Row(val items: List<Item>, val height: Int)
    private var rows = emptyList<Row>()
    private val gap get() = dp(profile.spacing(8))

    init {
        orientation = HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        if (MeasureSpec.getMode(widthMeasureSpec) == MeasureSpec.UNSPECIFIED) {
            rows = emptyList()
            super.onMeasure(widthMeasureSpec, heightMeasureSpec)
            return
        }
        val width = MeasureSpec.getSize(widthMeasureSpec)
        val available = (width - paddingLeft - paddingRight).coerceAtLeast(0)
        val groups = mutableListOf<MutableList<Item>>()
        var group = mutableListOf<Item>()
        var used = 0
        for (index in 0 until childCount) {
            val child = getChildAt(index)
            if (child.visibility == GONE) continue
            val params = child.layoutParams as LayoutParams
            params.resolveLayoutDirection(layoutDirection)
            val margins = params.leftMargin + params.rightMargin
            val limit = (available - margins).coerceAtLeast(0)
            val fixed = params.width >= 0 && params.weight == 0f
            val childWidth = if (fixed) params.width.coerceAtMost(limit) else limit
            child.measure(MeasureSpec.makeMeasureSpec(childWidth, if (fixed) MeasureSpec.EXACTLY else MeasureSpec.AT_MOST),
                getChildMeasureSpec(heightMeasureSpec, paddingTop + paddingBottom + params.topMargin + params.bottomMargin, params.height))
            val preferred = if (params.weight > 0f && child !is Button)
                min(child.measuredWidth.coerceAtLeast(child.minimumWidth), dp(120)) else child.measuredWidth
            val contribution = preferred + margins + if (group.isEmpty()) 0 else gap
            if (group.isNotEmpty() && used + contribution > available) {
                groups.add(group)
                group = mutableListOf()
                used = 0
            }
            used += preferred + margins + if (group.isEmpty()) 0 else gap
            group.add(Item(child, params, preferred))
        }
        if (group.isNotEmpty()) groups.add(group)
        var state = 0
        rows = groups.map { items ->
            val occupied = items.sumOf { it.preferred + it.params.leftMargin + it.params.rightMargin } + gap * (items.size - 1)
            val free = (available - occupied).coerceAtLeast(0)
            val weight = items.sumOf { it.params.weight.toDouble() }.toFloat()
            var assigned = 0
            val weighted = items.filter { it.params.weight > 0f }
            var height = 0
            items.forEach { item ->
                val extra = if (item.params.weight <= 0f || weight <= 0f) 0
                    else if (item === weighted.last()) free - assigned
                    else (free * item.params.weight / weight).toInt()
                if (item.params.weight > 0f) assigned += extra
                val childWidth = item.preferred + extra
                item.view.measure(MeasureSpec.makeMeasureSpec(childWidth, MeasureSpec.EXACTLY),
                    getChildMeasureSpec(heightMeasureSpec, paddingTop + paddingBottom + item.params.topMargin + item.params.bottomMargin, item.params.height))
                height = max(height, item.view.measuredHeight + item.params.topMargin + item.params.bottomMargin)
                state = combineMeasuredStates(state, item.view.measuredState)
            }
            Row(items, height)
        }
        val height = paddingTop + paddingBottom + rows.sumOf { it.height } + gap * (rows.size - 1).coerceAtLeast(0)
        setMeasuredDimension(resolveSizeAndState(width, widthMeasureSpec, state),
            resolveSizeAndState(height, heightMeasureSpec, state shl MEASURED_HEIGHT_STATE_SHIFT))
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        if (rows.isEmpty()) { super.onLayout(changed, left, top, right, bottom); return }
        val rtl = layoutDirection == LAYOUT_DIRECTION_RTL
        var y = paddingTop
        rows.forEach { row ->
            val occupied = row.items.sumOf { it.view.measuredWidth + it.params.leftMargin + it.params.rightMargin } + gap * (row.items.size - 1)
            val remaining = (width - paddingLeft - paddingRight - occupied).coerceAtLeast(0)
            val align = Gravity.getAbsoluteGravity(gravity, layoutDirection) and Gravity.HORIZONTAL_GRAVITY_MASK
            val offset = when (align) { Gravity.CENTER_HORIZONTAL -> remaining / 2; Gravity.RIGHT -> if (rtl) 0 else remaining; else -> if (rtl) remaining else 0 }
            var x = if (rtl) width - paddingRight - offset else paddingLeft + offset
            row.items.forEach { item ->
                val child = item.view
                val margins = item.params
                val childY = y + margins.topMargin + (row.height - child.measuredHeight - margins.topMargin - margins.bottomMargin) / 2
                val childX = if (rtl) x - margins.rightMargin - child.measuredWidth else x + margins.leftMargin
                child.layout(childX, childY, childX + child.measuredWidth, childY + child.measuredHeight)
                val advance = child.measuredWidth + margins.leftMargin + margins.rightMargin + gap
                x += if (rtl) -advance else advance
            }
            y += row.height + gap
        }
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}

/** Retain RadioGroup's exclusivity while large labels become a readable single-column choice list. */
internal class SettingsChoiceGroup(context: Context, private val profile: UiDisplayProfile) : RadioGroup(context) {
    init { isBaselineAligned = false; gravity = Gravity.CENTER_VERTICAL }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val visible = (0 until childCount).map(::getChildAt).filter { it.visibility != GONE }
        visible.forEach { child ->
            child.minimumWidth = max(child.minimumWidth, (profile.touchTarget * resources.displayMetrics.density + .5f).toInt())
        }
        val available = (MeasureSpec.getSize(widthMeasureSpec) - paddingLeft - paddingRight).coerceAtLeast(0)
        val share = if (visible.isEmpty()) available else available / visible.size
        val unbounded = MeasureSpec.getMode(widthMeasureSpec) == MeasureSpec.UNSPECIFIED
        val vertical = !unbounded && visible.any { child ->
            val label = child as? TextView
            val params = child.layoutParams as LayoutParams
            val needed = if (label == null) child.minimumWidth else
                ceil(Layout.getDesiredWidth(label.text, label.paint).toDouble()).toInt() + label.compoundPaddingLeft + label.compoundPaddingRight
            share < max(child.minimumWidth, needed) + params.marginStart + params.marginEnd
        }
        orientation = if (vertical) VERTICAL else HORIZONTAL
        visible.forEach { child ->
            val params = child.layoutParams as LayoutParams
            params.width = when {
                vertical -> LayoutParams.MATCH_PARENT
                unbounded -> LayoutParams.WRAP_CONTENT
                else -> 0
            }
            params.height = LayoutParams.WRAP_CONTENT
            params.weight = if (vertical || unbounded) 0f else 1f
        }
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }
}
