package com.yichen.android

import android.app.Instrumentation
import android.app.Activity
import android.content.Context
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.util.TypedValue
import android.view.ContextThemeWrapper
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.atomic.AtomicReference

/** Detached original Android Views and synthetic records only; no owner, identity, storage or model. */
internal object ChatProgressCompactViewProbe {
    fun verifyNativeFixture(context: Activity, instrumentation: Instrumentation, report: JSONObject,
        evidenceDirectory: File) {
        val failure = AtomicReference<Throwable>()
        val cases = JSONArray()
        instrumentation.runOnMainSync {
            try {
                for (fontScale in listOf(1f, 1.3f)) {
                    val configuration = Configuration(context.resources.configuration).apply { this.fontScale = fontScale }
                    val themed = ContextThemeWrapper(context.createConfigurationContext(configuration), context.theme)
                    for (percent in (listOf(90, 100, 110, 125) + UiDisplayProfile.supported).distinct()) {
                        for (widthDp in listOf(320, 411)) for (longLabel in listOf(false, true)) {
                            val result = JSONObject().put("requested_percent", percent).put("width_dp", widthDp)
                                .put("font_scale", fontScale).put("long_label", longLabel).put("passed", false)
                            cases.put(result)
                            verifyCase(themed, UiDisplayProfile.resolve(percent), widthDp, longLabel, result,
                                if (fontScale == 1.3f && percent in listOf(100, 150) && widthDp == 320 && longLabel)
                                    File(evidenceDirectory, "chat-progress-compact-$percent-font130.png") else null,
                                context.window.decorView as ViewGroup)
                        }
                    }
                }
            } catch (error: Throwable) { failure.set(error) }
        }
        report.put("chat_progress_compact", JSONObject().put("passed", failure.get() == null)
            .put("coverage", "actual_android_detached_geometry_native_bitmap_and_attached_accessibility_node")
            .put("fixture", "synthetic_records_no_owner_no_auth_no_storage_no_python_no_model")
            .put("registered_identity", false).put("paid_calls", 0).put("cases", cases))
        failure.get()?.let { throw it }
    }

