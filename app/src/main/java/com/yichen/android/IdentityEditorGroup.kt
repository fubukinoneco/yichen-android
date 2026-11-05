package com.yichen.android

import android.content.Context
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import kotlin.math.max

/** One identity object: prominent portrait, attached quiet tools, flexible descriptive content. */
internal class IdentityEditorGroup(context: Context, private val profile: UiDisplayProfile,
    private val portrait: View, actions: List<View>, private val details: View) : LinearLayout(context) {
    private val portraitSide = max(profile.avatarBox, profile.touchTarget + profile.toolbarGlyph)
    private val leadingWidth = max(portraitSide, actions.size * profile.touchTarget)
    private val tools = LinearLayout(context).apply {
        orientation = HORIZONTAL; gravity = Gravity.CENTER
        actions.forEach { addView(it, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))) }
    }
    private val leading = LinearLayout(context).apply {
        gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
        addView(portrait, LayoutParams(dp(portraitSide), dp(portraitSide)))
        addView(tools)
    }
    private var stacked: Boolean? = null

    init {
        tag = "identity-editor:group"
        addView(leading); addView(details)
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val available = MeasureSpec.getSize(widthMeasureSpec) - paddingLeft - paddingRight
        val textReserve = max(144f, profile.font(16) * resources.configuration.fontScale * 6.5f)
        val vertical = available < dp(leadingWidth + profile.spacing(12)) + dp(textReserve.toInt())
        if (stacked != vertical) {
            stacked = vertical
            orientation = if (vertical) VERTICAL else HORIZONTAL
            leading.orientation = if (vertical) HORIZONTAL else VERTICAL
            leading.gravity = if (vertical) Gravity.CENTER_VERTICAL else Gravity.TOP or Gravity.CENTER_HORIZONTAL
            leading.layoutParams = LayoutParams(if (vertical) LayoutParams.MATCH_PARENT else dp(leadingWidth), LayoutParams.WRAP_CONTENT)
            portrait.layoutParams = LayoutParams(dp(portraitSide), dp(portraitSide)).apply {
                if (vertical) marginEnd = dp(profile.spacing(8))
            }
            details.layoutParams = if (vertical) LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(profile.spacing(8))
            } else LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = dp(profile.spacing(12)) }
        }
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}
