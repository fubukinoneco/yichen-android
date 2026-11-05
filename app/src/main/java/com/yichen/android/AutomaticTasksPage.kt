package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.text.TextWatcher
import android.text.Editable
import android.view.View
import android.view.ViewGroup
import android.view.Gravity
import android.widget.Button
import android.widget.EditText
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.Switch
import android.widget.TextView
import org.json.JSONObject

internal object AutomaticTasksUiContract {
    val boards = setOf("system", "free")
    val writes = setOf("system_update", "policy_update", "free_disable", "free_delete")

    fun snapshot(value: JSONObject, board: String): JSONObject {
        require(board in boards && value.getString("board") == board)
        val total = value.get("total"); val page = value.get("page"); val size = value.get("page_size")
        require((total is Int || total is Long) && (total as Number).toLong() >= 0 &&
            (page is Int || page is Long) && (page as Number).toLong() in 1L..Int.MAX_VALUE.toLong() &&
            (size is Int || size is Long) && (size as Number).toLong() in 1L..100L)
        val items = value.getJSONArray("items")
        require(items.length() <= (size as Number).toInt())
        val ids = HashSet<String>()
        for (index in 0 until items.length()) {
            val item = items.getJSONObject(index)
            require(ids.add(item.getString(if (board == "system") "task_id" else "schedule_id")))
        }
        value.getJSONObject("free_plan_request_policy").getBoolean("allow_non_core_admin_requests")
        return value
    }

    fun detail(value: JSONObject, board: String, id: String): JSONObject {
        require(value.getString("board") == board)
        require(value.getJSONObject("item").getString(if (board == "system") "task_id" else "schedule_id") == id)
        if (board == "free") value.getJSONObject("definition")
        return value
    }

    fun settings(base: JSONObject, values: Map<String, Any>): JSONObject {
        require(base.keys().asSequence().toSet() == values.keys)
        return JSONObject().apply {
            values.forEach { (key, value) ->
                val original = base.get(key)
                require(when (original) {
                    is Boolean -> value is Boolean
                    is Int, is Long -> value is Long || value is Int
                    is Number -> value is Number && value.toDouble().isFinite()
                    is String -> value is String
                    else -> false
                })
                put(key, value)
            }
        }
    }
}