    private fun verifyCase(context: Context, profile: UiDisplayProfile, widthDp: Int, longLabel: Boolean,
        result: JSONObject, image: File?, windowHost: ViewGroup) {
        val muted = Color.rgb(108, 112, 122)
        val errorColor = Color.rgb(183, 59, 64)
        val group = ChatProgressGroupView(context, profile, muted, errorColor)
        val toolName = "synthetic." + "long_tool_name_".repeat(15)
        val reasoning = ConversationReasoning("Synthetic selectable reasoning", "fixture-invocation", "tool_round",
            listOf("fixture-call"), 1L, false)
        val original = listOf(
            ChatMessage(MessageRole.SYSTEM, "Synthetic budget detail", progress = ChatProgress("budget", "notice")),
            ChatMessage(MessageRole.SYSTEM, "Synthetic tool detail", progress = ChatProgress("tool_call", "progress",
                "synthetic.tool", "fixture-call"), reasoning = listOf(reasoning)),
            if (longLabel) ChatMessage(MessageRole.SYSTEM, "Synthetic failure detail", isError = true,
                progress = ChatProgress("tool_result", "error", toolName, "fixture-call"))
            else ChatMessage(MessageRole.SYSTEM, "Synthetic thinking detail", progress = ChatProgress("thinking", "success")))
        original.forEach(group::append)
        val parent = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            addView(group, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        val header = group.findViewWithTag<LinearLayout>("chat:progress:toggle")
        val title = header.getChildAt(1) as TextView
        val arrow = header.getChildAt(2) as ImageView
        fun measure() {
            parent.measure(View.MeasureSpec.makeMeasureSpec(dp(context, widthDp), View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
            parent.layout(0, 0, parent.measuredWidth, parent.measuredHeight)
        }
        fun verifyBounds() {
            check(header.width <= group.width - group.paddingLeft - group.paddingRight)
            check(title.left >= 0 && title.right <= arrow.left && arrow.right <= header.width)
            check(arrow.left - title.right == dp(context, profile.spacing(6)))
            check(title.layout.getLineTop(0) >= 0 && title.layout.getLineBottom(0) <=
                title.height - title.compoundPaddingTop - title.compoundPaddingBottom) { "compact_title_clipped" }
        }
        measure(); verifyBounds()
        check((group.background as ColorDrawable).color == Color.TRANSPARENT)
        check(header.height in dp(context, 28)..dp(context, 40) && header.height < dp(context, profile.touchTarget))
        check(header.layoutParams.width == ViewGroup.LayoutParams.WRAP_CONTENT && header.isClickable && header.isFocusable)
        result.put("background_class", header.background?.javaClass?.name ?: JSONObject.NULL)
            .put("attached_to_window", header.isAttachedToWindow).put("in_touch_mode", header.isInTouchMode)
            .put("focusable_in_touch_mode", header.isFocusableInTouchMode)
            .put("focus_request_result", header.requestFocus()).put("keyboard_event_tested", false)
        check(header.background != null) { "compact_header_feedback_missing" }
        check(header.hasFocusable()) { "compact_header_not_keyboard_focusable" }
        check(title.textSize == TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP,
            profile.font(12), context.resources.displayMetrics))
        check(group.recordCount == 3 && !group.isExpanded && group.getChildAt(1).visibility == View.GONE)
        val expandedLabel = context.getString(R.string.ui_progress_expand, title.text)
        check(header.contentDescription == expandedLabel)
        // Android leaves detached accessibility nodes empty until real window attachment.
        windowHost.addView(parent, ViewGroup.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT))
        try {
            check(header.isAttachedToWindow) { "compact_accessibility_window_not_attached" }
            val node = header.createAccessibilityNodeInfo()
            check(node.isClickable && node.contentDescription == expandedLabel) { "compact_accessibility_node_invalid" }
            result.put("accessibility_attached_tested", true).put("accessibility_node_clickable", node.isClickable)
        } finally { windowHost.removeView(parent) }
        check(title.currentTextColor == if (longLabel) errorColor else muted)
        if (longLabel) {
            check(title.layout.getEllipsisCount(0) > 0 && header.contentDescription.contains(toolName))
        } else check(header.width < group.width - group.paddingLeft - group.paddingRight)
        result.put("effective_percent", profile.percent).put("header_height_dp", header.height / context.resources.displayMetrics.density)
            .put("header_width_px", header.width).put("group_width_px", group.width)
            .put("ellipsis", title.layout.getEllipsisCount(0) > 0)
        check(header.performClick()); measure(); verifyBounds()
        val detail = group.getChildAt(1) as LinearLayout
        check(group.isExpanded && group.recordCount == 3 && detail.childCount == 3 && arrow.rotation == 90f)
        check(header.contentDescription == context.getString(R.string.ui_progress_collapse, title.text))
        val texts = (0 until detail.childCount).flatMap { index ->
            val block = detail.getChildAt(index) as LinearLayout
            (0 until block.childCount).map { block.getChildAt(it) as TextView }
        }
        check(texts.map { it.text.toString() } == listOf(original[0].text, reasoning.text, original[1].text, original[2].text))
        check(texts.all { it.isTextSelectable } && texts.last().currentTextColor == if (longLabel) errorColor else muted)
        if (image != null) {
            val bitmap = Bitmap.createBitmap(parent.width, parent.height, Bitmap.Config.ARGB_8888)
            try {
                val canvas = Canvas(bitmap).apply { drawColor(Color.rgb(246, 247, 249)) }
                parent.draw(canvas)
                image.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
                result.put("native_view_render", image.name)
            } finally { bitmap.recycle() }
        }
        val added = ChatMessage(MessageRole.SYSTEM, "Synthetic appended detail", progress = ChatProgress("budget", "notice"))
        group.append(added)
        check(group.recordCount == 4 && detail.childCount == 4)
        check(header.performClick()); measure()
        check(!group.isExpanded && group.recordCount == 4 && detail.childCount == 0 && arrow.rotation == 0f)
        check(header.performClick()); measure()
        check(group.isExpanded && detail.childCount == 4)
        check(original.map { it.role }.all { it == MessageRole.SYSTEM } && original[1].reasoning.single() == reasoning)
        result.put("records_retained", group.recordCount).put("full_selectable_details", true)
            .put("expand_collapse_accessibility_and_focus_capability", true).put("passed", true)
    }

    private fun dp(context: Context, value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
}
