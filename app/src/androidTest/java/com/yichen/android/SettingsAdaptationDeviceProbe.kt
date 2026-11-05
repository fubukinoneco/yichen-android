package com.yichen.android

import android.app.Instrumentation
import android.content.Context
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Rect
import android.view.ContextThemeWrapper
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.atomic.AtomicReference

/** Real Android measurement/rendering only. No owner, identity, source data or model. */
internal object SettingsAdaptationDeviceProbe {
    private class LayoutFailure(message: String, val node: JSONObject) : IllegalStateException(message)
    fun failureDetails(error: Throwable): JSONObject? = (error as? LayoutFailure)?.node

    fun verifyAttachedWindow(root: View, profile: UiDisplayProfile, allowBoundedPreviews: Boolean = false) {
        check(root.isAttachedToWindow && root.isShown && root.width > 0 && root.height > 0) { "settings_window_not_laid_out" }
        verifyRows(root, profile)
        verifyChoices(root, profile)
        verifyTextViewport(root, allowBoundedPreviews)
    }

    fun verifyNativeFixture(activity: MaintenanceFixtureActivity, instrumentation: Instrumentation,
        report: JSONObject, evidenceDirectory: File, onlyCase: String? = null) {
        val allowed = listOf("entry_pages", "memory") + UiDisplayProfile.supported.flatMap { percent -> listOf(320, 600).map { "sample:$percent:$it" } } +
            listOf(100, 150).flatMap { percent -> listOf(320, 600).map { "persona:$percent:$it" } }
        check(onlyCase == null || onlyCase in allowed) { "settings_case_invalid" }
        val failure = AtomicReference<Throwable>()
        val cases = JSONArray()
        var activeCase: JSONObject? = null
        instrumentation.runOnMainSync {
            try {
                val configuration = Configuration(activity.resources.configuration).apply { fontScale = 1.3f }
                val context = ContextThemeWrapper(activity.createConfigurationContext(configuration), activity.theme)
                if (onlyCase == null || onlyCase == "entry_pages") verifyEntryPages(context, cases)
                if (onlyCase == null || onlyCase == "memory") verifyMemoryPages(context, cases, evidenceDirectory)
                for (percent in UiDisplayProfile.supported) {
                    val profile = UiDisplayProfile.resolve(percent)
                    for (widthDp in listOf(320, 600)) {
                        if (onlyCase != null && onlyCase != "sample:$percent:$widthDp") continue
                        activeCase = JSONObject().put("case", "sample:$percent:$widthDp").put("passed", false)
                        cases.put(activeCase)
                        val panel = sample(context, profile)
                        measure(panel, dp(context, widthDp))
                        verifyRows(panel, profile)
                        verifyChoices(panel, profile)
                        verifyTextViewport(panel)
                        val image = File(evidenceDirectory, "settings-native-measure-${percent}-${widthDp}-font130.png")
                        render(panel, image)
                        activeCase!!.put("percent", percent).put("width_dp", widthDp)
                            .put("font_scale", context.resources.configuration.fontScale)
                            .put("measured_height_px", panel.measuredHeight).put("passed", true)
                            .put("native_view_render", image.name)
                    }
                }
                // Use a literal read-only transport matching the maintained persona fixture.
                for (percent in listOf(100, 150)) for (widthDp in listOf(320, 600)) {
                    if (onlyCase != null && onlyCase != "persona:$percent:$widthDp") continue
                    activeCase = JSONObject().put("case", "persona:$percent:$widthDp").put("passed", false)
                    cases.put(activeCase)
                    val profile = UiDisplayProfile.resolve(percent)
                    val page = persona(context, profile)
                    try {
                        measure(page, dp(context, widthDp - profile.outerInset * 2))
                        verifyRows(page, profile)
                        verifyChoices(page, profile)
                        verifyTextViewport(page)
                        verifySelectors(page, profile)
                        activeCase!!.put("page", "PersonaPage").put("percent", percent)
                            .put("width_dp", widthDp).put("font_scale", 1.3).put("passed", true)
                            .put("transport", "literal_read_only_fixture")
                    } catch (error: Throwable) {
                        val image = File(evidenceDirectory, "settings-persona-$percent-$widthDp-failure.png")
                        if (runCatching { render(page, image) }.isSuccess) activeCase!!.put("failure_native_view_render", image.name)
                        throw error
                    } finally { page.release() }
                }
            } catch (error: Throwable) { failure.set(error) }
        }
        report.put("settings_adaptation", JSONObject().put("passed", failure.get() == null)
            .put("coverage", "actual_android_measure_layout_and_native_view_bitmap_not_window_screenshot")
            .put("cases", cases).put("requested_case", onlyCase ?: "all")
            .put("full_matrix_passed", onlyCase == null && failure.get() == null)
            .put("failure_view", failure.get()?.let(::failureDetails) ?: JSONObject.NULL)
            .put("registered_identity", false).put("paid_calls", 0))
        failure.get()?.let { throw it }
    }