internal class AutomaticTasksPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
) : LinearLayout(context), SettingsPageHeaderProvider {
    private val handler = Handler(Looper.getMainLooper())
    private var scope: String? = null
    private var foreground = false
    private var released = false
    private var hostBusy = false
    private var pending = false
    private var pendingWrite = false
    private var generation = 0L
    private var loaded = false
    private var board = "system"
    private var page = 1
    private var list: JSONObject? = null
    private var selected: String? = null
    private var detail: JSONObject? = null
    private var base: JSONObject? = null
    private val draft = LinkedHashMap<String, Any>()
    private var dirty = false
    private var review = false
    private var reviewedRead = false
    private var notice = R.string.ui_auto_idle
    private var dialog: AlertDialog? = null
    private val controls = ArrayList<Pair<View, () -> Boolean>>()
    private var navigationLifted = false
    private var refreshLifted = false
    private val refresh = Button(context).apply {
        tag = "automatic_tasks:refresh"; setText(R.string.ui_auto_refresh)
        contentDescription = context.getString(R.string.ui_auto_refresh); tooltipText = contentDescription
        setTextColor(Palette.accent); setBackgroundColor(Palette.background)
        SettingsLayout.command(this, profile)
        val enabled = { current() && !pending }
        setOnClickListener { if (enabled()) withDraft { read() } }
        controls.add(this to enabled)
        layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
    }
    private val pageHeading = SettingsActionRow(context, profile).apply {
        addView(text(R.string.ui_automation).apply { setTypeface(typeface, Typeface.BOLD) },
            LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        addView(refresh)
    }
    private val modes = SettingsChoiceGroup(context, profile).apply {
        tag = "automatic_tasks:header-navigation"
        listOf("system" to R.string.ui_auto_system, "free" to R.string.ui_auto_free).forEach { (key, label) ->
            addView(RadioButton(context).apply {
                id = View.generateViewId(); tag = "automatic_tasks:tab:$key"; setText(label)
                SettingsLayout.text(this, profile, 14); minimumHeight = dp(profile.touchTarget)
                isChecked = key == board
                setOnClickListener { if (current() && !pending && selected == null && key != board) {
                    board = key; page = 1; list = null; loaded = false; read()
                } }
            }, RadioGroup.LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        }
    }

    init {
        orientation = VERTICAL
        setPadding(dp(profile.spacing(16)), dp(profile.spacing(8)), dp(profile.spacing(16)), dp(profile.spacing(16)))
        render()
    }

    override fun takeHeaderNavigation(): View = modes.also {
        navigationLifted = true
        (it.parent as? ViewGroup)?.removeView(it)
    }

    override fun takeHeaderRefresh(): View = refresh.also {
        refreshLifted = true
        (it.parent as? ViewGroup)?.removeView(it)
        pageHeading.visibility = GONE
    }

    fun project(value: String?, busy: Boolean, restored: JSONObject? = null) {
        if (scope != value) {
            generation++; pending = false; pendingWrite = false; scope = value
            list = null; detail = null; base = null; selected = null; draft.clear(); dirty = false
            review = false; reviewedRead = false; loaded = false
            if (restored != null) restore(restored)
        }
        hostBusy = busy
        if (!loaded && current() && !pending) read()
        updateControls()
    }

    fun setForeground(visible: Boolean) {
        if (foreground == visible) return
        foreground = visible
        if (!visible) {
            if (pendingWrite) { review = true; reviewedRead = false }
            generation++; pending = false; pendingWrite = false; loaded = false
            dialog?.dismiss(); dialog = null
        } else if (!loaded && current()) read()
        render()
    }

    private fun current() = !released && foreground && isAttachedToWindow && scope != null && scope == currentScope()
    private fun canWrite() = current() && !pending && !hostBusy && !review
    private fun updateControls() = controls.forEach { (view, enabled) ->
        view.isEnabled = enabled()
    }

    private fun read() {
        if (!current() || pending) return
        if (selected == null) call("snapshot", JSONObject().put("board", board).put("page", page).put("page_size", 20))
        else call("detail", JSONObject().put("board", board).put("id", selected))
    }

    private fun call(operation: String, payload: JSONObject) {
        if (!current() || pending || operation in AutomaticTasksUiContract.writes && !canWrite()) return
        val bound = scope; val targetBoard = board; val targetId = selected
        val token = ++generation
        pending = true; pendingWrite = operation in AutomaticTasksUiContract.writes
        notice = R.string.ui_auto_pending; render()
        invoke(operation, payload) { result, error -> handler.post {
            if (released || generation != token || scope != bound || currentScope() != bound || !foreground) return@post
            val writing = pendingWrite
            pending = false; pendingWrite = false
            try {
                val failure = result?.optJSONObject("_host_error")
                if (error != null || failure != null || result == null) {
                    if (writing && (error != null || failure?.optBoolean("outcome_unknown") == true)) {
                        review = true; reviewedRead = false; notice = R.string.ui_auto_unknown
                    } else notice = when (failure?.optString("code")) {
                        "mobile.automation.snapshot_conflict" -> R.string.ui_auto_conflict
                        "mobile.automation.execution_busy" -> R.string.ui_auto_busy
                        "mobile.automation.authorization_failed" -> R.string.ui_auto_denied
                        else -> R.string.ui_auto_failed
                    }
                } else if (writing) {
                    require(result.getBoolean("applied") && result.getString("operation") == operation)
                    if (result.has("detail")) acceptDetail(AutomaticTasksUiContract.detail(
                        result.getJSONObject("detail"), targetBoard, checkNotNull(targetId)))
                    if (operation == "policy_update") list?.put("free_plan_request_policy", result.getJSONObject("policy"))
                    notice = if (!result.isNull("alarm_error")) R.string.ui_auto_alarm_pending else R.string.ui_auto_saved
                    dirty = false
                    if (operation == "free_delete") { selected = null; detail = null; list = null; loaded = false }
                } else if (operation == "snapshot") {
                    list = AutomaticTasksUiContract.snapshot(result, targetBoard)
                    page = result.getInt("page"); loaded = true; notice = R.string.ui_auto_idle
                    if (review) reviewedRead = true
                } else {
                    val fresh = AutomaticTasksUiContract.detail(result, targetBoard, checkNotNull(targetId))
                    if (dirty) detail = fresh else acceptDetail(fresh)
                    loaded = true; notice = R.string.ui_auto_idle
                    if (review) reviewedRead = true
                }
            } catch (_: Exception) {
                if (writing) { review = true; reviewedRead = false; notice = R.string.ui_auto_unknown }
                else notice = R.string.ui_auto_invalid
            }
            render()
            if (!loaded && operation == "free_delete" && !review) read()
        } }
        handler.postDelayed({
            if (!released && generation == token && pending) {
                if (pendingWrite) { review = true; reviewedRead = false }
                pending = false; pendingWrite = false; generation++
                notice = if (review) R.string.ui_auto_unknown else R.string.ui_auto_failed
                render()
            }
        }, 30000L)
    }

    private fun acceptDetail(value: JSONObject) {
        detail = value
        base = value.getJSONObject("item").optJSONObject("editable_settings")?.let { JSONObject(it.toString()) }
        draft.clear(); base?.keys()?.forEach { key -> draft[key] = base!!.get(key) }
        dirty = false
    }

    private fun render() {
        removeAllViews(); controls.clear()
        controls.add(refresh to { current() && !pending })
        modes.visibility = if (selected == null) VISIBLE else GONE
        for (index in 0 until modes.childCount) {
            val button = modes.getChildAt(index) as RadioButton
            button.isChecked = button.tag == "automatic_tasks:tab:$board"
            controls.add(button to { current() && !pending && selected == null })
        }
        if (!refreshLifted) addView(pageHeading)
        addView(text(when { scope == null -> R.string.ui_auto_login; review -> R.string.ui_auto_unknown
            hostBusy && notice == R.string.ui_auto_idle -> R.string.ui_auto_busy; else -> notice }).apply {
            visibility = if (scope != null && loaded && !review && !hostBusy && notice == R.string.ui_auto_idle) GONE else VISIBLE
        })
        if (review && reviewedRead) command(R.string.ui_auto_accept_current, R.drawable.ic_ui_check, false) {
            review = false; reviewedRead = false; dirty = false
            detail?.let { acceptDetail(it) }; notice = R.string.ui_auto_idle; render()
        }
        if (selected != null) renderDetail() else renderList()
        updateControls()
    }

    private fun renderList() {
        if (!navigationLifted) addView(modes)
        val value = list ?: return
        if (board == "free") {
            val policy = value.getJSONObject("free_plan_request_policy")
            val toggle = Switch(context).apply {
                setText(R.string.ui_auto_request_policy); SettingsLayout.text(this, profile, 14); setTextColor(Palette.ink)
                minimumHeight = dp(profile.touchTarget); isChecked = policy.getBoolean("allow_non_core_admin_requests")
                setOnCheckedChangeListener { _, enabled ->
                    render()
                    if (canWrite()) confirm(R.string.ui_auto_request_policy, policy.optString("prompt")) {
                        call("policy_update", JSONObject().put("expected_policy", JSONObject(policy.toString()))
                            .put("allow_non_core_admin_requests", enabled))
                    }
                }
            }
            addView(toggle); controls.add(toggle to { canWrite() })
        }
        val items = value.getJSONArray("items")
        if (items.length() == 0) addView(text(R.string.ui_auto_empty))
        for (index in 0 until items.length()) {
            val item = items.getJSONObject(index)
            val id = item.getString(if (board == "system") "task_id" else "schedule_id")
            taskItem(item, id)
        }
        val pager = SettingsActionRow(context, profile)
        pager.addView(icon(R.string.ui_auto_previous, R.drawable.ic_ui_arrow_left, { current() && !pending && page > 1 }) {
            if (page > 1) { page--; loaded = false; read() }
        })
        pager.addView(text(context.getString(R.string.ui_auto_page, page, value.getInt("total"))),
            LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        pager.addView(icon(R.string.ui_auto_next_page, R.drawable.ic_ui_arrow_left,
            { current() && !pending && page.toLong() * value.getInt("page_size") < value.getLong("total") }) {
            if (page.toLong() * value.getInt("page_size") < value.getLong("total")) { page++; loaded = false; read() }
        }.apply { rotation = 180f })
        addView(pager)
    }

    private fun taskItem(item: JSONObject, id: String) {
        val key = "automatic_tasks:item:$board:$id"
        val name = title(item)
        val enabled = { current() && !pending }
        val open = { selected = id; detail = null; loaded = false; read() }
        val entry = LinearLayout(context).apply {
            tag = key; orientation = VERTICAL
            setPadding(0, dp(profile.spacing(4)), 0, dp(profile.spacing(4)))
        }
        val summary = LinearLayout(context).apply {
            tag = "$key:summary"; orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            isBaselineAligned = false
        }
        summary.addView(text(name).apply {
            tag = "$key:title"; setTypeface(typeface, Typeface.BOLD)
            minimumHeight = dp(profile.touchTarget); gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(profile.spacing(6)), 0, dp(profile.spacing(6)))
            isClickable = true; isFocusable = true
            setOnClickListener { if (enabled()) open() }; controls.add(this to enabled)
        }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        summary.addView(icon(if (board == "system") R.string.ui_settings else R.string.ui_auto_definition,
            R.drawable.ic_ui_settings, enabled, open).apply {
            tag = "$key:parameters"
            contentDescription = "$name / $contentDescription"; tooltipText = contentDescription
            setBackgroundColor(android.graphics.Color.TRANSPARENT)
            val target = dp(profile.touchTarget)
            val glyph = dp(profile.settingsGlyph)
            val inset = (target - glyph) / 2
            val remaining = target - glyph - inset
            setPadding(inset, inset, remaining, remaining)
        })
        val status = taskStatus(key, name, item.opt("status") ?: item.opt("health"))
        summary.addView(status.first, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply {
            marginStart = dp(profile.spacing(4))
        })
        entry.addView(summary, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        if (board == "free") fact(entry, R.string.ui_auto_next, item.opt("next_fire_at"))
        entry.addView(status.second, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        addView(entry, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        addView(View(context).apply {
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            setBackgroundColor(Palette.divider)
        }, LayoutParams(LayoutParams.MATCH_PARENT, dp(1)))
    }

    private fun taskStatus(key: String, name: String, value: Any?): Pair<View, LinearLayout> {
        val label = context.getString(R.string.ui_auto_status)
        val projection = LinearLayout(context).apply {
            tag = "$key:status-details"; orientation = VERTICAL
        }
        fact(projection, R.string.ui_auto_status, value)
        val count = when (value) { is JSONObject -> value.length(); is org.json.JSONArray -> value.length(); else -> null }
        val header = if (count != null && count > 0) {
            // Keep the original lossless, lazy renderer; move only its existing disclosure into the task row.
            (projection.getChildAt(0) as LinearLayout).also { disclosure ->
                projection.removeView(disclosure)
                val field = disclosure.getChildAt(1) as TextView
                SettingsLayout.text(field, profile, 13); field.setTypeface(field.typeface, Typeface.NORMAL)
                field.layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
                disclosure.getChildAt(2).layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply {
                    marginStart = dp(profile.spacing(4))
                }
                (disclosure.getChildAt(0).layoutParams as LayoutParams).marginEnd = dp(profile.spacing(4))
            }
        } else {
            // Scalar and empty values get the same inline disclosure without repeating its label in the body.
            (projection.getChildAt(0) as LinearLayout).removeViewAt(0)
            projection.visibility = GONE
            val marker = ImageView(context).apply {
                setImageResource(R.drawable.ic_ui_chevron_right)
                imageTintList = ColorStateList.valueOf(UiSemantics.Tone.NEUTRAL.ink)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }
            LinearLayout(context).apply {
                orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                addView(marker, LayoutParams(dp(16), dp(16)).apply { marginEnd = dp(profile.spacing(4)) })
                addView(text(label).apply { SettingsLayout.text(this, profile, 13) },
                    LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
                stateDescription = context.getString(R.string.ui_detail_collapsed)
                setOnClickListener {
                    val expanded = projection.visibility != VISIBLE
                    projection.visibility = if (expanded) VISIBLE else GONE
                    marker.setImageResource(if (expanded) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right)
                    stateDescription = context.getString(if (expanded) R.string.ui_detail_expanded else R.string.ui_detail_collapsed)
                }
            }
        }
        header.apply {
            tag = "$key:status"; minimumWidth = dp(profile.touchTarget); minimumHeight = dp(profile.touchTarget)
            isClickable = true; isFocusable = true
            contentDescription = "$name / $label" + if (count == null) "" else " / ${context.getString(R.string.ui_detail_item_count, count)}"
            tooltipText = contentDescription
        }
        return header to projection
    }

    private fun renderDetail() {
        command(R.string.ui_auto_back_list, R.drawable.ic_ui_arrow_left, false, { current() }) { handleBack() }
        val value = detail ?: return
        val item = value.getJSONObject("item")
        addView(text(title(item)).apply { setTypeface(typeface, Typeface.BOLD) })
        fact(R.string.ui_auto_id, selected)
        addView(text(R.string.ui_auto_definition).apply { setTypeface(typeface, Typeface.BOLD) })
        fact(R.string.ui_auto_time, item.opt("execution_time") ?: item.opt("trigger"))
        fact(R.string.ui_auto_status, item.opt("status"))
        if (board == "system") {
            val original = base
            if (original == null || original.length() == 0) addView(text(R.string.ui_auto_no_settings))
            else {
                original.keys().forEach { key -> setting(key, original.get(key), draft[key] ?: original.get(key)) }
                command(R.string.ui_auto_save, R.drawable.ic_ui_check, true, role = UiSemantics.CommandRole.PRIMARY) {
                    try { call("system_update", JSONObject().put("task_id", selected)
                        .put("expected_settings", JSONObject(original.toString()))
                        .put("settings", AutomaticTasksUiContract.settings(original, draft))) }
                    catch (_: Exception) { notice = R.string.ui_auto_invalid; render() }
                }
            }
            fact(R.string.ui_auto_execution, item.opt("health"))
        } else {
            fact(R.string.ui_auto_goal, item.opt("goal")); fact(R.string.ui_auto_content, item.opt("content"))
            fact(R.string.ui_auto_planner, item.opt("planner_display")); fact(R.string.ui_auto_makeup, item.opt("make_up"))
            fact(R.string.ui_auto_makeup_content, item.opt("make_up_instructions"))
            fact(R.string.ui_auto_notify, item.opt("notify_beichen")); fact(R.string.ui_auto_notify_content, item.opt("notification_prompt"))
            divider(); addView(text(R.string.ui_auto_execution).apply { setTypeface(typeface, Typeface.BOLD) })
            fact(R.string.ui_auto_execution, item.opt("last_result"))
            command(R.string.ui_auto_disable, R.drawable.ic_ui_clock, true, { canWrite() && item.optString("status") == "active" }) {
                confirm(R.string.ui_auto_disable, context.getString(R.string.ui_auto_disable_confirm)) { mutateFree("free_disable") }
            }
            command(R.string.ui_auto_delete, R.drawable.ic_ui_trash, true, role = UiSemantics.CommandRole.DANGER) {
                confirm(R.string.ui_auto_delete, context.getString(R.string.ui_auto_delete_confirm)) { mutateFree("free_delete") }
            }
        }
    }

    private fun mutateFree(operation: String) {
        val snapshot = detail ?: return
        call(operation, JSONObject().put("schedule_id", selected)
            .put("expected_definition", JSONObject(snapshot.getJSONObject("definition").toString())))
    }

    private fun setting(key: String, original: Any, value: Any) {
        val label = context.getString(fieldLabels[key] ?: R.string.ui_auto_setting, key)
        if (original is Boolean) {
            addView(Switch(context).apply {
                text = label; SettingsLayout.text(this, profile, 14); setTextColor(Palette.ink)
                minimumHeight = dp(profile.touchTarget); isChecked = value as Boolean
                setOnCheckedChangeListener { _, checked -> draft[key] = checked; dirty = true }
                controls.add(this to { canWrite() })
            })
        } else {
            val fieldLabel = text(label).apply { textSize = profile.font(13) }
            addView(fieldLabel)
            addView(EditText(context).apply {
                id = View.generateViewId(); fieldLabel.labelFor = id
                setText(value.toString()); SettingsLayout.input(this, profile); setTextColor(Palette.ink)
                minimumHeight = dp(profile.touchTarget); setSingleLine(false)
                inputType = if (original is Number) InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
                    else InputType.TYPE_CLASS_TEXT
                addTextChangedListener(object : TextWatcher {
                    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                        val raw = s.toString()
                        draft[key] = when (original) {
                            is Int, is Long -> raw.toLongOrNull() ?: raw
                            is Number -> raw.toDoubleOrNull()?.takeIf { it.isFinite() } ?: raw
                            else -> raw
                        }
                        dirty = true
                    }
                    override fun afterTextChanged(s: Editable?) = Unit
                }); controls.add(this to { canWrite() })
            })
        }
    }

    fun handleBack(): Boolean {
        if (selected == null || released) return false
        withDraft {
            if (pendingWrite) { review = true; reviewedRead = false }
            generation++; pending = false; pendingWrite = false
            selected = null; detail = null; base = null; draft.clear(); dirty = false; loaded = list != null
            render(); if (!loaded) read()
        }
        return true
    }

    private fun withDraft(action: () -> Unit) {
        if (!dirty) { action(); return }
        confirm(R.string.ui_auto_discard, context.getString(R.string.ui_auto_discard_confirm), writing = false) {
            dirty = false; detail?.let { acceptDetail(it) }; action()
        }
    }

    private fun confirm(title: Int, message: String, writing: Boolean = true, action: () -> Unit) {
        if (!current() || writing && !canWrite()) return
        val bound = scope
        dialog?.dismiss()
        dialog = AlertDialog.Builder(context).setTitle(title).setMessage(message)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(android.R.string.ok) { _, _ -> handler.post {
                if (current() && scope == bound && (!writing || canWrite())) action()
            } }.show()
    }

    fun checkpoint(): JSONObject = JSONObject().put("board", board).put("page", page).put("selected", selected)
        .put("draft", JSONObject(draft)).put("base", base).put("dirty", dirty)
        .put("review", review || pendingWrite)

    private fun restore(value: JSONObject) {
        runCatching {
            board = value.getString("board").takeIf { it in AutomaticTasksUiContract.boards } ?: "system"
            page = value.getInt("page").coerceAtLeast(1)
            selected = value.optString("selected").takeIf { it.isNotBlank() && it != "null" }
            base = value.optJSONObject("base"); val saved = value.optJSONObject("draft")
            saved?.keys()?.forEach { draft[it] = saved.get(it) }
            dirty = value.optBoolean("dirty"); review = value.optBoolean("review")
        }.onFailure { board = "system"; page = 1; selected = null; base = null; draft.clear(); dirty = false; review = false }
    }

    private fun title(item: JSONObject) = item.optString("display_name").ifBlank {
        item.optString("name_zh").ifBlank { item.optString("title").ifBlank { item.optString("task_id", item.optString("schedule_id")) } }
    }
    private fun text(resource: Int) = text(context.getString(resource))
    private fun text(value: String) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile); setTextColor(Palette.ink)
        setPadding(0, dp(profile.spacing(8)), 0, dp(profile.spacing(8)))
        layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
    }
    private fun fact(label: Int, value: Any?) = fact(this, label, value)
    private fun fact(parent: LinearLayout, label: Int, value: Any?) {
        if (value is JSONObject || value is org.json.JSONArray) {
            ReadableDetails.field(parent, profile, context.getString(label), value)
        } else {
            val shown = if (value == null || value == JSONObject.NULL) context.getString(R.string.ui_auto_no_value) else value.toString()
            parent.addView(UiSemantics.labelValue(context, profile, context.getString(label), shown))
        }
    }
    private fun divider() = addView(View(context).apply { setBackgroundColor(Palette.divider) },
        LayoutParams(LayoutParams.MATCH_PARENT, dp(1)))
    private fun icon(label: Int, drawable: Int, enabled: () -> Boolean = { current() && !pending }, action: () -> Unit) = ImageButton(context).apply {
        contentDescription = context.getString(label); tooltipText = contentDescription
        setImageResource(drawable); imageTintList = ColorStateList.valueOf(Palette.accent)
        setBackgroundColor(Palette.background); layoutParams = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
        SettingsLayout.icon(this, profile)
        setOnClickListener { if (enabled()) action() }; controls.add(this to enabled)
    }
    private fun command(label: Int, drawable: Int, writing: Boolean,
        enabled: () -> Boolean = { if (writing) canWrite() else current() && !pending },
        role: UiSemantics.CommandRole = UiSemantics.CommandRole.SECONDARY, action: () -> Unit) {
        val row = SettingsActionRow(context, profile).apply { minimumHeight = dp(profile.touchTarget) }
        row.addView(icon(label, drawable, enabled, action).apply { UiSemantics.icon(this, role) })
        row.addView(text(label).apply { setTextColor(if (role == UiSemantics.CommandRole.DANGER)
            UiSemantics.Tone.ERROR.ink else Palette.accent) }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        if (role == UiSemantics.CommandRole.PRIMARY) row.setBackgroundColor(Palette.accentSoft)
        row.isClickable = true; row.isFocusable = true
        row.setOnClickListener { if (enabled()) action() }
        controls.add(row to enabled); addView(row)
    }
    override fun onAttachedToWindow() { super.onAttachedToWindow(); if (!loaded && current()) read(); updateControls() }
    fun release() {
        if (pendingWrite) { review = true; reviewedRead = false }
        released = true; generation++; pending = false; pendingWrite = false
        dialog?.dismiss(); dialog = null; handler.removeCallbacksAndMessages(null)
    }
    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    companion object {
        private val fieldLabels = mapOf("poll_seconds" to R.string.ui_auto_poll_seconds,
            "due_batch_size" to R.string.ui_auto_batch_size, "enabled" to R.string.ui_auto_enabled,
            "heartbeat_interval_seconds" to R.string.ui_auto_heartbeat,
            "repair_recheck_seconds" to R.string.ui_auto_repair_interval,
            "cleanup_hour" to R.string.ui_auto_cleanup_hour, "retention_hours" to R.string.ui_auto_retention,
            "check_interval_seconds" to R.string.ui_auto_check_interval, "repair_enabled" to R.string.ui_auto_repair)
    }
}
