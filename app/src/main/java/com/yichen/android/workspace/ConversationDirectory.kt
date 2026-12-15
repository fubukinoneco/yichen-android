package com.yichen.android.workspace

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import com.yichen.android.NavigationCategory
import com.yichen.android.Palette
import com.yichen.android.R
import com.yichen.android.UiDisplayProfile

/** The same destinations appear in the drawer and in the full-width directory. */
internal class ConversationDirectory(private val context: Context, private val profile: UiDisplayProfile) {
    private fun dp(value: Int) = (value * context.resources.displayMetrics.density + 0.5f).toInt()
    private fun gap(value: Int) = dp(profile.spacing(value))

    private fun label(value: String, size: Int, ink: Int, bold: Boolean = false) = TextView(context).apply {
        text = value
        textSize = profile.font(size)
        setTextColor(ink)
        if (bold) setTypeface(typeface, Typeface.BOLD)
        maxLines = 1
        ellipsize = TextUtils.TruncateAt.END
    }

    private fun surface(color: Int) = GradientDrawable().apply {
        cornerRadius = dp(profile.corner).toFloat()
        setColor(color)
    }

    private fun rowBackground(color: Int) =
        RippleDrawable(ColorStateList.valueOf(Palette.ripple), surface(color), surface(Color.WHITE))

    fun item(title: String, icon: Int, detail: String? = null, selected: Boolean = false,
        unread: Long = 0L, leading: View? = null, enabled: Boolean = true, destructive: Boolean = false,
        action: (() -> Unit)? = null): LinearLayout {
        val local = icon == R.drawable.ic_category_beichen
        val ink = when {
            !enabled -> Palette.muted
            destructive -> Palette.error
            selected -> Palette.accent
            else -> Palette.ink
        }
        val iconColor = when {
            destructive || selected || !enabled -> ink
            local -> NavigationCategory.KNOWLEDGE.ink
            icon == R.drawable.ic_ui_layers -> NavigationCategory.CREATIVE.ink
            icon == R.drawable.ic_ui_sparkles -> Palette.accent
            else -> Palette.muted
        }
        val line = detail?.takeIf { it.isNotBlank() }
        val badge = unread.coerceAtLeast(0L)
        return LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            isSelected = selected
            minimumHeight = dp(profile.touchTarget)
            setPaddingRelative(gap(10), gap(5), gap(10), gap(5))
            background = rowBackground(if (selected) Palette.accentSoft else Color.TRANSPARENT)
            if (action != null) {
                isFocusable = true
                setOnClickListener { action() }
            }
            isEnabled = enabled
            contentDescription = listOfNotNull(title, line, if (badge > 0) "${badge} 条未读" else null).joinToString("，")
            val edge = dp(profile.conversationIconBox)
            val image = leading ?: ImageView(context).apply {
                setImageResource(icon)
                imageTintList = ColorStateList.valueOf(iconColor)
                val padding = ((edge - dp(profile.toolbarGlyph)) / 2).coerceAtLeast(0)
                setPadding(padding, padding, padding, padding)
                if (local && !selected) background = surface(Palette.blueSoft)
            }
            image.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            addView(image, LinearLayout.LayoutParams(edge, edge))
            addView(LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
                addView(label(title, 17, ink, selected || local || badge > 0))
                if (line != null) addView(label(line, 14, Palette.muted))
            }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f).apply { marginStart = gap(10) })
            if (badge > 0) addView(label(if (badge > 99) "99+" else badge.toString(), 13, Palette.surface, true).apply {
                gravity = Gravity.CENTER
                minimumWidth = dp(21)
                minimumHeight = dp(21)
                setPaddingRelative(gap(5), 0, gap(5), 0)
                background = GradientDrawable().apply { setColor(Palette.accent); cornerRadius = dp(18).toFloat() }
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { marginStart = gap(6) })
        }
    }

    fun home(action: () -> Unit) = item("本机北辰中枢", R.drawable.ic_category_beichen, action = action)

    fun tabs(labels: List<String>, selected: Int, action: (Int) -> Unit): LinearLayout =
        LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            isBaselineAligned = false
            labels.forEachIndexed { index, title ->
                val current = index == selected
                val tab = FrameLayout(context).apply {
                    minimumHeight = dp(profile.touchTarget)
                    isSelected = current
                    isFocusable = true
                    contentDescription = title
                    background = rowBackground(Color.TRANSPARENT)
                    addView(label(title, 17, if (current) Palette.accent else Palette.muted, current).apply {
                        gravity = Gravity.CENTER
                        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                    }, FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT, Gravity.CENTER))
                    addView(View(context).apply {
                        setBackgroundColor(if (current) Palette.accent else Palette.divider)
                    }, FrameLayout.LayoutParams(MATCH_PARENT, if (current) dp(2) else dp(1), Gravity.BOTTOM))
                    setOnClickListener { if (!current) action(index) }
                }
                addView(tab, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            }
        }

    fun section(title: String) = label(title, 15, Palette.muted, true).apply {
        isAccessibilityHeading = true
        setPaddingRelative(gap(10), gap(12), gap(8), gap(4))
    }

    fun divider(): View = View(context).apply {
        setBackgroundColor(Palette.divider)
        layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, dp(1))
    }
}