    private fun verifyMemoryPages(context: Context, cases: JSONArray, evidenceDirectory: File) {
        val scope = "TEST_ONLY_MEMORY_BROWSER_LAYOUT"
        val today = java.time.LocalDate.now(java.time.ZoneId.of("UTC")).toString()
        val stamp = java.time.Instant.now().toString()
        for (percent in UiDisplayProfile.supported) for (widthDp in listOf(320, 600)) {
            for (mode in listOf("today", "custom")) {
                val profile = UiDisplayProfile.resolve(percent)
                val result = JSONObject().put("case", "memory:$mode:$percent:$widthDp").put("passed", false)
                cases.put(result)
                var lastRequest = JSONObject()
                val page = MemoryBrowserPage(context, profile, { operation, payload, reply ->
                    check(operation == "business_query" && payload.getString("dataset") == "formal_memory")
                    check(payload.getInt("limit") == 10 && payload.getInt("offset") == 0)
                    lastRequest = JSONObject(payload.toString())
                    val range = payload.getJSONObject("date_range")
                    val runtime = payload.getString("content_view") == "runtime"
                    val row = JSONObject().put("record_id", "fixture-memory").put("read_dataset", "formal_memory")
                        .put("content_preview", if (runtime) "" else "这是一段保留完整详情的记忆正文。".repeat(24))
                        .put("preview_kind", if (runtime) "response_error" else "body")
                        .put("sender_kind", "beichen").put("sender_label", "我")
                        .put("experienced_at", stamp).put("modified_at", stamp)
                        .put("source_channel", "DO_NOT_RENDER_SOURCE_CHANNEL")
                    reply(JSONObject().put("records", JSONArray().put(row)).put("total", 1).put("next_offset", JSONObject.NULL)
                        .put("date_range", JSONObject().put("mode", range.getString("mode"))
                            .put("start_date", if (range.getString("mode") == "today") today else range.getString("start_date"))
                            .put("end_date", if (range.getString("mode") == "today") today else range.getString("end_date"))
                            .put("today_date", today).put("timezone_name", "UTC")), null)
                }, { scope })
                try {
                    page.project(scope)
                    if (mode == "custom") page.restoreDraft(JSONObject().put("mode", "custom")
                        .put("start_date", "2025-01-01").put("end_date", "2026-12-31").put("content_view", "body"))
                    page.setForeground(true)
                    check(lastRequest.getJSONObject("date_range").getString("mode") == mode)
                    check(page.findViewWithTag<View>("memory-browser:dataset") == null)
                    measure(page, dp(context, widthDp - profile.outerInset * 2))
                    verifyRows(page, profile); verifyChoices(page, profile)
                    verifyTextViewport(page, allowBoundedPreviews = true)
                    check(descendants(page).filterIsInstance<TextView>().none { it.text.contains("DO_NOT_RENDER_SOURCE_CHANNEL") })
                    check(page.findViewWithTag<View>("memory-browser:dates").isEnabled)
                    val image = File(evidenceDirectory, "settings-memory-$mode-$percent-$widthDp.png")
                    render(page, image)
                    val group = page.findViewWithTag<SettingsChoiceGroup>("memory-browser:content-view")
                    check((0 until group.childCount).all { group.getChildAt(it).layoutParams is android.widget.RadioGroup.LayoutParams })
                    group.check(group.getChildAt(1).id)
                    check(lastRequest.getString("content_view") == "runtime")
                    measure(page, dp(context, widthDp - profile.outerInset * 2))
                    verifyRows(page, profile); verifyChoices(page, profile)
                    verifyTextViewport(page, allowBoundedPreviews = true)
                    check(descendants(page).filterIsInstance<TextView>().any { it.text == context.getString(R.string.ui_memory_response_error) })
                    page.setReadBlocked(true)
                    check(!page.findViewWithTag<View>("memory-browser:dates").isEnabled)
                    check((0 until group.childCount).all { !group.getChildAt(it).isEnabled })
                    result.put("passed", true).put("percent", percent).put("width_dp", widthDp)
                        .put("font_scale", context.resources.configuration.fontScale).put("native_view_render", image.name)
                        .put("transport", "literal_read_only_fixture").put("production_query_verified", false)
                } finally { page.release() }
            }
        }
    }

