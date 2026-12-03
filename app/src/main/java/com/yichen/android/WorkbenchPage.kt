package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.TextUtils
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.*
import org.json.JSONArray
import org.json.JSONObject
import java.text.DateFormat
import java.util.Date
import java.util.UUID

/** Observes the issued management port. It never submits, pulls or ACKs tasks. */
internal class WorkbenchPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
    private val localAvailable: () -> Boolean,
    private val refreshHost: () -> Unit,
    private val resumeFeedback: () -> Unit,
    private val mutationHold: WorkbenchMutationHold = WorkbenchMutationHold.process,
) : LinearLayout(context), SettingsPageHeaderProvider {
    private val fence = WorkbenchReadFence()
    private val runtimeFence = WorkbenchReadFence()
    private var runtimeState: JSONObject? = null
    private var runtimePending = false
    private var runtimeUnknown = false
    private var runtimeError: String? = null
    private var initialRuntimeReadAttempted = false
    private var runtimeStatus: TextView? = null
    private var runtimeTone: UiSemantics.Tone? = null
    private var runtimeNote: TextView? = null
    private var pendingMutation: WorkbenchMutationHold.Command? = null
    private var windowActive = false
    private var foreground = true
    private var scope: String? = null
    private var localReady = false
    private var hostBusy = false
    private var released = false
    private var pending = false
    private var initialReadAttempted = false
    private var section = WorkbenchSection.TASKS
    private var modelOptions: WorkbenchModelOptions? = null
    private var filter = WorkbenchTaskFilter.ALL
    private val listCursors = mutableListOf<String?>(null)
    private var nextListCursor: String? = null
    private var tasks: List<JSONObject>? = null
    private var selectedRef: String? = null
    private var detail: JSONObject? = null
    private val transcriptCursors = mutableListOf<String?>(null)
    private var transcript: JSONObject? = null
    private var nextTranscriptCursor: String? = null
    private var settings: JSONObject? = null
    private var baseline: WorkbenchExecutionDraft? = null
    private var draft: WorkbenchExecutionDraft? = null
    private var retainedDraft: JSONObject? = null
    private var draftIdentityScope: String? = null
    private var pendingApply: JSONObject? = null
    private var pendingCancel: JSONObject? = null
    private var health: JSONObject? = null
    private var diagnosticSection = WorkbenchDiagnosticSection.HEALTH
    private var commandCatalog: JSONObject? = null
    private var errorSummary: JSONObject? = null
    private var taskDiagnostics: JSONObject? = null
    private var taskErrors: JSONObject? = null
    private var captureWindow = "30000"
    private var host: JSONObject? = null
    private var hostError: String? = null
    private var feedbackPaused = false
    private var feedbackError: String? = null
    private var noticeText: String? = null
    private var noticeError = false
    private val controls = mutableListOf<Pair<View, () -> Boolean>>()
    private var statusView: TextView? = null
    private var statusRow: View? = null
    private var noticeView: TextView? = null
    private var unknownView: TextView? = null
    private var conflictView: View? = null
    private var activeDialog: AlertDialog? = null
    private val expandedGroups = mutableSetOf<String>()
    private var navigationInHeader = false
    private var refreshInHeader = false
    private val body = LinearLayout(context).apply { orientation = VERTICAL; tag = "workbench:content" }
    private val inlineHeader = LinearLayout(context).apply { orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
    private val navigationScroll by lazy {
        HorizontalScrollView(context).apply {
            isHorizontalScrollBarEnabled = false
            addView(pageTabs, ViewGroup.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
    }
    private val pageTabs by lazy { createNavigation() }
    private val pageRefresh by lazy {
        Button(context).apply {
            tag = "workbench:refresh"; setText(R.string.ui_persona_refresh)
            contentDescription = context.getString(R.string.ui_workbench_refresh); tooltipText = contentDescription
            setTextColor(Palette.accent); background = null; SettingsLayout.command(this, profile)
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
            setOnClickListener { if (canRequest()) runAction {
                noticeText = null; noticeError = false; refreshSection()
                if (section == WorkbenchSection.SETTINGS) requestRuntime()
                refreshHost()
            } }
        }
    }

    init {
        orientation = VERTICAL; tag = "workbench:page"
        inlineHeader.addView(navigationScroll, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        inlineHeader.addView(pageRefresh, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        addView(inlineHeader)
        addView(body, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        render()
    }

    override fun takeHeaderNavigation(): View {
        navigationInHeader = true
        navigationScroll.visibility = GONE
        updateInlineHeader()
        return pageTabs.also { (it.parent as? ViewGroup)?.removeView(it) }
    }

    override fun takeHeaderRefresh(): View {
        refreshInHeader = true
        updateInlineHeader()
        return pageRefresh.also { (it.parent as? ViewGroup)?.removeView(it) }
    }

    private fun updateInlineHeader() { inlineHeader.visibility = if (navigationInHeader && refreshInHeader) GONE else VISIBLE }

    fun selectModels() { if (!released) selectSection(WorkbenchSection.MODELS) }

    fun setForeground(value: Boolean) {
        if (released) return
        val changed = foreground != value
        foreground = value
        if (!value) {
            activeDialog?.dismiss(); activeDialog = null
            if (changed) {
                fence.invalidate(); runtimeFence.invalidate()
                mutationHold.markUnknown(pendingMutation); pendingMutation = null
                if (pending || section == WorkbenchSection.MODELS) initialReadAttempted = false
                if (runtimePending) initialRuntimeReadAttempted = false
                pending = false; runtimePending = false
            }
        }
        else readInitialSection()
        updateControls(); updateRuntimeChrome()
    }

    private fun selectSection(value: WorkbenchSection) {
        if (section == value) return
        section = value; noticeText = null
        retainedDraft?.put("section", value.name)
        render()
        if (canRequest()) refreshSection()
        if (canRequestRuntime() && !initialRuntimeReadAttempted) {
            initialRuntimeReadAttempted = true; requestRuntime()
        }
    }

    private fun createNavigation() = RadioGroup(context).apply {
        tag = "workbench:tabs"; orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        background = surface(UiSemantics.Tone.NEUTRAL.surface)
        listOf(WorkbenchSection.TASKS to R.string.ui_workbench_tasks,
            WorkbenchSection.MODELS to R.string.ui_workbench_models_tab,
            WorkbenchSection.SETTINGS to R.string.ui_workbench_settings).forEach { (value, title) ->
            addView(RadioButton(context).apply {
                id = View.generateViewId(); text = context.getString(title); SettingsLayout.text(this, profile, 14)
                minimumHeight = px(profile.touchTarget); minimumWidth = px(profile.touchTarget)
                gravity = Gravity.CENTER; setPadding(space(8), space(6), space(8), space(6))
                tag = "workbench:tab:${value.name.lowercase()}"; buttonDrawable = null
                setOnClickListener { if (canRequest()) runAction { selectSection(value) } }
            }, RadioGroup.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
    }

    private fun updateNavigation() {
        WorkbenchSection.entries.forEachIndexed { index, value ->
            val tab = pageTabs.getChildAt(index) as RadioButton
            val selected = section == value
            segmentState(tab, selected)
            controls.add(tab to { true })
        }
    }

    fun captureDraft(): JSONObject = retainedDraft?.let { JSONObject(it.toString()) } ?: JSONObject()
        .put("section", section.name).put("filter", filter.name).put("diagnostic", diagnosticSection.name)
        .put("capture_window", captureWindow).put("baseline", baseline?.checkpoint() ?: JSONObject.NULL)
        .put("draft", draft?.checkpoint() ?: JSONObject.NULL)
        .put("settings_groups", JSONArray(expandedGroups.filter { it == "settings-diagnostics" || it == "settings-retention" }))

    fun restoreDraft(value: JSONObject) {
        if (released) return
        val restoredSection = WorkbenchSection.restored(value.getString("section"))
        WorkbenchTaskFilter.valueOf(value.getString("filter"))
        WorkbenchDiagnosticSection.valueOf(value.getString("diagnostic"))
        require(value.getString("capture_window").length <= 7)
        val base = value.optJSONObject("baseline")?.let(::readCheckpoint)
        val editing = value.optJSONObject("draft")?.let(::readCheckpoint)
        require((base == null) == (editing == null) && (base == null || base.revision == editing?.revision))
        val groups = value.optJSONArray("settings_groups") ?: JSONArray().apply {
            when (value.getString("section")) {
                "DIAGNOSTICS" -> put("settings-diagnostics")
                "RETENTION" -> put("settings-retention")
            }
        }
        require(groups.length() <= 2)
        for (index in 0 until groups.length()) require(groups.getString(index) in setOf("settings-diagnostics", "settings-retention"))
        retainedDraft = JSONObject(value.toString()).put("section", restoredSection.name)
            .put("settings_groups", JSONArray(groups.toString()))
        if (scope != null) { consumeDraft(); render() }
    }

    private fun consumeDraft() {
        val saved = retainedDraft ?: return
        section = WorkbenchSection.restored(saved.getString("section"))
        filter = WorkbenchTaskFilter.valueOf(saved.getString("filter"))
        diagnosticSection = WorkbenchDiagnosticSection.valueOf(saved.getString("diagnostic"))
        captureWindow = saved.getString("capture_window")
        baseline = saved.optJSONObject("baseline")?.let(::readCheckpoint)
        draft = saved.optJSONObject("draft")?.let(::readCheckpoint)
        saved.optJSONArray("settings_groups")?.let { groups ->
            if (groups.length() > 0) expandedGroups.add("settings-advanced")
            for (index in 0 until groups.length()) expandedGroups.add(groups.getString(index))
        }
        retainedDraft = null
    }

    private fun WorkbenchExecutionDraft.checkpoint() = JSONObject().put("revision", revision)
        .put("compression", compression).put("reasoning", reasoning).put("locale", locale)

    private fun readCheckpoint(value: JSONObject): WorkbenchExecutionDraft {
        val saved = WorkbenchExecutionDraft(value.getLong("revision"), value.getString("compression"),
            value.getString("reasoning"), value.getString("locale"))
        require(saved.revision >= 1 && saved.compression.length <= 6 && saved.reasoning.length <= 192 &&
            saved.locale in setOf("zh-CN", "en"))
        return saved
    }

    fun project(identityScope: String?, local: Boolean, busy: Boolean, state: JSONObject?,
                error: String?, paused: Boolean, pauseError: String?) {
        if (released) return
        if (draftIdentityScope != null && draftIdentityScope != identityScope) retainedDraft = null
        draftIdentityScope = identityScope
        mutationHold.bind(identityScope?.takeIf { it.isNotBlank() })
        val nextScope = identityScope?.takeIf { it.isNotBlank() && local }
        val changed = fence.bind(nextScope)
        runtimeFence.bind(nextScope)
        scope = nextScope
        localReady = local && nextScope != null
        hostBusy = busy
        host = if (nextScope == null) null else state
        hostError = error
        val pauseChanged = feedbackPaused != paused
        feedbackPaused = paused
        feedbackError = pauseError
        if (changed) {
            clearProjection()
            if (nextScope != null) consumeDraft()
            render()
        } else if (pauseChanged) render() else updateChrome()
        updateControls()
        // Exactly one initial read per authenticated local scope, including a failed read.
        if (canRequest() && !initialReadAttempted) {
            initialReadAttempted = true
            refreshSection()
        }
        if (canRequestRuntime() && !initialRuntimeReadAttempted) {
            initialRuntimeReadAttempted = true
            requestRuntime()
        }
    }

    fun release() {
        released = true
        retainedDraft = null
        fence.invalidate()
        runtimeFence.invalidate()
        clearProjection()
        updateControls(); updateRuntimeChrome()
        removeAllViews()
    }

    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        windowActive = windowVisibility == View.VISIBLE
        readInitialSection()
    }

    override fun onWindowVisibilityChanged(visibility: Int) {
        super.onWindowVisibilityChanged(visibility)
        windowActive = visibility == View.VISIBLE
        if (!windowActive) {
            fence.invalidate()
            runtimeFence.invalidate()
            mutationHold.markUnknown(pendingMutation); pendingMutation = null
            if (pending || section == WorkbenchSection.MODELS) initialReadAttempted = false
            pending = false
            if (runtimePending) initialRuntimeReadAttempted = false
            runtimePending = false
            activeDialog?.dismiss(); activeDialog = null
        } else readInitialSection()
        if (!released) { updateChrome(); updateControls() }
    }

    private fun readInitialSection() {
        if (canRequest() && !initialReadAttempted) { initialReadAttempted = true; refreshSection() }
        if (canRequestRuntime() && !initialRuntimeReadAttempted) { initialRuntimeReadAttempted = true; requestRuntime() }
    }

    private fun clearProjection() {
        activeDialog?.dismiss(); activeDialog = null
        mutationHold.markUnknown(pendingMutation); pendingMutation = null
        pending = false; initialReadAttempted = false
        tasks = null; selectedRef = null; detail = null; transcript = null
        listCursors.clear(); listCursors.add(null); nextListCursor = null
        transcriptCursors.clear(); transcriptCursors.add(null); nextTranscriptCursor = null
        settings = null; baseline = null; draft = null; pendingApply = null; pendingCancel = null
        runtimeState = null; runtimePending = false; runtimeUnknown = false; runtimeError = null
        initialRuntimeReadAttempted = false
        health = null; commandCatalog = null; errorSummary = null; taskDiagnostics = null; taskErrors = null
        captureWindow = "30000"; noticeText = null; noticeError = false
        modelOptions = null; expandedGroups.clear()
    }

    private fun canRequest() = !released && foreground && windowActive && isAttachedToWindow && localReady && !hostBusy && !pending &&
        scope != null && scope == currentScope() && localAvailable()

    private fun canMutate() = canRequest() && mutationHold.canBegin(scope)

    private fun request(operation: String, payload: JSONObject, onFailure: () -> Unit = {}, done: (JSONObject) -> Unit) {
        if (!canRequest()) return
        val commandOperation = if (operation == "control.invoke") payload.getString("operation") else operation
        val mutating = WorkbenchManagementContract.mutates(commandOperation)
        if (mutating && !canMutate()) return
        val command = if (mutating) mutationHold.begin(checkNotNull(scope), commandOperation, payload) else null
        pendingMutation = command
        pending = true
        val ticket = fence.begin()
        updateChrome(); updateControls()
        var settled = false
        try { invoke(operation, payload) response@{ result, failure ->
            if (settled) return@response
            settled = true
            if (released || !windowActive || !fence.accepts(ticket) || ticket.scope != currentScope() || !localAvailable()) {
                mutationHold.markUnknown(command)
                return@response
            }
            pending = false
            pendingMutation = null
            val hostFailure = result?.optJSONObject("_host_error")
            val error = failure ?: hostFailure?.optString("code")
            if (error != null || result == null) {
                val rejected = WorkbenchUiContract.definitelyRejected(hostFailure, failure)
                if (rejected) mutationHold.complete(command)
                else mutationHold.markUnknown(command)
                showError(error ?: "workbench.ui.no_response", rejected)
                onFailure()
            } else {
                try { done(result); mutationHold.complete(command) }
                catch (_: Exception) {
                    mutationHold.markUnknown(command); showError("workbench.ui.invalid_response"); onFailure()
                }
            }
            updateChrome(); updateControls()
        } } catch (_: Exception) {
            if (settled) return
            settled = true
            pending = false; pendingMutation = null
            mutationHold.markUnknown(command)
            showError("workbench.ui.no_response")
            onFailure()
            updateControls()
        }
    }

    private fun control(payload: JSONObject, done: (JSONObject) -> Unit) = request("control.invoke", payload) {
        WorkbenchUiContract.result(it, payload.getString("operation")); done(it)
    }

    private fun canRequestRuntime() = !released && foreground && windowActive && isAttachedToWindow && localReady &&
        section == WorkbenchSection.SETTINGS && !runtimePending &&
        scope != null && scope == currentScope() && localAvailable()

    private fun requestRuntime() {
        if (!canRequestRuntime()) return
        val ticket = runtimeFence.begin()
        runtimePending = true
        runtimeError = null
        updateRuntimeChrome()
        var settled = false
        try { invoke("runtime.snapshot", JSONObject()) response@{ result, failure ->
            if (settled) return@response
            settled = true
            if (released || !windowActive || !runtimeFence.accepts(ticket) || ticket.scope != currentScope() || !localAvailable())
                return@response
            runtimePending = false
            val error = failure ?: result?.optJSONObject("_host_error")?.optString("code")
            if (error != null || result == null) {
                runtimeUnknown = true
                runtimeError = readableError(error ?: "workbench.runtime.no_response")
            } else {
                try { runtimeState = WorkbenchRuntimeUiContract.validate(result); runtimeUnknown = false }
                catch (_: Exception) { runtimeUnknown = true; runtimeError = readableError("workbench.runtime.invalid_response") }
            }
            updateRuntimeChrome()
        } } catch (_: Exception) {
            if (settled || released || !runtimeFence.accepts(ticket)) return
            settled = true
            runtimePending = false; runtimeUnknown = true
            runtimeError = readableError("workbench.runtime.no_response")
            updateRuntimeChrome()
        }
    }

    private fun renderRuntime() {
        runtimeStatus = text("", 13).also {
            it.tag = "workbench:runtime-status"
            body.addView(it, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
        }
        runtimeTone = null
        runtimeNote = text("", 13).also {
            it.setPadding(0, space(6), 0, 0); body.addView(it)
        }
        settings?.getJSONObject("settings")?.let { actual ->
            body.addView(text(context.getString(R.string.ui_workbench_slots_summary,
                actual.getInt("active_main_slots"), actual.getInt("child_slots_per_main")), 13).apply {
                setPadding(0, space(8), 0, 0); fontFeatureSettings = "tnum"
            })
        }
    }

    private fun updateRuntimeChrome() {
        val badge = runtimeStatus ?: return
        val state = runtimeState ?: host?.optJSONObject("runtime")
        val label = when {
            runtimePending -> R.string.ui_b_processing
            runtimeUnknown || state == null -> R.string.ui_workbench_runtime_unknown
            state.optBoolean("cleanup_unknown") || state.optBoolean("cancellation_pending") -> R.string.ui_workbench_runtime_stopped
            WorkbenchRuntimeUiContract.acceptsNew(state) -> R.string.ui_workbench_runtime_enabled
            state.optString("phase") == "running" -> R.string.ui_workbench_runtime_running
            state.optString("phase") == "starting" -> R.string.ui_workbench_runtime_starting
            state.optString("reason_code") == "mobile.channels.workbench_parent_binding_required" -> R.string.ui_workbench_runtime_no_model
            else -> R.string.ui_workbench_runtime_stopped
        }
        val tone = when {
            runtimePending || label == R.string.ui_workbench_runtime_running || label == R.string.ui_workbench_runtime_starting -> UiSemantics.Tone.INFO
            runtimeError != null -> UiSemantics.Tone.ERROR
            runtimeUnknown || state == null || state.optBoolean("cleanup_unknown") ||
                label == R.string.ui_workbench_runtime_no_model -> UiSemantics.Tone.ATTENTION
            label == R.string.ui_workbench_runtime_enabled -> UiSemantics.Tone.SUCCESS
            else -> UiSemantics.Tone.NEUTRAL
        }
        val status = context.getString(label)
        if (runtimeTone != tone) {
            UiSemantics.status(badge, profile, status, tone)
            runtimeTone = tone
        } else if (!TextUtils.equals(badge.text, status)) badge.text = status

        val note = if (runtimePending) null else runtimeError ?: when {
            runtimeUnknown || state == null -> null
            state.optBoolean("cleanup_unknown") -> R.string.ui_workbench_cleanup_unknown
            state.optBoolean("cancellation_pending") -> R.string.ui_workbench_cancellation_pending
            label == R.string.ui_workbench_runtime_running -> R.string.ui_workbench_runtime_not_accepting
            label == R.string.ui_workbench_runtime_stopped -> WorkbenchModelOptions.errorResource(state.optString("reason_code"))
            else -> null
        }?.let { context.getString(it) }
        runtimeNote?.let {
            it.text = note.orEmpty(); it.visibility = if (note == null) GONE else VISIBLE
            it.setTextColor(if (runtimeError != null) Palette.error else Palette.muted)
        }
    }

    private fun refreshSection() {
        when (section) {
            WorkbenchSection.TASKS -> if (selectedRef == null) loadTasks() else loadDetail(selectedRef!!, true)
            WorkbenchSection.MODELS -> loadModelOptions()
            WorkbenchSection.SETTINGS -> loadSettings { refreshSettingsDetails() }
        }
    }

    private fun clearModelOptions() { modelOptions = null; render() }

    private fun loadModelOptions() = request("model.options", JSONObject(), onFailure = ::clearModelOptions) { result ->
        modelOptions = WorkbenchModelOptions.read(result)
        render()
    }

    private fun renderModelSelection() {
        val state = modelOptions
        val label = when (state?.selectionState) {
            "unselected" -> context.getString(R.string.ui_workbench_model_unselected)
            "invalid" -> context.getString(R.string.ui_workbench_model_invalid)
            "available" -> state.options.first { it.ref == state.selectedRef && it.available }.label
            else -> context.getString(R.string.ui_workbench_not_loaded)
        }
        card("model") {
            heading(R.string.ui_workbench_current_model, top = 0)
            body.addView(text(label, 18, state?.selectionState == "available").apply {
                tag = "workbench:model"
                setTextColor(when (state?.selectionState) {
                    "available" -> Palette.ink; "invalid" -> Palette.error; else -> Palette.muted
                })
            })
            if (state != null && state.options.none { it.available }) {
                body.addView(text(context.getString(R.string.ui_workbench_model_empty), 13).apply {
                    setPadding(0, space(6), 0, 0)
                })
            }
            command(R.string.ui_workbench_model_choose, R.drawable.ic_ui_chevron_down, "workbench:model-choose",
                { state != null && (state.selectedRef != null || state.options.any { it.available }) },
                role = UiSemantics.CommandRole.PRIMARY) { state?.let(::showModelOptions) }
            body.addView(text(context.getString(R.string.ui_workbench_model_ownership), 13).apply {
                setPadding(0, space(8), 0, 0)
            })
        }
        card("search") {
            heading(R.string.ui_workbench_independent_search, top = 0)
            command(R.string.ui_search_settings_title, R.drawable.ic_ui_search, "workbench:search") {
                request("search.snapshot", JSONObject()) { result -> showSearchSettings(result) }
            }
        }
    }

    private fun showModelOptions(state: WorkbenchModelOptions) {
        val options = listOf(null) + state.options.filter { it.available }
        val labels = options.map { it?.label ?: context.getString(R.string.ui_workbench_model_unselected) }
        var selected = if (state.selectionState == "invalid") -1 else options.indexOfFirst { it?.ref == state.selectedRef }
        val dialog = AlertDialog.Builder(context).setTitle(R.string.ui_workbench_model_choose)
            .setSingleChoiceItems(labels.toTypedArray(), selected) { choiceDialog, which ->
                selected = which
                (choiceDialog as AlertDialog).getButton(AlertDialog.BUTTON_POSITIVE).isEnabled =
                    state.canSave(options[which]?.ref)
            }
            .setPositiveButton(R.string.ui_workbench_save_choice, null)
            .setNegativeButton(android.R.string.cancel, null)
            .create()
        activeDialog?.dismiss(); activeDialog = dialog
        dialog.setOnDismissListener { if (activeDialog === dialog) activeDialog = null }
        dialog.show()
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).apply {
            isEnabled = false
            setOnClickListener {
                if (!canRequest() || modelOptions !== state || selected !in options.indices) return@setOnClickListener
                dialog.dismiss()
                runAction { saveModelOption(state, options[selected]?.ref) }
            }
        }
    }

    private fun saveModelOption(state: WorkbenchModelOptions, reference: String?) {
        if (!state.canSave(reference)) return
        val payload = JSONObject().put("model_option_ref", reference ?: JSONObject.NULL)
            .put("expected_catalog_revision", state.catalogRevision)
        request("model.select", payload, onFailure = ::clearModelOptions) { result ->
            require(result.opt("saved") == true)
            modelOptions = WorkbenchModelOptions.read(result).also { require(it.selectedRef == reference) }
            settings = null
            noticeText = null
            render()
            initialRuntimeReadAttempted = false
            refreshHost()
        }
    }

    private fun showSearchSettings(state: JSONObject) {
        require(state.getString("owner") == "workbench")
        val form = SearchSettingsDialog(context, profile, state, canSave = ::canRequest,
            dismissed = { dialog -> if (activeDialog === dialog) activeDialog = null }) { payload ->
            request("search.apply", payload) { result ->
                require(result.getString("owner") == "workbench" && result.opt("saved") == true)
                noticeText = context.getString(R.string.ui_search_settings_saved)
                noticeError = false
            }
        }
        activeDialog?.dismiss(); activeDialog = form.dialog
        form.dialog.show()
    }

    private fun refreshSettingsDetails() {
        if ("settings-advanced" !in expandedGroups) return
        val diagnostics = "settings-diagnostics" in expandedGroups
        val retention = "settings-retention" in expandedGroups
        if (retention || diagnostics && diagnosticSection == WorkbenchDiagnosticSection.HEALTH) {
            loadHealth { if (diagnostics && diagnosticSection != WorkbenchDiagnosticSection.HEALTH) loadDiagnosticSection() }
        } else if (diagnostics) loadDiagnosticSection()
    }

    private fun loadDiagnosticSection() = when (diagnosticSection) {
        WorkbenchDiagnosticSection.HEALTH -> loadHealth()
        WorkbenchDiagnosticSection.ERRORS -> loadErrors()
        WorkbenchDiagnosticSection.CATALOG -> loadCatalog()
    }

    private fun loadTasks() = control(WorkbenchUiContract.list(filter, listCursors.last())) { result ->
        tasks = WorkbenchUiContract.tasks(result)
        nextListCursor = WorkbenchUiContract.optionalString(result, "next_cursor")
        render()
    }

    private fun openTask(ref: String) {
        selectedRef = ref; detail = null; transcript = null; taskDiagnostics = null; taskErrors = null; nextTranscriptCursor = null
        pendingCancel = null; transcriptCursors.clear(); transcriptCursors.add(null)
        noticeText = null; render(); loadDetail(ref, true)
    }

    fun handleBack(): Boolean {
        if (section != WorkbenchSection.TASKS) return false
        if (selectedRef == null || released) return false
        fence.invalidate()
        mutationHold.markUnknown(pendingMutation)
        pendingMutation = null
        pending = false
        selectedRef = null
        detail = null
        transcript = null
        noticeText = null
        render()
        if (canRequest()) loadTasks()
        return true
    }

    private fun loadDetail(ref: String, readTranscript: Boolean) = control(WorkbenchUiContract.get(ref)) { result ->
        require(result.getString("execution_ref") == ref)
        if (result.getString("disposition") == "not_found") {
            detail = null; transcript = null; nextTranscriptCursor = null
            showError(WorkbenchUiContract.errorCode(result) ?: "task_not_found")
        } else {
            val task = WorkbenchUiContract.task(result.getJSONObject("task"))
            require(task.getString("execution_ref") == ref)
            detail = result
            taskDiagnostics = null
            render()
            if (readTranscript) loadTranscript(ref)
        }
    }

    private fun loadTranscript(ref: String) = control(WorkbenchUiContract.transcript(ref, transcriptCursors.last())) { result ->
        require(result.getString("execution_ref") == ref && result.getJSONArray("events").length() <= WorkbenchUiContract.PAGE_SIZE)
        if (result.getBoolean("reset_required")) {
            transcript = null; nextTranscriptCursor = null
            transcriptCursors.clear(); transcriptCursors.add(null)
            noticeText = context.getString(R.string.ui_workbench_history_reset); noticeError = true
        } else {
            transcript = result
            nextTranscriptCursor = WorkbenchUiContract.optionalString(result, "next_cursor")
        }
        render()
    }

    private fun loadSettings(after: () -> Unit = {}) = request("control.invoke", WorkbenchUiContract.snapshot()) { result ->
        val error = WorkbenchUiContract.errorCode(result)
        if (error != null) showError(error)
        else {
            val latest = WorkbenchUiContract.draft(result)
            settings = result
            if (!WorkbenchUiContract.settingsDirty(draft, baseline)) adoptSettings(latest)
            render()
            after()
        }
    }

    private fun adoptSettings(latest: WorkbenchExecutionDraft) {
        baseline = latest; draft = latest; pendingApply = null
    }

    private fun loadHealth(after: () -> Unit = {}) = control(WorkbenchUiContract.health()) { result ->
        val error = WorkbenchUiContract.errorCode(result)
        if (error != null) showError(error)
        else { require(result.getString("view") == "health"); health = result.getJSONObject("health"); render(); after() }
    }

    private fun loadCatalog() = control(WorkbenchManagementContract.catalog()) { result ->
        WorkbenchManagementContract.catalogCommands(result)
        commandCatalog = result; render()
    }

    private fun loadErrors(ref: String? = null) = control(WorkbenchManagementContract.errors(ref)) { result ->
        require(result.getString("view") == "error-summary" && result.getJSONArray("errors").length() <= WorkbenchUiContract.PAGE_SIZE)
        val error = WorkbenchUiContract.errorCode(result)
        if (error != null) showError(error)
        else {
            if (ref != null) for (index in 0 until result.getJSONArray("errors").length()) {
                require(result.getJSONArray("errors").getJSONObject(index).getString("execution_ref") == ref)
            }
            if (ref == null) errorSummary = result else taskErrors = result
            render()
        }
    }

    private fun loadTaskDiagnostics(ref: String) = control(WorkbenchManagementContract.taskState(ref)) { result ->
        require(result.getString("view") == "task-state")
        val error = WorkbenchUiContract.errorCode(result)
        if (error != null) showError(error)
        else {
            require(result.getJSONObject("task_state").getString("execution_ref") == ref)
            taskDiagnostics = result.getJSONObject("task_state"); render()
        }
    }

    private fun render() {
        controls.clear(); body.removeAllViews()
        runtimeStatus = null; runtimeNote = null; runtimeTone = null; conflictView = null
        noticeView = text("", 14).also {
            it.tag = "workbench:notice"; it.setPadding(0, space(8), 0, space(8)); body.addView(it)
        }
        unknownView = text("", 14).also {
            it.tag = "workbench:unknown-command"; it.setTextColor(Palette.error)
            it.setPadding(0, space(8), 0, space(8)); body.addView(it)
        }
        val toolbar = SettingsActionRow(context, profile).apply { setPadding(0, space(8), 0, space(8)) }
        statusRow = toolbar
        statusView = text("", 13).also {
            it.tag = "workbench:status"; toolbar.addView(it, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        }
        controls.add(pageRefresh to { true })
        if (feedbackPaused) toolbar.addView(icon(R.string.ui_workbench_resume, R.drawable.ic_ui_arrow_up, "workbench:resume") { resumeFeedback() })
        body.addView(toolbar)
        updateNavigation()
        try { if (localReady) when (section) {
            WorkbenchSection.TASKS -> if (selectedRef == null) renderTasks() else renderDetail()
            WorkbenchSection.MODELS -> renderModelSelection()
            WorkbenchSection.SETTINGS -> renderSettings()
        } } catch (_: Exception) {
            when (section) {
                WorkbenchSection.TASKS -> { tasks = null; detail = null; transcript = null; taskDiagnostics = null; taskErrors = null }
                WorkbenchSection.MODELS -> modelOptions = null
                WorkbenchSection.SETTINGS -> { settings = null; health = null; errorSummary = null; commandCatalog = null }
            }
            noticeText = readableError("workbench.ui.invalid_response"); noticeError = true
        }
        updateChrome(); updateControls()
    }

    private fun updateChrome() {
        updateRuntimeChrome()
        val status = when {
            feedbackError != null || feedbackPaused -> context.getString(R.string.ui_workbench_paused)
            hostError != null -> context.getString(R.string.ui_workbench_status_unavailable)
            !localReady -> context.getString(R.string.status_disconnected)
            pending -> context.getString(R.string.ui_workbench_reading)
            else -> null
        }
        statusView?.text = status.orEmpty()
        statusView?.setTextColor(if (feedbackError != null || hostError != null) Palette.error else Palette.muted)
        statusRow?.visibility = if (status == null) GONE else VISIBLE
        noticeView?.text = noticeText.orEmpty()
        noticeView?.visibility = if (noticeText == null) View.GONE else View.VISIBLE
        noticeView?.setTextColor(if (noticeError) Palette.error else Palette.muted)
        val unresolved = mutationHold.unresolved(scope)
        unknownView?.setText(R.string.ui_workbench_mutation_unconfirmed)
        unknownView?.visibility = if (unresolved == null) View.GONE else View.VISIBLE
    }

    private fun updateControls() {
        conflictView?.visibility = if (settingsConflict()) VISIBLE else GONE
        controls.forEach { (view, condition) -> view.isEnabled = canRequest() && condition() }
    }

    private fun renderTasks() {
        renderTaskFilters()
        val rows = tasks
        if (rows == null) body.addView(text(context.getString(R.string.ui_workbench_not_loaded), 14))
        else if (rows.isEmpty()) body.addView(text(context.getString(R.string.ui_workbench_no_tasks), 14))
        else rows.forEach { row ->
            val ref = row.getString("execution_ref")
            val display = row.getJSONObject("display")
            val item = LinearLayout(context).apply {
                orientation = VERTICAL; minimumHeight = px(profile.settingsRowMin); tag = "workbench:task:$ref"
                val padding = space(16)
                setPadding(padding, space(12), padding, space(12))
                background = RippleDrawable(ColorStateList.valueOf(Palette.ripple), surface(Palette.surface, Palette.divider), null)
                val headline = LinearLayout(context).apply { orientation = HORIZONTAL; gravity = Gravity.TOP; setBaselineAligned(false) }
                headline.addView(text(display.getString("display_name"), 16, true).apply {
                    tag = "workbench:task-name:$ref"; maxLines = 2; ellipsize = TextUtils.TruncateAt.END
                }, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                headline.addView(taskStateView(row), LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { marginStart = space(8) })
                addView(headline)
                if (display.getString("display_name") != display.getString("display_title"))
                    addView(text(display.getString("display_title"), 14).apply {
                        tag = "workbench:task-title:$ref"; setPadding(0, space(4), 0, 0)
                        setTextColor(Palette.muted)
                        maxLines = 3; ellipsize = TextUtils.TruncateAt.END
                    })
                addView(text(context.getString(R.string.ui_workbench_task_metadata,
                    origin(row.getString("origin_kind")), date(row.getLong("updated_at_unix_ms"))), 13).apply {
                    setPadding(0, space(4), 0, 0)
                })
                contentDescription = display.getString("display_name") + ", " + display.getString("display_title") + ", " + taskState(row)
                isFocusable = true; setOnClickListener { if (canRequest()) runAction { openTask(ref) } }
            }
            controls.add(item to { true })
            body.addView(item, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = space(8) })
        }
        pagination(listCursors.size, listCursors.size > 1, nextListCursor != null, "tasks", previous = {
            listCursors.removeAt(listCursors.lastIndex); loadTasks()
        }, next = { listCursors.add(nextListCursor); loadTasks() })
    }

    private fun renderTaskFilters() {
        val group = SettingsChoiceGroup(context, profile).apply { tag = "workbench:filter" }
        listOf(WorkbenchTaskFilter.ALL to R.string.ui_workbench_filter_all,
            WorkbenchTaskFilter.LIVE to R.string.ui_workbench_filter_live,
            WorkbenchTaskFilter.TERMINAL to R.string.ui_workbench_filter_terminal).forEach { (value, title) ->
            val button = RadioButton(context).apply {
                id = View.generateViewId(); setText(title); SettingsLayout.text(this, profile, 14)
                minimumHeight = px(profile.touchTarget); gravity = Gravity.CENTER
                setPadding(space(8), space(6), space(8), space(6)); buttonDrawable = null
                tag = "workbench:filter:${value.name.lowercase()}"
                segmentState(this, filter == value, pill = true)
                setOnClickListener {
                    if (value != filter && canRequest()) runAction {
                        filter = value
                        listCursors.clear(); listCursors.add(null); tasks = null; nextListCursor = null
                        noticeText = null; render(); loadTasks()
                    }
                }
            }
            group.addView(button, RadioGroup.LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply {
                marginEnd = space(4); bottomMargin = space(4)
            })
            controls.add(button to { true })
        }
        body.addView(group, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { bottomMargin = space(8) })
    }

    private fun renderDetail() {
        command(R.string.ui_workbench_back_to_tasks, R.drawable.ic_ui_arrow_left, "workbench:detail-back", localNavigation = true) {
            handleBack()
        }
        val value = detail ?: return
        val task = value.getJSONObject("task")
        val display = task.getJSONObject("display")
        val identity = SettingsActionRow(context, profile)
        identity.addView(text(display.getString("display_name"), 18, true).apply {
            tag = "workbench:detail-name"; setTextIsSelectable(true)
        }, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        identity.addView(taskStateView(task)); body.addView(identity)
        body.addView(text(display.getString("display_title"), 14).apply {
            tag = "workbench:detail-title"; setPadding(0, space(4), 0, space(6)); setTextIsSelectable(true); setTextColor(Palette.muted)
        })
        renderDelivery(value)
        val actionStart = body.childCount
        command(R.string.ui_workbench_cancel_task, R.drawable.ic_ui_square, "workbench:cancel", { canMutate() && WorkbenchUiContract.canCancel(task) },
            role = UiSemantics.CommandRole.DANGER) { changeTask(task, false) }
        val observation = taskDiagnostics ?: value.optJSONObject("observation")
        command(R.string.ui_workbench_fuse_task, R.drawable.ic_ui_square, "workbench:fuse", {
            canMutate() && WorkbenchUiContract.canCancel(task) && observation?.optBoolean("emergency_fused") != true
        }, role = UiSemantics.CommandRole.DANGER) { changeTask(task, true) }
        command(R.string.ui_workbench_read_task_diagnostics, R.drawable.ic_ui_info, "workbench:task-diagnostics") {
            expandedGroups.add("task-technical"); loadTaskDiagnostics(selectedRef!!)
        }
        command(R.string.ui_workbench_read_errors, R.drawable.ic_ui_info, "workbench:task-errors") {
            expandedGroups.add("task-technical"); loadErrors(selectedRef!!)
        }
        combineActions(actionStart)
        detailsGroup(R.string.ui_workbench_execution_details, "task-technical") {
        fact(R.string.ui_workbench_execution_ref, selectedRef!!)
        fact(R.string.ui_workbench_origin, origin(task.getString("origin_kind")))
        fact(R.string.ui_workbench_port, task.getString("task_port_ref"))
        fact(R.string.ui_workbench_created, date(task.getLong("created_at_unix_ms")))
        fact(R.string.ui_workbench_updated, date(task.getLong("updated_at_unix_ms")))
        if (!task.isNull("finalized_at_unix_ms")) fact(R.string.ui_workbench_finalized, date(task.getLong("finalized_at_unix_ms")))
        val observationError = value.optJSONObject("observation_error")
        if (observationError != null) fact(R.string.ui_workbench_observation_error, observationError.optString("code"))
        if (observation != null) renderTaskState(observation)
        val budget = observation?.optJSONObject("budget")
        if (budget != null) {
            heading(R.string.ui_workbench_budget)
            fact(R.string.ui_workbench_budget_mode, budget.optString("mode"))
            listOf("hard_limits" to R.string.ui_workbench_budget_limits, "total_known_consumed" to R.string.ui_workbench_budget_consumed,
                "root_remaining" to R.string.ui_workbench_budget_remaining).forEach { (key, title) ->
                budget.optJSONObject(key)?.let { fact(title, vector(it)) }
            }
            if (!budget.isNull("unknown_liability_count")) fact(R.string.ui_workbench_unknown_liabilities, budget.getLong("unknown_liability_count").toString())
        }
        fact(R.string.ui_workbench_cleanup_state, WorkbenchUiContract.optionalString(observation, "cleanup_state")
            ?: context.getString(R.string.ui_workbench_not_exposed))
        fact(R.string.ui_workbench_artifact_count, task.getInt("artifact_count").toString())
        fact(R.string.ui_workbench_provenance_count, task.getInt("provenance_count").toString())
        val errors = task.getJSONArray("errors")
        if (errors.length() > 0) {
            heading(R.string.ui_workbench_errors)
            for (index in 0 until errors.length()) {
                val error = errors.getJSONObject(index)
                body.addView(text(error.getString("code") + "\n" + error.getString("sanitized_summary"), 14))
            }
        }
        taskErrors?.let { renderErrorSummary(it) }
        renderCapture(selectedRef) { task.getString("lifecycle_state") != "terminal" }
        }
        renderTranscript()
    }

    private fun renderDelivery(value: JSONObject) {
        heading(R.string.ui_workbench_delivery)
        val delivery = value.optJSONObject("delivery")
        val deliveryError = value.optJSONObject("delivery_error")
        if (deliveryError != null) fact(R.string.ui_workbench_observation_error, deliveryError.optString("code"))
        if (delivery == null) body.addView(text(context.getString(R.string.ui_workbench_delivery_unavailable), 14))
        else {
            body.addView(text(delivery.getString("result_summary"), 16).apply {
                tag = "workbench:result-summary"; setTextIsSelectable(true)
                setPadding(0, space(6), 0, space(8))
            })
            val state = delivery.getString("state")
            body.addView(UiSemantics.status(text("", 13), profile, deliveryState(state), when (state) {
                "accepted" -> UiSemantics.Tone.SUCCESS; "pending" -> UiSemantics.Tone.ATTENTION; else -> UiSemantics.Tone.NEUTRAL
            }), LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            if (delivery.getBoolean("result_summary_truncated")) body.addView(text(context.getString(R.string.ui_workbench_truncated), 12))
            if (!delivery.isNull("acknowledged_at_unix_ms")) fact(R.string.ui_workbench_acknowledged, date(delivery.getLong("acknowledged_at_unix_ms")))
        }
    }

    private fun renderTaskState(value: JSONObject) {
        heading(R.string.ui_workbench_diagnostics)
        listOf("phase" to R.string.ui_workbench_phase, "generation" to R.string.ui_workbench_generation,
            "cancel_requested" to R.string.ui_workbench_cancel_requested, "emergency_fused" to R.string.ui_workbench_fused,
            "consultation_open" to R.string.ui_workbench_consultation, "child_assignments" to R.string.ui_workbench_child_assignments,
            "child_results" to R.string.ui_workbench_child_results).forEach { (key, title) ->
            fact(title, if (value.isNull(key)) context.getString(R.string.ui_workbench_not_exposed) else value.get(key).toString())
        }
        val timing = value.optJSONObject("timing_capture")
        fact(R.string.ui_workbench_timing_state, timing?.getString("state") ?: context.getString(R.string.ui_workbench_no_capture))
        if (timing != null) {
            fact(R.string.ui_workbench_capture_started, date(timing.getLong("captured_at_unix_ms")))
            listOf("worker_wall_ms" to R.string.ui_workbench_worker_ms,
                "worker_thread_cpu_ms" to R.string.ui_workbench_worker_cpu_ms,
                "provider_submit_and_wait_wall_ms" to R.string.ui_workbench_provider_ms).forEach { (key, title) ->
                fact(title, if (timing.isNull(key)) context.getString(R.string.ui_workbench_not_exposed) else timing.getLong(key).toString())
            }
            if (timing.getBoolean("truncated")) body.addView(text(context.getString(R.string.ui_workbench_truncated), 12))
        }
    }

    private fun renderTranscript() {
        heading(R.string.ui_workbench_transcript)
        val value = transcript ?: return
        val error = WorkbenchUiContract.errorCode(value)
        if (error != null) { body.addView(text(readableError(error), 14)); return }
        val failures = value.optJSONArray("failure_diagnostics")
        if (failures != null && (0 until failures.length()).any { index ->
                val failure = failures.optJSONObject(index)
                failure?.optString("phase") == "workbench.model_response" &&
                    failure.optString("error_code") == "llm.provider_request_failed" &&
                    failure.optString("status") == "http_429"
            }) body.addView(UiSemantics.status(text("", 13), profile,
                context.getString(R.string.ui_workbench_model_busy), UiSemantics.Tone.ATTENTION).apply {
                tag = "workbench:model-busy"
            }, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        fact(R.string.ui_workbench_history_state, value.getString("history_state"))
        val events = value.getJSONArray("events")
        if (events.length() == 0) body.addView(text(context.getString(R.string.ui_workbench_no_events), 14))
        for (index in 0 until events.length()) {
            val event = events.getJSONObject(index)
            divider()
            body.addView(text(event.getLong("sequence").toString() + " / " + event.getString("status") + " / " + date(event.getLong("occurred_at_unix_ms")), 12))
            body.addView(text(event.getString("summary"), 14).apply { setTextIsSelectable(true) })
            if (event.getBoolean("summary_truncated")) body.addView(text(context.getString(R.string.ui_workbench_truncated), 12))
        }
        pagination(transcriptCursors.size, transcriptCursors.size > 1, nextTranscriptCursor != null, "transcript", previous = {
            transcriptCursors.removeAt(transcriptCursors.lastIndex); loadTranscript(selectedRef!!)
        }, next = { transcriptCursors.add(nextTranscriptCursor); loadTranscript(selectedRef!!) })
    }

    private fun changeTask(task: JSONObject, fuse: Boolean) {
        val ref = task.getString("execution_ref")
        val reason = input("", InputType.TYPE_CLASS_TEXT).apply { filters = arrayOf(InputFilter.LengthFilter(2048)); tag = "workbench:cancel-reason" }
        val dialog = AlertDialog.Builder(context).setTitle(if (fuse) R.string.ui_workbench_fuse_task else R.string.ui_workbench_cancel_task)
            .setMessage(if (fuse) R.string.ui_workbench_fuse_confirmation else R.string.ui_workbench_cancel_confirmation)
            .setView(SettingsLayout.dialogContent(context, reason))
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton(R.string.ui_workbench_cancel_confirm, null).create()
        dialog.setOnShowListener {
            SettingsLayout.dialog(dialog, profile)
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                if (!canMutate()) { dialog.dismiss(); return@setOnClickListener }
                val why = reason.text.toString().trim()
                val command = try {
                    val previous = pendingCancel
                    val operation = if (fuse) "llm.control.task.fuse" else "llm.control.task.cancel"
                    if (previous?.optString("operation") == operation && previous.optString("execution_ref") == ref && previous.optString("reason") == why) previous
                    else if (fuse) WorkbenchManagementContract.fuse(ref, why, "android-wb-fuse-" + UUID.randomUUID())
                    else WorkbenchUiContract.cancel(ref, why, "android-wb-cancel-" + UUID.randomUUID())
                } catch (_: IllegalArgumentException) { reason.error = context.getString(R.string.ui_workbench_invalid_reason); return@setOnClickListener }
                pendingCancel = command
                dialog.dismiss()
                control(command) { result ->
                    val error = WorkbenchUiContract.errorCode(result)
                    if (error != null) showError(error)
                    else {
                        require(result.getString("execution_ref") == ref)
                        noticeText = context.getString(if (fuse) R.string.ui_workbench_fuse_receipt else R.string.ui_workbench_cancel_receipt,
                            result.getString("disposition")); noticeError = false
                        pendingCancel = null
                        loadDetail(ref, false)
                    }
                }
            }
        }
        activeDialog?.dismiss(); activeDialog = dialog
        dialog.setOnDismissListener { reason.text?.clear(); if (activeDialog === dialog) activeDialog = null }
        dialog.show()
    }

    private fun renderSettings() {
        card("runtime") {
            heading(R.string.ui_workbench_runtime, top = 0)
            renderRuntime()
        }
        card("execution") {
            heading(R.string.ui_workbench_execution, top = 0)
            renderExecution()
        }
        card("advanced") {
            detailsGroup(R.string.ui_workbench_advanced, "settings-advanced", R.drawable.ic_ui_sliders,
                onExpand = ::refreshSettingsDetails) {
                detailsGroup(R.string.ui_workbench_capacity, "execution-contract", R.drawable.ic_ui_layers) { renderCapacity() }
                detailsGroup(R.string.ui_workbench_runtime_diagnostics, "settings-diagnostics", R.drawable.ic_ui_info,
                    UiSemantics.Tone.INFO.ink, onExpand = { loadDiagnosticSection() }) { renderDiagnostics() }
                detailsGroup(R.string.ui_workbench_retention_settings, "settings-retention", R.drawable.ic_ui_clock,
                    UiSemantics.Tone.ATTENTION.ink, onExpand = { loadHealth() }) { renderRetention() }
            }
        }
    }

    private fun renderExecution() {
        val state = settings
        if (state == null) { body.addView(text(context.getString(R.string.ui_workbench_not_loaded), 14)); return }
        val base = baseline ?: return
        val editing = draft ?: return
        renderSettingsConflict(state)
        field(R.string.ui_workbench_compression, editing.compression, "workbench:compression", InputType.TYPE_CLASS_NUMBER, 6) { value ->
            draft = draft?.copy(compression = value.toIntOrNull()?.toString() ?: value)
            updateControls()
        }
        val reasoning = WorkbenchUiContract.reasoningOptions(editing.reasoning, base.reasoning)
        choice(R.string.ui_workbench_reasoning, reasoning.map { ref ->
            WorkbenchUiContract.reasoningLabel(ref)?.let { context.getString(it) }
                ?: if (ref.isBlank()) context.getString(R.string.ui_workbench_reasoning_unspecified)
                else context.getString(R.string.ui_workbench_reasoning_custom, ref)
        }, reasoning.indexOf(editing.reasoning), "workbench:reasoning") { index ->
            draft = draft?.copy(reasoning = reasoning[index]); updateControls()
        }
        choice(R.string.ui_workbench_name_locale, listOf(context.getString(R.string.ui_workbench_locale_zh), context.getString(R.string.ui_workbench_locale_en)),
            if (editing.locale == "en") 1 else 0, "workbench:locale") { index ->
            draft = draft?.copy(locale = if (index == 1) "en" else "zh-CN"); updateControls()
        }
        command(R.string.ui_workbench_save_settings, R.drawable.ic_ui_check, "workbench:settings-save", ::canSaveSettings,
            role = UiSemantics.CommandRole.PRIMARY) { saveSettings() }
    }

    private fun settingsConflict() = WorkbenchUiContract.settingsConflict(draft, baseline,
        settings?.getJSONObject("settings")?.getLong("settings_revision"))

    private fun canSaveSettings() = canMutate() && WorkbenchUiContract.settingsDirty(draft, baseline) && !settingsConflict()

    private fun renderSettingsConflict(state: JSONObject) {
        val start = body.childCount
        body.addView(text(context.getString(R.string.ui_workbench_stale_draft), 14).apply {
            setTextColor(UiSemantics.Tone.ATTENTION.ink)
        })
        command(R.string.ui_workbench_adopt_latest, null, "workbench:settings-reload", ::settingsConflict) {
            adoptSettings(WorkbenchUiContract.draft(state)); noticeText = null; render()
        }
        conflictView = groupSince(start).apply {
            tag = "workbench:settings-conflict"
            background = surface(UiSemantics.Tone.ATTENTION.surface)
            val inset = space(12); setPadding(inset, inset, inset, inset)
            body.addView(this)
        }
    }

    private fun renderCapacity() {
        val actual = settings?.getJSONObject("settings")
        if (actual == null) { body.addView(text(context.getString(R.string.ui_workbench_not_loaded), 14)); return }
        metricRow(listOf(R.string.ui_workbench_parent_slots to actual.getInt("active_main_slots").toString(),
            R.string.ui_workbench_child_slots to actual.getInt("child_slots_per_main").toString()))
        fact(R.string.ui_workbench_settings_revision, actual.getLong("settings_revision").toString())
        baseline?.let { fact(R.string.ui_workbench_draft_revision, it.revision.toString()) }
    }

    private fun saveSettings() {
        if (!canSaveSettings()) return
        val editing = draft ?: return
        val base = baseline ?: return
        val command = try {
            val candidate = WorkbenchUiContract.apply(editing, base, "android-wb-settings-" + UUID.randomUUID())
            val previous = pendingApply
            if (previous?.getLong("expected_settings_revision") == editing.revision && previous.getJSONObject("patch").toString() == candidate.getJSONObject("patch").toString()) previous else candidate
        } catch (error: IllegalArgumentException) { showError(error.message ?: "workbench.ui.invalid_settings"); return }
        pendingApply = command
        control(command) { result ->
            val error = WorkbenchUiContract.errorCode(result)
            if (error != null) showError(error)
            else {
                val savedRevision = result.getLong("settings_revision")
                require(savedRevision >= editing.revision)
                result.getJSONArray("changes")
                noticeText = context.getString(if (result.getString("disposition") == "no-change")
                    R.string.ui_workbench_no_changes else R.string.ui_workbench_settings_saved)
                noticeError = false; baseline = null; draft = null; pendingApply = null
            }
            loadSettings()
        }
    }

    private fun renderDiagnostics() {
        choice(R.string.ui_workbench_diagnostic_view, listOf(R.string.ui_workbench_health, R.string.ui_workbench_errors,
            R.string.ui_workbench_command_catalog).map { context.getString(it) }, diagnosticSection.ordinal, "workbench:diagnostic-view") { index ->
            diagnosticSection = WorkbenchDiagnosticSection.entries[index]; noticeText = null; render(); loadDiagnosticSection()
        }
        when (diagnosticSection) {
            WorkbenchDiagnosticSection.HEALTH -> {
                renderHealth()
                renderCapture(null) { health?.getLong("live_tasks") == 0L }
            }
            WorkbenchDiagnosticSection.ERRORS -> errorSummary?.let { renderErrorSummary(it) }
                ?: body.addView(text(context.getString(R.string.ui_workbench_not_loaded), 14))
            WorkbenchDiagnosticSection.CATALOG -> {
                val catalog = commandCatalog
                if (catalog == null) body.addView(text(context.getString(R.string.ui_workbench_not_loaded), 14))
                else {
                    fact(R.string.ui_workbench_catalog_revision, catalog.getLong("catalog_revision").toString())
                    WorkbenchManagementContract.catalogCommands(catalog).forEach { value ->
                        divider()
                        body.addView(text(value.getString("command_ref"), 14, true))
                        fact(R.string.ui_workbench_command_mode, value.getString("mode"))
                        fact(R.string.ui_workbench_command_risk, value.getString("risk"))
                        fact(R.string.ui_workbench_command_boundary, value.getJSONArray("effect_boundaries").join(", "))
                        fact(R.string.ui_workbench_command_available, context.getString(
                            if (value.getBoolean("available") && WorkbenchManagementContract.mobileAvailable(value.getString("command_ref")))
                                R.string.ui_workbench_mobile_available else R.string.ui_workbench_mobile_unavailable))
                    }
                }
            }
        }
    }

    private fun renderErrorSummary(value: JSONObject) {
        heading(R.string.ui_workbench_errors)
        val errors = value.getJSONArray("errors")
        if (errors.length() == 0) body.addView(text(context.getString(R.string.ui_workbench_no_errors), 14))
        for (index in 0 until errors.length()) {
            val error = errors.getJSONObject(index)
            divider(); body.addView(text(error.getString("execution_ref"), 12))
            body.addView(text(error.getString("code") + "\n" + error.getString("sanitized_summary"), 14))
            fact(R.string.ui_workbench_error_retryable, error.getBoolean("retryable").toString())
        }
        if (errors.length() == WorkbenchUiContract.PAGE_SIZE) body.addView(text(context.getString(R.string.ui_workbench_errors_bounded), 12))
    }

    private fun renderCapture(ref: String?, available: () -> Boolean) {
        heading(R.string.ui_workbench_timing)
        field(R.string.ui_workbench_capture_window, captureWindow, "workbench:capture-window", InputType.TYPE_CLASS_NUMBER, 7) { captureWindow = it }
        command(if (ref == null) R.string.ui_workbench_capture_next else R.string.ui_workbench_capture_task,
            R.drawable.ic_ui_info, "workbench:capture", { canMutate() && available() }) {
            val payload = try { WorkbenchManagementContract.capture(ref, captureWindow) }
                catch (_: IllegalArgumentException) { showError("workbench.ui.invalid_capture_window"); return@command }
            confirm(R.string.ui_workbench_capture_confirmation) {
                control(payload) { result ->
                    val state = WorkbenchManagementContract.captureState(result, payload)
                    noticeText = context.getString(R.string.ui_workbench_capture_receipt, state); noticeError = false
                    render()
                    if (ref != null && state == "active") loadTaskDiagnostics(ref)
                }
            }
        }
    }

    private fun renderRetention() {
        body.addView(text(context.getString(R.string.ui_workbench_retention_seven_days), 14))
        body.addView(text(context.getString(R.string.ui_workbench_retention_ack_policy), 14))
        renderHealth()
        val maintenanceError = WorkbenchUiContract.optionalString(host?.optJSONObject("management"), "retention_error")
        fact(R.string.ui_workbench_retention_error, maintenanceError ?: context.getString(R.string.ui_workbench_no_recorded_error))
        command(R.string.ui_workbench_run_maintenance, R.drawable.ic_ui_trash, "workbench:maintenance", { canMutate() && health != null },
            role = UiSemantics.CommandRole.DANGER) {
            loadHealth {
                val observed = health ?: return@loadHealth
                confirmMessage(context.getString(R.string.ui_workbench_maintenance_scope_confirmation,
                    observed.getLong("live_tasks"), observed.getLong("terminal_tasks"), observed.getLong("pending_terminal_reports"))) {
                    request("maintenance.run", JSONObject()) { result ->
                        require(result.has("error"))
                        val error = WorkbenchUiContract.errorCode(result)
                        noticeText = if (error == null) context.getString(R.string.ui_workbench_maintenance_checked) else readableError(error)
                        noticeError = error != null
                        loadHealth { refreshHost() }
                    }
                }
            }
        }
    }

    private fun renderHealth() {
        heading(R.string.ui_workbench_health)
        val observed = health
        if (observed == null) body.addView(text(context.getString(R.string.ui_workbench_not_loaded), 14))
        else {
            val counts = listOf("queued_tasks" to R.string.ui_workbench_queued_count, "active_tasks" to R.string.ui_workbench_active_count,
                "closing_tasks" to R.string.ui_workbench_closing_count, "terminal_tasks" to R.string.ui_workbench_terminal_count,
                "pending_terminal_reports" to R.string.ui_workbench_pending_reports, "pending_cleanup_tasks" to R.string.ui_workbench_pending_cleanup)
            counts.chunked(2).forEach { pair -> metricRow(pair.map { (key, title) -> title to observed.getLong(key).toString() }) }
            fact(R.string.ui_workbench_provider, observed.getString("provider_status"))
            fact(R.string.ui_workbench_provider_jobs, context.getString(R.string.ui_workbench_jobs_count,
                observed.getInt("provider_active_jobs"), observed.getInt("provider_max_active_jobs")))
            fact(R.string.ui_workbench_observed, date(observed.getLong("observed_at_unix_ms")))
        }
    }

    private fun heading(title: Int, top: Int = 16) {
        body.addView(text(context.getString(title), 16, true).apply {
            setPadding(0, space(top), 0, space(6)); setAccessibilityHeading(true)
        })
    }
    private fun fact(title: Int, value: String) {
        val block = value.contains('\n') || title in setOf(R.string.ui_workbench_execution_ref, R.string.ui_workbench_port,
            R.string.ui_workbench_budget_limits, R.string.ui_workbench_budget_consumed, R.string.ui_workbench_budget_remaining)
        val row = LinearLayout(context).apply {
            orientation = if (block) VERTICAL else HORIZONTAL; gravity = Gravity.TOP; setBaselineAligned(false)
            setPadding(0, space(6), 0, space(6))
        }
        row.addView(text(context.getString(title), 12), if (block)
            LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT) else
            LayoutParams(px(104), ViewGroup.LayoutParams.WRAP_CONTENT).apply { marginEnd = space(8) })
        row.addView(text(value.ifBlank { "-" }, 14).apply {
            setTextIsSelectable(true); fontFeatureSettings = "tnum"
            if (block) setPadding(0, space(3), 0, 0)
        }, if (block) LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            else LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        body.addView(row)
    }

    private fun metricRow(values: List<Pair<Int, String>>) {
        val row = LinearLayout(context).apply {
            orientation = HORIZONTAL; setBaselineAligned(false)
            setPadding(0, space(8), 0, space(8))
        }
        values.forEachIndexed { index, (title, value) ->
            val metric = LinearLayout(context).apply {
                orientation = VERTICAL
                addView(text(value, 20, true).apply { fontFeatureSettings = "tnum"; setTextIsSelectable(true) })
                addView(text(context.getString(title), 12).apply { setPadding(0, space(4), 0, 0) })
            }
            row.addView(metric, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { if (index > 0) marginStart = space(12) })
        }
        body.addView(row)
    }

    private fun combineActions(start: Int) {
        val row = SettingsActionRow(context, profile).apply { setPadding(0, space(6), 0, space(6)) }
        while (body.childCount > start) {
            val action = body.getChildAt(start)
            body.removeViewAt(start)
            row.addView(action, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        body.addView(row)
    }

    private fun surface(fill: Int, stroke: Int? = null, radius: Int = profile.corner) = GradientDrawable().apply {
        setColor(fill); cornerRadius = px(radius).toFloat()
        stroke?.let { setStroke(px(1).coerceAtLeast(1), it) }
    }

    private fun segmentState(tab: RadioButton, selected: Boolean, pill: Boolean = false) {
        tab.isChecked = selected
        tab.setTextColor(if (selected) Palette.accent else Palette.ink)
        tab.setTypeface(tab.typeface, if (selected) Typeface.BOLD else Typeface.NORMAL)
        val fill = if (selected) Palette.accentSoft else if (pill) UiSemantics.Tone.NEUTRAL.surface else Color.TRANSPARENT
        tab.background = RippleDrawable(ColorStateList.valueOf(Palette.ripple),
            surface(fill, radius = if (pill) profile.touchTarget else profile.corner), null)
    }

    private fun groupSince(start: Int) = LinearLayout(context).apply {
        orientation = VERTICAL
        while (body.childCount > start) {
            val child = body.getChildAt(start); body.removeViewAt(start); addView(child)
        }
    }

    private fun card(key: String, renderContents: () -> Unit) {
        val start = body.childCount
        renderContents()
        val group = groupSince(start).apply {
            tag = "workbench:card:$key"
            val inset = space(16); setPadding(inset, inset, inset, inset)
            background = surface(Palette.surface, Palette.divider)
        }
        body.addView(group, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { bottomMargin = space(12) })
    }

    private fun detailsGroup(title: Int, key: String, glyph: Int? = null, color: Int = Palette.ink,
                             onExpand: (() -> Unit)? = null, renderContents: () -> Unit) {
        val start = body.childCount
        renderContents()
        val content = groupSince(start).apply {
            visibility = if (key in expandedGroups) VISIBLE else GONE
            tag = "workbench:details:$key"
        }
        val trigger = text(context.getString(title), 16, true).apply {
            tag = "workbench:details-toggle:$key"; minimumHeight = px(profile.touchTarget)
            gravity = Gravity.CENTER_VERTICAL; isFocusable = true; setTextColor(color)
            compoundDrawableTintList = ColorStateList.valueOf(color); compoundDrawablePadding = space(8)
            setPadding(0, space(8), 0, space(8))
        }
        fun update() {
            val expanded = key in expandedGroups
            trigger.setCompoundDrawablesRelativeWithIntrinsicBounds(glyph ?: 0, 0,
                if (expanded) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right, 0)
            trigger.stateDescription = context.getString(if (expanded) R.string.ui_detail_expanded else R.string.ui_detail_collapsed)
        }
        trigger.setOnClickListener {
            if (key in expandedGroups) expandedGroups.remove(key) else expandedGroups.add(key)
            content.visibility = if (key in expandedGroups) View.VISIBLE else View.GONE
            update()
            if (key in expandedGroups && canRequest()) onExpand?.invoke()
        }
        update(); body.addView(trigger); body.addView(content)
    }

    private fun field(title: Int, value: String, key: String, type: Int, limit: Int, changed: (String) -> Unit) {
        val fieldLabel = text(context.getString(title), 13).apply { setPadding(0, space(12), 0, space(6)) }
        body.addView(fieldLabel)
        val edit = input(value, type).apply {
            id = View.generateViewId(); fieldLabel.labelFor = id
            tag = key; filters = arrayOf(InputFilter.LengthFilter(limit))
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) { changed(s.toString()) }
                override fun afterTextChanged(s: Editable?) {}
            })
        }
        controls.add(edit to { true }); body.addView(edit, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
    }

    private fun input(value: String, type: Int) = EditText(context).apply {
        setText(value); inputType = type; SettingsLayout.input(this, profile); isSingleLine = true
        minimumHeight = px(profile.touchTarget); isSaveEnabled = false
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO; setTextColor(Palette.ink)
    }

    private fun choice(title: Int, values: List<String>, selected: Int, key: String, changed: (Int) -> Unit) {
        val fieldLabel = text(context.getString(title), 13).apply { setPadding(0, space(12), 0, space(6)) }
        body.addView(fieldLabel)
        val select = Spinner(context).apply {
            id = View.generateViewId(); fieldLabel.labelFor = id
            tag = key; minimumHeight = px(profile.touchTarget)
            isSaveEnabled = false
            adapter = object : ArrayAdapter<String>(context, android.R.layout.simple_spinner_dropdown_item, values) {
                private fun styled(view: View): View = view.apply {
                    (this as? TextView)?.let { label ->
                        SettingsLayout.choiceItem(label, profile)
                        label.textSize = profile.font(14); label.setTextColor(Palette.ink)
                        label.minHeight = px(profile.touchTarget); label.isSingleLine = false
                        label.maxLines = Int.MAX_VALUE; label.ellipsize = null; label.letterSpacing = 0f
                        label.setPadding(space(12), space(8), space(12), space(8))
                    }
                }
                override fun getView(position: Int, convertView: View?, parent: ViewGroup): View = styled(super.getView(position, convertView, parent))
                override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View = styled(super.getDropDownView(position, convertView, parent))
            }
            setSelection(selected, false)
        }
        select.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            private var current = selected
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                (view as? TextView)?.textSize = profile.font(14)
                if (position != current && canRequest()) { current = position; changed(position) }
            }
            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }
        controls.add(select to { true }); body.addView(select, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
    }

    private fun command(title: Int, glyph: Int?, key: String, enabled: () -> Boolean = { true },
                        localNavigation: Boolean = false,
                        role: UiSemantics.CommandRole = UiSemantics.CommandRole.SECONDARY, action: () -> Unit) {
        val button = Button(context).apply {
            setText(title); tag = key
            contentDescription = context.getString(title); tooltipText = contentDescription
            SettingsLayout.command(this, profile, glyph, role)
            if (role == UiSemantics.CommandRole.PRIMARY) {
                val states = arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf())
                backgroundTintList = ColorStateList(states, intArrayOf(UiSemantics.Tone.NEUTRAL.surface, Palette.accent))
                val ink = ColorStateList(states, intArrayOf(Palette.muted, Color.WHITE))
                setTextColor(ink); compoundDrawableTintList = ink
            }
            setOnClickListener { if (!released && (localNavigation || canRequest()) && enabled()) runAction(action) }
        }
        if (!localNavigation) controls.add(button to enabled)
        body.addView(button, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = space(8) })
    }

    private fun icon(title: Int, glyph: Int, key: String, action: () -> Unit): ImageButton = ImageButton(context).apply {
        tag = key; contentDescription = context.getString(title); tooltipText = contentDescription
        setImageResource(glyph); imageTintList = ColorStateList.valueOf(Palette.accent); background = null
        SettingsLayout.icon(this, profile)
        layoutParams = LayoutParams(px(profile.touchTarget), px(profile.touchTarget))
        setOnClickListener { if (canRequest()) runAction(action) }; controls.add(this to { true })
    }

    private fun pagination(page: Int, hasPrevious: Boolean, hasNext: Boolean, key: String, previous: () -> Unit, next: () -> Unit) {
        val row = SettingsActionRow(context, profile).apply { gravity = Gravity.CENTER; setPadding(0, space(12), 0, 0) }
        val before = icon(R.string.ui_workbench_previous, R.drawable.ic_ui_arrow_left, "workbench:$key:previous") { if (hasPrevious) previous() }
        controls.removeAt(controls.lastIndex); controls.add(before to { hasPrevious }); row.addView(before)
        row.addView(text(context.getString(R.string.ui_workbench_page_number, page), 14).apply { gravity = Gravity.CENTER }, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        val after = icon(R.string.ui_workbench_next, R.drawable.ic_ui_chevron_right, "workbench:$key:next") { if (hasNext) next() }
        controls.removeAt(controls.lastIndex); controls.add(after to { hasNext }); row.addView(after)
        body.addView(row)
    }

    private fun confirm(title: Int, action: () -> Unit) {
        confirmMessage(context.getString(title), action)
    }

    private fun confirmMessage(message: String, action: () -> Unit) {
        val dialog = AlertDialog.Builder(context).setMessage(message).setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(android.R.string.ok) { _, _ -> if (canRequest()) runAction(action) }.create()
        activeDialog?.dismiss(); activeDialog = dialog
        dialog.setOnDismissListener { if (activeDialog === dialog) activeDialog = null }
        dialog.show()
    }

    private fun showError(code: String, rejected: Boolean = false) {
        noticeText = readableError(code, rejected); noticeError = true; updateChrome()
    }
    private fun runAction(action: () -> Unit) {
        try { action() } catch (_: Exception) { showError("workbench.ui.invalid_response"); updateControls() }
    }
    private fun readableError(code: String, rejected: Boolean = false): String = context.getString(WorkbenchModelOptions.errorResource(code)
        ?: SearchSettingsDialog.errorResource(code) ?: when {
        code == "mobile.channels.revision_conflict" -> R.string.ui_workbench_model_catalog_changed
        code.contains("revision_conflict") -> R.string.ui_workbench_revision_conflict
        rejected && code == "mobile.workbench.local_view_read_only" -> R.string.ui_workbench_read_only_write
        code == "mobile.workbench.settings_uninitialized" -> R.string.ui_workbench_settings_uninitialized
        code == "workbench.ui.invalid_compression" -> R.string.ui_workbench_invalid_compression
        code == "workbench.ui.invalid_reasoning" -> R.string.ui_workbench_invalid_reasoning
        code == "workbench.ui.no_changes" -> R.string.ui_workbench_no_changes
        code == "workbench.ui.invalid_capture_window" -> R.string.ui_workbench_capture_invalid_window
        code == "control_task_not_found" || code == "task_not_found" -> R.string.ui_workbench_task_not_found
        rejected -> R.string.ui_workbench_request_rejected
        else -> R.string.ui_workbench_operation_error
    })

    private fun taskState(task: JSONObject): String {
        val value = if (task.getString("lifecycle_state") == "terminal") task.getString("terminal_disposition") else task.getString("lifecycle_state")
        return context.getString(when (value) {
            "queued" -> R.string.ui_workbench_state_queued; "active" -> R.string.ui_workbench_state_active
            "waiting_for_beichen" -> R.string.ui_workbench_state_waiting; "cancelling" -> R.string.ui_workbench_state_cancelling
            "finalizing" -> R.string.ui_workbench_state_finalizing; "completed" -> R.string.ui_workbench_state_completed
            "failed" -> R.string.ui_workbench_state_failed; "blocked" -> R.string.ui_workbench_state_blocked
            "cancelled" -> R.string.ui_workbench_state_cancelled
            else -> R.string.ui_workbench_state_unconfirmed
        })
    }

    private fun taskStateView(task: JSONObject): TextView {
        val state = if (task.getString("lifecycle_state") == "terminal") task.getString("terminal_disposition")
            else task.getString("lifecycle_state")
        val tone = when (state) {
            "completed" -> UiSemantics.Tone.SUCCESS
            "failed" -> UiSemantics.Tone.ERROR
            "waiting_for_beichen", "blocked" -> UiSemantics.Tone.ATTENTION
            "active", "queued", "cancelling", "finalizing" -> UiSemantics.Tone.INFO
            else -> UiSemantics.Tone.NEUTRAL
        }
        return UiSemantics.status(text("", 13), profile, taskState(task), tone)
    }

    private fun origin(value: String) = when (value) {
        "beichen" -> context.getString(R.string.ui_workbench_origin_beichen)
        "component" -> context.getString(R.string.ui_workbench_origin_component)
        "workbench_user" -> context.getString(R.string.ui_workbench_origin_user)
        else -> context.getString(R.string.ui_workbench_origin_unknown)
    }

    private fun deliveryState(value: String) = context.getString(when (value) {
        "pending" -> R.string.ui_workbench_delivery_pending
        "accepted" -> R.string.ui_workbench_delivery_accepted
        else -> R.string.ui_workbench_delivery_dropped
    })

    private fun vector(value: JSONObject): String = value.keys().asSequence().map { key -> "$key: ${value.get(key)}" }.joinToString("\n")
    private fun date(value: Long) = DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT).format(Date(value))
    private fun divider() { body.addView(View(context).apply { setBackgroundColor(Palette.divider) }, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, px(1)).apply { topMargin = space(12); bottomMargin = space(12) }) }
    private fun text(value: String, size: Int, bold: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, if (size == 14) 16 else size)
        setTextColor(if (size < 14) Palette.muted else Palette.ink)
        if (bold) setTypeface(typeface, Typeface.BOLD)
    }
    private fun px(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun space(value: Int) = px(profile.spacing(value))
}
