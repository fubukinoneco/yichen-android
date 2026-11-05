package com.yichen.android

import android.content.Context
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.widget.ImageButton
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView

/** Literal sidebar data only: no identity, weather owner, location, or network. */
internal object DrawerPersonalHeaderFixtures {
    fun cases(context: Context, profile: UiDisplayProfile): List<ObjectCompositionCase> =
        listOf(false, true).flatMap { compact -> listOf(false, true).map { weather ->
            build(context, profile, compact, weather)
        } }

    private fun build(context: Context, profile: UiDisplayProfile, compact: Boolean, weather: Boolean): ObjectCompositionCase {
        fun dp(value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
        var clicks = 0
        val personal = LinearLayout(context).apply {
            gravity = Gravity.CENTER_VERTICAL; minimumHeight = dp(profile.touchTarget)
            setOnClickListener { clicks += 1 }
        }
        personal.addView(ImageView(context).apply {
            setImageResource(R.drawable.ic_ui_user)
            visibility = if (compact) View.GONE else View.VISIBLE
        }, LinearLayout.LayoutParams(dp(40), dp(40)))
        val labels = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(if (compact) 0 else dp(profile.spacing(10)), 0, dp(profile.spacing(4)), 0)
        }
        listOf("很长的用户昵称用于检查省略", "123").forEachIndexed { index, value ->
            labels.addView(TextView(context).apply {
                text = value; textSize = profile.font(if (index == 0) 16 else 13)
                maxLines = 1; ellipsize = TextUtils.TruncateAt.END
                if (index == 1 && compact) visibility = View.GONE
            })
        }
        personal.addView(labels, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        val date = TextView(context).apply {
            text = "10/16\n周五" + if (weather) "\n晴 23°C" else ""
            textSize = profile.font(13); maxLines = 3; ellipsize = TextUtils.TruncateAt.END
            minimumHeight = dp(profile.touchTarget); gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(profile.spacing(4)), 0, dp(profile.spacing(4)), 0)
            setOnClickListener { clicks += 10 }
        }
        fun tool(icon: Int, description: String, increment: Int) = ImageButton(context).apply {
            setImageResource(icon); contentDescription = description
            SettingsLayout.icon(this, profile)
            setOnClickListener { clicks += increment }
        }
        val planning = tool(R.drawable.ic_ui_calendar, "计划", 100)
        val refresh = Button(context).apply {
            contentDescription = "刷新天气"
            setOnClickListener { clicks += 1000 }
        }
        val settings = tool(R.drawable.ic_ui_settings, "设置", 10000)
        val header = DrawerPersonalHeader(context, profile, personal, date, planning, refresh, settings)
        val page = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            val inset = dp(profile.spacing(20))
            setPadding(inset, 0, inset, 0)
            addView(header, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
            addView(header.details, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        }
        val name = "drawer-${if (compact) "compact" else "normal"}-${if (weather) "weather" else "date"}"
        return ObjectCompositionCase(name, page, verify = {
            check(clicks == 0) { "fixture_drawer_layout_triggered_action" }
            check(header.orientation == LinearLayout.HORIZONTAL && personal.parent === header && date.parent === header.details)
            val visible = listOf(personal, planning, settings).filter { it.visibility == View.VISIBLE }
            visible.zipWithNext().forEach { (left, right) ->
                check(left.right <= right.left && left.top < right.bottom && right.top < left.bottom) {
                    "fixture_drawer_header_not_one_band"
                }
            }
            check(visible.all { it.width > 0 && it.height >= dp(profile.touchTarget) && it.bottom <= header.height })
            check(date.right <= refresh.left && date.top < refresh.bottom && refresh.top < date.bottom)
            check(date.layout.getLineEnd(0) == "10/16\n".length) { "fixture_drawer_date_wrapped" }
            check(refresh.width >= dp(profile.touchTarget) && refresh.height >= dp(profile.touchTarget))
            check(refresh.text.toString() == "刷新天气" && refresh.layout.lineCount == 1)
            personal.performClick(); date.performClick(); refresh.performClick(); settings.performClick()
            check(clicks == 11011) { "fixture_drawer_listener_changed" }
            refresh.isEnabled = false
            check(refresh.parent === header.details && !refresh.isEnabled)
        })
    }
}