    private fun verifyEntryPages(context: Context, cases: JSONArray) {
        // Reproduce the old caller contract against the real platform, not SDK compile stubs.
        val legacy = SettingsChoiceGroup(context, UiDisplayProfile.resolve(100)).apply {
            addView(RadioButton(context).apply { text = "Legacy layout fixture"; isChecked = true },
                LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }
        val legacyFailure = runCatching { measure(legacy, dp(context, 320)) }.exceptionOrNull()
        check(legacyFailure is ClassCastException && legacyFailure.stackTrace.any {
            it.className == SettingsChoiceGroup::class.java.name && it.methodName == "onMeasure"
        }) { "entry_pages_legacy_failure_not_reproduced" }
        cases.put(JSONObject().put("case", "entry_pages:legacy_layout_params")
            .put("expected_failure", legacyFailure.javaClass.simpleName)
            .put("location", "SettingsChoiceGroup.onMeasure").put("passed", true))

        for (percent in UiDisplayProfile.supported) for (widthDp in listOf(320, 600)) {
            val profile = UiDisplayProfile.resolve(percent)
            for (name in listOf("automation", "workbench")) {
                val result = JSONObject().put("case", "entry_pages:$name:$percent:$widthDp").put("passed", false)
                cases.put(result)
                val forbidden: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit = { _, _, _ ->
                    error("entry_pages_transport_forbidden")
                }
                val page = if (name == "automation") AutomaticTasksPage(context, profile, forbidden, { null })
                    else WorkbenchPage(context, profile, forbidden, { null }, { false },
                        { error("entry_pages_host_refresh_forbidden") }, { error("entry_pages_feedback_forbidden") },
                        WorkbenchMutationHold())
                try {
                    val groups = descendants(page).filterIsInstance<SettingsChoiceGroup>()
                    check(groups.size == 1 && groups.single().childCount == if (name == "automation") 2 else 4)
                    for (group in groups) for (index in 0 until group.childCount) {
                        check(group.getChildAt(index).layoutParams is android.widget.RadioGroup.LayoutParams)
                    }
                    measure(page, dp(context, widthDp))
                    verifyRows(page, profile)
                    verifyChoices(page, profile)
                    val group = groups.single()
                    group.check(group.getChildAt(group.childCount - 1).id)
                    check((0 until group.childCount).count { (group.getChildAt(it) as RadioButton).isChecked } == 1)
                    measure(page, dp(context, widthDp))
                    verifyChoices(page, profile)
                    result.put("passed", true).put("measured_height_px", page.measuredHeight)
                        .put("percent", percent).put("width_dp", widthDp).put("font_scale", 1.3)
                        .put("transport_calls", 0).put("business_writes", 0)
                } finally {
                    when (page) {
                        is AutomaticTasksPage -> page.release()
                        is WorkbenchPage -> page.release()
                    }
                }
            }
        }
    }

    private fun sample(context: Context, profile: UiDisplayProfile): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        setBackgroundColor(Palette.background)
        val gap = dp(context, profile.spacing(12))
        setPadding(gap, gap, gap, gap)
        addView(SettingsLayout.text(TextView(context).apply { text = "设置适配：只读界面样本" }, profile, 20))
        addView(SettingsActionRow(context, profile).apply {
            addView(SettingsLayout.text(TextView(context).apply {
                text = "较长的原始设置标题及当前状态，不缩小字号隐藏内容"
            }, profile), LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            repeat(4) { index ->
                addView(SettingsLayout.icon(ImageButton(context).apply {
                    setImageResource(R.drawable.ic_ui_settings)
                    contentDescription = "样本操作 ${index + 1}"; tooltipText = contentDescription
                    tag = "settings-probe:touch"
                }, profile), LinearLayout.LayoutParams(dp(context, profile.touchTarget), dp(context, profile.touchTarget)))
            }
        })
        addView(SettingsChoiceGroup(context, profile).apply {
            tag = "settings-probe:choice"
            listOf("任务记录", "执行详情", "诊断查询", "保留策略").forEachIndexed { index, title ->
                addView(RadioButton(context).apply {
                    id = View.generateViewId(); text = title; isChecked = index == 0
                    SettingsLayout.text(this, profile, 14)
                    minimumHeight = dp(context, profile.touchTarget)
                    setPadding(gap, dp(context, profile.spacing(6)), gap, dp(context, profile.spacing(6)))
                }, android.widget.RadioGroup.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            }
        })
        addView(SettingsActionRow(context, profile).apply {
            listOf("同意本次修改提案", "否决本次修改提案并保留历史").forEach { title ->
                addView(SettingsLayout.command(Button(context).apply {
                    text = title; tag = "settings-probe:touch"
                }, profile), LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            }
        })
        addView(SettingsLayout.text(TextView(context).apply { text = "字段名称" }, profile, 13))
        addView(SettingsLayout.input(EditText(context).apply {
            setText("表单输入与正常对话正文使用同一个预设字号，不改变原设置的权限和保存逻辑。")
            minLines = 2; inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE
        }, profile), LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
    }

    private fun persona(context: Context, profile: UiDisplayProfile): PersonaPage {
        val scope = "TEST_ONLY_SETTINGS_PERSONA"
        val value = JSONObject().put("appearance", JSONObject().put("ai_name", "北辰（只读样本）"))
            .put("personality", "认真理解用户意图，未知结果不重复执行。")
            .put("work_modes", JSONArray().put(JSONObject().put("mode_id", 1)
                .put("title", "较长的日常工作状态名称").put("prompt", "先核实事实，再完成当前任务。")))
            .put("work_mode_selection", JSONObject().put("mode_id", 1)).put("expected_base_revision", 1)
        return PersonaPage(context, profile, { operation, _, reply ->
            check(operation == "snapshot") { "settings_fixture_must_not_write:$operation" }
            reply(JSONObject(value.toString()), null)
        }, { scope }).apply { project(scope) }
    }

    private fun measure(view: View, width: Int) {
        view.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
        view.layout(0, 0, view.measuredWidth, view.measuredHeight)
        check(view.measuredWidth == width && view.measuredHeight > 0)
    }

    private fun verifyRows(root: View, profile: UiDisplayProfile) {
        for (row in descendants(root).filterIsInstance<SettingsActionRow>().filter { visibleWithin(it, root) }) {
            val children = (0 until row.childCount).map(row::getChildAt).filter { it.visibility != View.GONE }
            children.forEach { child ->
                check(child.left >= row.paddingLeft && child.right <= row.width - row.paddingRight) { "settings_action_horizontal_bounds:${child.tag}" }
                check(child.top >= row.paddingTop && child.bottom <= row.height - row.paddingBottom) { "settings_action_vertical_bounds:${child.tag}" }
                if (child is ImageButton || child is Button) {
                    check(child.width >= dp(root.context, profile.touchTarget) && child.height >= dp(root.context, profile.touchTarget)) {
                        "settings_action_touch_target:${child.tag}"
                    }
                }
            }
            children.forEachIndexed { index, child ->
                val bounds = Rect(child.left, child.top, child.right, child.bottom)
                children.drop(index + 1).forEach { other ->
                    check(!Rect.intersects(bounds, Rect(other.left, other.top, other.right, other.bottom))) { "settings_actions_overlap" }
                }
            }
        }
    }

    private fun verifyChoices(root: View, profile: UiDisplayProfile) {
        for (group in descendants(root).filterIsInstance<SettingsChoiceGroup>().filter { visibleWithin(it, root) }) {
            val choices = (0 until group.childCount).map(group::getChildAt).filterIsInstance<RadioButton>()
            check(choices.isNotEmpty() && choices.count { it.isChecked } == 1)
            choices.forEach { choice ->
                val node = describeText(choice, root).put("left", choice.left).put("top", choice.top)
                    .put("right", choice.right).put("bottom", choice.bottom)
                    .put("group_width", group.width).put("group_height", group.height)
                if (choice.width < dp(root.context, profile.touchTarget) || choice.height < dp(root.context, profile.touchTarget))
                    throw LayoutFailure("settings_choice_touch_target", node)
                if (choice.left < 0 || choice.right > group.width || choice.top < 0 || choice.bottom > group.height)
                    throw LayoutFailure("settings_choice_bounds", node)
            }
            if (group.tag == "settings-probe:choice") {
                group.check(choices.last().id)
                check(choices.count { it.isChecked } == 1 && choices.last().isChecked)
            }
        }
    }

    fun verifyTextViewport(root: View, allowBoundedPreviews: Boolean = false): JSONArray {
        val nodes = JSONArray()
        for (view in descendants(root).filterIsInstance<TextView>().filter { visibleWithin(it, root) }) {
            val contentWidth = (view.width - view.compoundPaddingLeft - view.compoundPaddingRight).coerceAtLeast(0)
            val contentHeight = view.height - view.compoundPaddingTop - view.compoundPaddingBottom
            val layout = view.layout
            val node = describeText(view, root).put("content_width_px", contentWidth).put("content_height_px", contentHeight)
            nodes.put(node)
            fun requireView(value: Boolean, code: String) { if (!value) throw LayoutFailure(code, node) }
            if (view is android.widget.Switch && view.text.isEmpty()) {
                requireView(view.minimumWidth >= dp(root.context, 48) &&
                    view.minimumHeight >= dp(root.context, 48) &&
                    view.width >= view.minimumWidth && view.height >= view.minimumHeight &&
                    !view.contentDescription.isNullOrBlank(), "settings_graphic_switch_target_or_label")
                node.put("graphic_switch_without_text", true)
                continue
            }
            requireView(view.width > 0 && view.height > 0 && contentWidth > 0 && contentHeight > 0, "settings_text_viewport_empty")
            requireView(layout != null, "settings_text_layout_missing")
            val measured = checkNotNull(layout)
            if (!view.isHorizontallyScrollable) requireView(measured.width <= contentWidth, "settings_text_width")
            val parent = view.parent as? View
            if (view !== root && parent != null)
                requireView(view.left >= parent.paddingLeft && view.right <= parent.width - parent.paddingRight, "settings_text_parent_width")
            if (view is EditText) {
                // Native single-line editors use a deliberately very wide logical canvas for scrolling.
                requireView(!view.isHorizontallyScrollable || measured.lineCount == 1, "settings_editor_horizontal_lines")
                requireView(contentHeight >= view.lineHeight && view.height >= view.minimumHeight, "settings_editor_viewport_height")
                val bounds = Rect()
                val visible = view.isAttachedToWindow && view.getGlobalVisibleRect(bounds)
                node.put("window_visible", visible).put("visible_width_px", if (visible) bounds.width() else 0)
                if (visible) requireView(bounds.width() >= view.width, "settings_editor_window_width")
            } else {
                val preview = allowBoundedPreviews && view !is Button && view.ellipsize != null && view.maxLines < Int.MAX_VALUE
                node.put("bounded_preview", preview)
                if (!preview) {
                    requireView(measured.height <= contentHeight, "settings_text_height")
                    for (line in 0 until measured.lineCount) {
                        requireView(measured.getEllipsisCount(line) == 0, "settings_text_ellipsis")
                        requireView(measured.getLineMax(line) <= contentWidth + 1f, "settings_text_glyph_width")
                    }
                }
            }
        }
        return nodes
    }

    private fun verifySelectors(root: View, profile: UiDisplayProfile) {
        for (spinner in descendants(root).filterIsInstance<Spinner>().filter { visibleWithin(it, root) }) {
            check(spinner.height >= dp(root.context, profile.touchTarget)) { "settings_spinner_touch_target" }
            val adapter = checkNotNull(spinner.adapter)
            for (position in listOf(0, adapter.count - 1).distinct().filter { it >= 0 }) {
                val item = adapter.getDropDownView(position, null, android.widget.FrameLayout(root.context))
                check(item.layoutParams?.height?.let { it == ViewGroup.LayoutParams.WRAP_CONTENT } != false) {
                    "settings_spinner_dropdown_fixed_height"
                }
                measure(item, spinner.width)
                check(item.height >= dp(root.context, profile.touchTarget)) { "settings_spinner_dropdown_touch_target" }
                verifyTextViewport(item)
            }
        }
    }

    private fun describeText(view: TextView, root: View): JSONObject {
        val path = mutableListOf<String>()
        var current: View? = view
        while (current != null) {
            val parent = current.parent as? ViewGroup
            path.add("${current.javaClass.simpleName}[${parent?.indexOfChild(current) ?: 0}]")
            if (current === root) break
            current = parent
        }
        val layout = view.layout
        return JSONObject().put("class", view.javaClass.simpleName)
            .put("tag", (view.tag as? String)?.takeIf { Regex("[A-Za-z0-9_:.=-]{1,160}").matches(it) } ?: "untagged")
            .put("path", path.reversed().joinToString("/"))
            .put("width_px", view.width).put("height_px", view.height)
            .put("layout_width_px", layout?.width ?: -1).put("layout_height_px", layout?.height ?: -1)
            .put("layout_params_height", view.layoutParams?.height ?: -3)
            .put("line_count", layout?.lineCount ?: -1).put("max_lines", view.maxLines)
            .put("horizontal_scroll", view.isHorizontallyScrollable).put("line_height_px", view.lineHeight)
            .put("text_size_px", view.textSize).put("text_length", view.length())
            .put("compound_padding_left_px", view.compoundPaddingLeft).put("compound_padding_right_px", view.compoundPaddingRight)
            .put("compound_padding_top_px", view.compoundPaddingTop).put("compound_padding_bottom_px", view.compoundPaddingBottom)
    }

    private fun visibleWithin(view: View, root: View): Boolean {
        var current: View? = view
        while (current != null) {
            if (current.visibility != View.VISIBLE) return false
            if (current === root) return true
            current = current.parent as? View
        }
        return false
    }

    private fun render(view: View, file: File) {
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        try {
            val canvas = Canvas(bitmap); canvas.drawColor(Palette.background); view.draw(canvas)
            val colors = HashSet<Int>()
            for (y in 0 until bitmap.height step 8) for (x in 0 until bitmap.width step 8) colors.add(bitmap.getPixel(x, y))
            check(colors.size > 6) { "settings_native_render_blank" }
            file.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
        } finally { bitmap.recycle() }
    }

    private fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
        (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
    private fun dp(context: Context, value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
}
