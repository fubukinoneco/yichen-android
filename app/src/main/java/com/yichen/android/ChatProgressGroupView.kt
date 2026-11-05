package com.yichen.android

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView

/** Consecutive evidence is grouped only in the view, never in the stored records. */
internal class ChatProgressGroupView(context: Context, private val profile: UiDisplayProfile,
    private val muted: Int, private val errorColor: Int) : LinearLayout(context) {
    private val records = mutableListOf<ChatMessage>()
    private val title = TextView(context)
    private val arrow = ImageView(context)
    private val detail = LinearLayout(context).apply { orientation = VERTICAL; visibility = GONE }
    val recordCount: Int get() = records.size
    val isExpanded: Boolean get() = detail.visibility == VISIBLE

    init {
        orientation = VERTICAL
        tag = "chat:progress:group"
        setPadding(dp(profile.spacing(12)), dp(2), dp(profile.spacing(12)), dp(2))
        val header = object : LinearLayout(context) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                // Bound only the label; the toggle keeps its natural width and adjacent chevron.
                title.maxWidth = if (MeasureSpec.getMode(widthMeasureSpec) == MeasureSpec.UNSPECIFIED) Int.MAX_VALUE
                    else (MeasureSpec.getSize(widthMeasureSpec) - paddingLeft - paddingRight -
                        2 * dp(14) - 2 * dp(profile.spacing(6))).coerceAtLeast(0)
                super.onMeasure(widthMeasureSpec, heightMeasureSpec)
            }
        }.apply {
            orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            minimumHeight = dp(28)
            setPadding(0, dp(3), 0, dp(3))
            isClickable = true; isFocusable = true
            tag = "chat:progress:toggle"
            val feedback = TypedValue()
            if (context.theme.resolveAttribute(android.R.attr.selectableItemBackground, feedback, true))
                setBackgroundResource(feedback.resourceId)
        }
        val icon = ImageView(context).apply {
            setImageResource(R.drawable.ic_ui_sliders)
            imageTintList = ColorStateList.valueOf(muted)
            importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        header.addView(icon, LayoutParams(dp(14), dp(14)).apply { marginEnd = dp(profile.spacing(6)) })
        title.apply {
            textSize = profile.font(12)
            setTextColor(muted); maxLines = 1; ellipsize = TextUtils.TruncateAt.END
        }
        header.addView(title, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        arrow.apply {
            setImageResource(R.drawable.ic_ui_chevron_right)
            imageTintList = ColorStateList.valueOf(muted)
            importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        header.addView(arrow, LayoutParams(dp(14), dp(14)).apply { marginStart = dp(profile.spacing(6)) })
        header.setOnClickListener {
            if (isExpanded) { detail.removeAllViews(); detail.visibility = GONE }
            else { records.forEach(::addDetail); detail.visibility = VISIBLE }
            arrow.rotation = if (isExpanded) 90f else 0f
            refreshTitle()
        }
        addView(header, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        addView(detail, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        setBackgroundColor(Color.TRANSPARENT)
    }

    fun append(message: ChatMessage) {
        require(message.progress != null)
        records.add(message)
        if (isExpanded) addDetail(message)
        refreshTitle()
    }

    fun removeOldest(): Int {
        check(records.size > 1)
        records.removeAt(0)
        val removedHeight = if (isExpanded) detail.getChildAt(0).height else 0
        if (isExpanded) detail.removeViewAt(0)
        refreshTitle()
        return removedHeight
    }

    private fun refreshTitle() {
        val latest = records.lastOrNull() ?: return
        val progress = requireNotNull(latest.progress)
        val label = context.getString(ActivityPresentation.progressLabel(progress))
        val summary = progress.toolName?.let { "$label · $it" } ?: label
        title.text = if (records.size > 1) context.getString(R.string.ui_progress_group_summary, summary, records.size) else summary
        title.setTextColor(if (records.any { it.isError }) errorColor else muted)
        getChildAt(0).contentDescription = context.getString(
            if (isExpanded) R.string.ui_progress_collapse else R.string.ui_progress_expand, title.text)
    }

    private fun addDetail(message: ChatMessage) {
        val block = LinearLayout(context).apply { orientation = VERTICAL }
        for (reasoning in message.reasoning) {
            block.addView(TextView(context).apply {
                tag = "chat:reasoning"; text = reasoning.text; textSize = profile.font(13)
                setTextColor(muted); setTextIsSelectable(true)
                setPadding(dp(22), dp(profile.spacing(3)), 0, dp(profile.spacing(5)))
            })
            if (reasoning.truncated) block.addView(TextView(context).apply {
                setText(R.string.ui_cot_truncated); textSize = profile.font(12); setTextColor(muted)
                setPadding(dp(22), 0, 0, dp(profile.spacing(5)))
            })
        }
        if (message.text.isNotEmpty()) block.addView(TextView(context).apply {
            text = message.text; textSize = profile.font(13)
            setTextColor(if (message.isError) errorColor else muted)
            setTextIsSelectable(true)
            setPadding(dp(22), dp(profile.spacing(3)), 0, dp(profile.spacing(5)))
        }, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        detail.addView(block, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}
