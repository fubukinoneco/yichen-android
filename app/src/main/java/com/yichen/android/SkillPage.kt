package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.TextUtils
import android.text.TextWatcher
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import org.json.JSONObject

/** One catalog, with distinct Tool, MCP and Skill owners. No model requests originate here. */
internal class SkillPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
) : LinearLayout(context), SettingsPageHeaderProvider {
    private enum class Tree(val key: String, val title: Int, val hint: Int, val searchTag: String) {
        TOOLS("tools", R.string.skill_tools, R.string.skill_search_tools, "skill:search:tools"),
        MCP("mcp", R.string.skill_mcp, R.string.skill_search_mcp, "skill:search:mcp"),
        SKILLS("skills", R.string.ui_skill_title, R.string.skill_search_skills, "skill:search"),
    }

    private data class Tab(val view: LinearLayout, val title: TextView, val count: TextView)

    private var scope: String? = null
    private var generation = 0L
    private var detailGeneration = 0L
    private var catalog: SkillProjection? = null
    private var detailDialog: AlertDialog? = null
    private var credentialDialog: AlertDialog? = null
    private var writing: JSONObject? = null
    private var activeTree = Tree.TOOLS
    private var presentationVisible = false
    private var initialized = false
    private val rowBackground = TypedValue().let {
        if (context.theme.resolveAttribute(android.R.attr.selectableItemBackground, it, true)) it.resourceId else 0
    }
    private val status = label(R.string.ui_sequence_disconnected, true).apply {
        accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
    }
    private val panes = mapOf(Tree.TOOLS to ToolsPane(), Tree.MCP to McpPane(), Tree.SKILLS to SkillsPane())
    private val tabs = Tree.entries.associateWith(::createTab)
    private val navigation = LinearLayout(context).apply {
        tag = "skill:tabs"
        gravity = Gravity.CENTER_VERTICAL
        background = rounded(Palette.neutralSoft)
        setPadding(gap(4), gap(4), gap(4), gap(4))
        visibility = GONE
        tabs.values.forEach { addView(it.view, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)) }
    }
    private val body = vertical().apply {
        visibility = GONE
        addView(navigation, wide().apply { bottomMargin = gap(12) })
        panes.values.forEach { addView(it.view) }
    }
    private val refresh = icon(R.drawable.ic_ui_refresh, R.string.ui_sequence_refresh).apply {
        tag = "skill:refresh"
        isEnabled = false
        setOnClickListener { read() }
    }

    init {
        orientation = VERTICAL
        tag = "skill:page"
        addView(status)
        addView(body)
        initialized = true
    }

    override fun takeHeaderRefresh(): View = refresh
    private fun live() = scope != null && scope == currentScope()

    private fun createTab(tree: Tree): Tab {
        val title = label(tree.title).apply {
            SettingsLayout.text(this, profile, 14)
            setTypeface(typeface, Typeface.BOLD)
            setSingleLine(true)
        }
        val count = badge("", UiSemantics.Tone.NEUTRAL).apply {
            gravity = Gravity.CENTER
            setSingleLine(true)
            minimumWidth = dp(20)
        }
        val view = LinearLayout(context).apply {
            tag = "skill:branch:${tree.key}"
            gravity = Gravity.CENTER
            minimumHeight = dp(profile.touchTarget)
            minimumWidth = dp(profile.touchTarget)
            isFocusable = true
            isScreenReaderFocusable = true
            isEnabled = false
            addView(title)
            addView(count, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginStart = gap(4) })
            setOnClickListener { select(tree) }
        }
        return Tab(view, title, count)
    }

    private fun updateTabs(source: SkillProjection) {
        for ((tree, tab) in tabs) {
            val count = when (tree) {
                Tree.TOOLS -> source.tools.tools.size
                Tree.MCP -> source.mcps.size
                Tree.SKILLS -> source.skills.size
            }
            val selected = tree == activeTree
            val tone = if (selected) UiSemantics.Tone.SUCCESS else UiSemantics.Tone.NEUTRAL
            tab.view.isSelected = selected
            tab.view.isEnabled = true
            tab.view.background = ripple(if (selected) Palette.surface else Palette.neutralSoft)
            tab.view.setPaddingRelative(gap(8), 0, gap(8), 0)
            tab.view.contentDescription = context.getString(R.string.skill_tab_count, context.getString(tree.title), count)
            tab.title.setTextColor(if (selected) Palette.accent else Palette.ink)
            tab.count.text = context.getString(R.string.skill_count, count)
            tab.count.setTextColor(tone.ink)
            tab.count.background = rounded(if (selected) tone.surface else Palette.surface, radius = 24)
        }
        navigation.visibility = VISIBLE
    }

    private fun select(tree: Tree) {
        val source = catalog ?: return
        if (tree == activeTree || !live() || writing != null) return
        panes.getValue(activeTree).hide()
        activeTree = tree
        updateTabs(source)
        panes.getValue(tree).show()
        scrollParent()?.scrollTo(0, 0)
    }

    fun project(value: String?) {
        if (scope == value) return
        release()
        scope = value
        if (live()) read()
    }

    private fun read() {
        if (!live() || writing != null) return
        val source = scope
        val ticket = ++generation
        detailDialog?.dismiss()
        refresh.isEnabled = false
        tabs.values.forEach { it.view.isEnabled = false }
        catalog = null
        panes.values.forEach { it.unbind() }
        body.visibility = GONE
        status.visibility = VISIBLE
        status.setText(R.string.ui_sequence_loading)
        invoke("snapshot", JSONObject()) { result, error ->
            if (generation != ticket || scope != source || !live()) return@invoke
            val projection = if (result != null && error == null) {
                runCatching { SkillProjection.parse(result) }.getOrNull()
            } else null
            catalog = projection
            refresh.isEnabled = true
            if (projection == null) status.setText(R.string.ui_sequence_error)
            else {
                panes.values.forEach { it.bind(projection) }
                updateTabs(projection)
                status.visibility = GONE
                body.visibility = VISIBLE
                panes.getValue(activeTree).show()
            }
        }
    }

    /** Shared search and disclosure mechanics; each pane supplies its own content. */
    private abstract inner class CatalogPane(private val tree: Tree) {
        private var dirty = true
        private val expanded = mutableSetOf<String>()
        private val collapsedMatches = mutableSetOf<String>()
        private val limits = mutableMapOf<String, Int>()
        private val renderSearch = Runnable { renderResults() }
        private val search = EditText(context).apply {
            tag = tree.searchTag
            hint = context.getString(tree.hint)
            setSingleLine(true)
            isSaveEnabled = false
            setTextColor(Palette.ink)
            setHintTextColor(Palette.muted)
            background = null
            val searchGlyph = context.getDrawable(R.drawable.ic_ui_search)?.mutate()?.apply {
                val edge = dp(profile.settingsGlyph)
                setBounds(0, 0, edge, edge)
                setTint(Palette.muted)
            }
            setCompoundDrawablesRelative(searchGlyph, null, null, null)
            compoundDrawablePadding = gap(8)
            SettingsLayout.input(this, profile)
            isEnabled = false
        }
        private val clearSearch = icon(R.drawable.ic_ui_x, R.string.sequence_projection_clear).apply {
            tag = "skill:clear:${tree.key}"
            contentDescription = context.getString(R.string.skill_clear_search, context.getString(tree.title))
            tooltipText = contentDescription
            visibility = INVISIBLE
            setOnClickListener { if (live()) search.setText("") }
        }
        protected val results = vertical()
        protected val lead = vertical()
        val view = vertical().apply {
            tag = "skill:pane:${tree.key}"
            visibility = GONE
            addView(LinearLayout(context).apply {
                gravity = Gravity.CENTER_VERTICAL
                background = SettingsLayout.fieldBackground(context, profile)
                addView(search, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
                addView(clearSearch, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
            }, wide().apply { bottomMargin = gap(12) })
            addView(lead)
            addView(results)
        }

        init {
            search.addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                    clearSearch.visibility = if (s.isNullOrEmpty()) INVISIBLE else VISIBLE
                    if (!live()) return
                    limits.clear()
                    collapsedMatches.clear()
                    dirty = true
                    cancelSearch()
                    if (tree == activeTree && presentationVisible) this@SkillPage.postDelayed(renderSearch, 160L)
                }
                override fun afterTextChanged(s: Editable?) = Unit
            })
        }

        open fun bind(projection: SkillProjection) { search.isEnabled = true }

        fun unbind() {
            cancelSearch()
            search.isEnabled = false
            results.removeAllViews()
            dirty = true
        }

        fun reset() {
            unbind()
            expanded.clear()
            collapsedMatches.clear()
            limits.clear()
            hide()
            search.setText("")
        }

        fun hide() {
            cancelSearch()
            if (search.hasFocus()) {
                context.getSystemService(InputMethodManager::class.java)?.hideSoftInputFromWindow(search.windowToken, 0)
                search.clearFocus()
            }
            view.visibility = GONE
        }

        fun show() {
            view.visibility = VISIBLE
            renderResults()
        }

        fun cancelSearch() { this@SkillPage.removeCallbacks(renderSearch) }

        fun renderResults() {
            val source = catalog ?: return
            if (!dirty || tree != activeTree || !presentationVisible || !live()) return
            cancelSearch()
            dirty = false
            results.removeAllViews()
            render(source, SkillProjection.normalizeQuery(search.text.toString()))
        }

        protected abstract fun render(source: SkillProjection, query: String)

        protected fun branch(key: String, query: String, header: (Boolean, () -> Unit) -> View, append: () -> Unit) {
            val expandedHere = if (query.isEmpty()) key in expanded else key !in collapsedMatches
            results.addView(header(expandedHere) {
                val set = if (query.isEmpty()) expanded else collapsedMatches
                if (!set.add(key)) set.remove(key)
                updateResults()
            }.apply {
                tag = "skill:branch:${tree.key}:$key"
                stateDescription = expansionLabel(expandedHere)
                isAccessibilityHeading = true
            })
            if (expandedHere) append()
        }

        protected fun <T> batch(items: List<T>, key: String, depth: Int, append: (T) -> Unit) {
            val batch = SequenceProjection.batch(items, limits[key] ?: SequenceProjection.BATCH_SIZE)
            batch.values.forEach(append)
            if (batch.remaining > 0) results.addView(row(context.getString(R.string.sequence_projection_more, batch.remaining),
                "", R.drawable.ic_ui_chevron_down, depth) {
                limits[key] = batch.values.size + SequenceProjection.BATCH_SIZE
                updateResults()
            })
        }

        private fun updateResults() = preserveScroll { dirty = true; renderResults() }

        protected fun empty(query: String) {
            results.addView(label(if (query.isEmpty()) R.string.skill_tree_empty else R.string.sequence_projection_no_matches, true)
                .apply { tag = "skill:empty:${tree.key}" })
        }
    }

    private inner class ToolsPane : CatalogPane(Tree.TOOLS) {
        private val overview = badge("", UiSemantics.Tone.INFO).apply { tag = "skill:tools-summary" }

        init {
            lead.addView(overview, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply {
                bottomMargin = gap(8)
            })
        }

        override fun bind(projection: SkillProjection) {
            super.bind(projection)
            overview.text = context.getString(R.string.skill_tools_overview, projection.tools.tools.size, projection.tools.packages.size)
        }

        override fun render(source: SkillProjection, query: String) {
            val selection = source.tools.select(query)
            if (selection.toolCount == 0 && selection.packageCount == 0) empty(query)
            batch(selection.roots(), "packages", 0) { id -> toolBranch(source, selection, id, 0) }
            val unassigned = selection.unassigned()
            if (unassigned.isNotEmpty()) {
                packageBranch("unassigned", context.getString(R.string.sequence_projection_unassigned), unassigned.size, query, 0) {
                    batch(unassigned, "unassigned", 1) { tool -> appendTool(source, tool, 1) }
                }
            }
        }

        private fun toolBranch(source: SkillProjection, selection: SequenceProjection.Selection, id: String, depth: Int): Unit {
            val item = source.tools.packages.getValue(id)
            val key = "package:$id"
            packageBranch(key, item.title, selection.toolCount(id), selection.query, depth) {
                if (item.description.isNotBlank()) results.addView(label(item.description, true).apply {
                    setPaddingRelative(gap(12) * (depth + 1).coerceAtMost(3), gap(3), gap(8), gap(3))
                })
                batch(selection.entries(id), key, depth + 1) { entry ->
                    when (entry) {
                        is SequenceProjection.Entry.PackageEntry -> toolBranch(source, selection, entry.value.id, depth + 1)
                        is SequenceProjection.Entry.ToolEntry -> appendTool(source, entry.value, depth + 1)
                    }
                }
            }
        }

        private fun packageBranch(key: String, title: String, count: Int, query: String, depth: Int, append: () -> Unit) =
            branch(key, query, header = { open, action ->
                catalogRow(title, R.drawable.ic_ui_folder, disclosureIcon(open), depth, action) {
                    addView(label(toolCount(count), true))
                }
            }, append = append)

        private fun appendTool(source: SkillProjection, tool: SequenceProjection.Tool, depth: Int) {
            val view = catalogRow(tool.title, R.drawable.ic_ui_layers, R.drawable.ic_ui_chevron_right,
                action = { showTool(source, tool) }) {
                addPreview(tool.description)
                addBadgeLine(toolBadge(source, tool))
            }.apply { tag = "skill:tool:${tool.id}" }
            results.addView(view.card(), cardParams(depth))
        }
    }

    private inner class McpPane : CatalogPane(Tree.MCP) {
        init {
            lead.addView(catalogRow(context.getString(R.string.sequence_managed_title), R.drawable.ic_ui_settings,
                R.drawable.ic_ui_chevron_right, action = ::showConnections).apply { tag = "skill:connections-open" })
        }

        override fun render(source: SkillProjection, query: String) {
            if (source.mcps.isEmpty()) {
                results.addView(vertical().apply {
                    tag = "skill:empty:mcp"
                    background = rounded(Palette.blueSoft)
                    setPadding(gap(16), gap(16), gap(16), gap(16))
                    addView(glyph(R.drawable.ic_ui_network, NavigationCategory.KNOWLEDGE.ink),
                        LayoutParams(dp(profile.headingIcon), dp(profile.headingIcon)))
                    addView(label(R.string.skill_mcp_empty_title).apply { setTypeface(typeface, Typeface.BOLD) })
                    addView(label(R.string.skill_mcp_empty_detail, true))
                }, wide().apply { topMargin = gap(8) })
                return
            }
            val matches = source.mcpMatches(query)
            if (matches.isEmpty()) empty(query)
            batch(matches, "services", 0) { match ->
                val service = match.service
                val key = "service:${service.id}"
                branch(key, query, header = { open, action ->
                    catalogRow(service.title, R.drawable.ic_ui_network, disclosureIcon(open), action = action) {
                        addView(label(toolCount(service.tools.size), true))
                        addBadgeLine(
                            badge(R.string.skill_mcp_source, UiSemantics.Tone.INFO),
                            badge(if (service.configured) R.string.skill_mcp_unverified else R.string.sequence_managed_disabled,
                                if (service.configured) UiSemantics.Tone.ATTENTION else UiSemantics.Tone.NEUTRAL),
                        )
                    }.card().apply { layoutParams = cardParams() }
                }) {
                    results.addView(catalogRow(context.getString(R.string.skill_mcp_service_detail), R.drawable.ic_ui_info,
                        R.drawable.ic_ui_chevron_right, 1, action = { showMcp(service) }))
                    batch(match.tools, key, 1) { tool ->
                        results.addView(catalogRow(tool.title, R.drawable.ic_ui_layers, R.drawable.ic_ui_chevron_right,
                            1, action = { showMcpTool(service, tool) }) { addPreview(tool.description) }.apply {
                            tag = "skill:mcp-tool:${service.id}:${tool.id}"
                        })
                    }
                }
            }
        }
    }

    private inner class SkillsPane : CatalogPane(Tree.SKILLS) {
        init {
            lead.addView(catalogRow(context.getString(R.string.skill_management), R.drawable.ic_ui_clock,
                R.drawable.ic_ui_chevron_right, action = ::showManagement).card().apply {
                tag = "skill:management-open"
            }, cardParams())
        }

        override fun render(source: SkillProjection, query: String) {
            var hasMatches = false
            for ((kind, all) in source.skillsBySource) {
                val title = sourceLabel(kind)
                val entries = if (query in SkillProjection.normalizeQuery(title)) all else all.filter { it.matches(query) }
                if (query.isNotEmpty() && entries.isEmpty()) continue
                hasMatches = true
                val key = "source:$kind"
                val sourceIcon = when (kind) {
                    "official" -> R.drawable.ic_ui_shield
                    "user" -> R.drawable.ic_ui_pencil
                    else -> R.drawable.ic_ui_network
                }
                branch(key, query, header = { open, action ->
                    catalogRow(title, sourceIcon, disclosureIcon(open), action = action) {
                        addView(label(itemCount(entries.size), true))
                    }.apply {
                        background = ripple(Palette.neutralSoft)
                        setPaddingRelative(gap(10), gap(6), gap(10), gap(6))
                        layoutParams = wide().apply { topMargin = gap(8) }
                    }
                }) {
                    if (entries.isEmpty()) results.addView(label(R.string.skill_tree_empty, true))
                    batch(entries, key, 1) { skill ->
                        results.addView(catalogRow(skill.title, R.drawable.ic_ui_file_text, R.drawable.ic_ui_chevron_right,
                            1, action = { showSkill(source, skill) }) {
                            addPreview(skill.description)
                            val badges = mutableListOf<TextView>()
                            if (kind == "official") badges.add(badge(R.string.skill_official_badge, UiSemantics.Tone.INFO))
                            else {
                                val state = skill.value.getString("state")
                                badges.add(badge(stateLabel(state), when (state) {
                                    "enabled" -> UiSemantics.Tone.SUCCESS
                                    "unavailable" -> UiSemantics.Tone.ATTENTION
                                    else -> UiSemantics.Tone.NEUTRAL
                                }))
                            }
                            if (source.hasFlow(skill)) badges.add(badge(R.string.skill_flow_badge, UiSemantics.Tone.INFO, R.drawable.ic_ui_network))
                            addBadgeLine(*badges.toTypedArray())
                        }.apply {
                            tag = "skill:entry:${skill.id}"
                        })
                    }
                }
            }
            if (!hasMatches) empty(query)
        }
    }

    private fun showTool(source: SkillProjection, tool: SequenceProjection.Tool) {
        readDetail(tool.title, "tool.definition", source.tools.toolDefinitionRequest(tool)) { host, result ->
            val definition = source.tools.verifiedToolDefinition(tool, result)
            if (tool.description.isNotBlank()) host.addView(label(tool.description))
            host.addBadgeLine(toolBadge(source, tool))
            fields(host, definition, "input_schema", "output_schema")
            val metadata = JSONObject()
            listOf("capability_id", "llm_name", "access_profile", "side_effect", "enabled", "allowed_control_modes")
                .filter(definition::has).forEach { metadata.put(it, definition.get(it)) }
            ReadableDetails.field(host, profile, context.getString(R.string.skill_tool_metadata), metadata)
        }
    }

    private fun showMcp(service: SkillProjection.McpService) {
        val host = vertical()
        openDialog(service.title, host)
        host.addView(label(mcpState(service), true))
        fields(host, service.value, "mcp_id", "description", "tools")
    }

    private fun showMcpTool(service: SkillProjection.McpService, tool: SkillProjection.Entry) {
        val host = vertical()
        openDialog(tool.title, host)
        host.addView(label(joined(service.title, mcpState(service)), true))
        fields(host, service.value, "mcp_id")
        fields(host, tool.value, "tool_ref", "description")
    }

    private fun showSkill(projection: SkillProjection, skill: SkillProjection.Entry) {
        readDetail(skill.title, "skill.definition", projection.skillDefinitionRequest(skill)) { host, response ->
            val result = projection.verifySkillDefinition(skill, response)
            host.addView(label(result.optString("description")))
            host.addView(label(joined(sourceLabel(result.getString("source")), stateLabel(result.optString("state"))), true))
            fields(host, result, "skill_id", "version", "input_schema", "output_schema", "files")
            result.optString("body").takeIf { it.isNotBlank() }?.let {
                ReadableDetails.field(host, profile, "SKILL.md", it)
            }
            result.optJSONObject("definition")?.let {
                fields(host, it, "when_to_use", "when_not_to_use", "entry_node", "output_contract",
                    "frontend_fields", "nodes", "bindings")
            }
            result.optJSONObject("lifecycle")?.takeIf { it.optBoolean("manageable") }?.let { lifecycle(host, it) }
        }
    }

    private fun showManagement() {
        openDialog(context.getString(R.string.skill_management),
            SkillManagementPanel(context, profile, currentScope, invoke))
    }

    private fun showConnections() {
        val page = SequenceManagedConnectionsPage(context, profile, invoke, currentScope)
        openDialog(context.getString(R.string.sequence_managed_title), page)
        page.project(scope)
    }

    private fun readDetail(title: String, operation: String, payload: JSONObject,
        render: (LinearLayout, JSONObject) -> Unit) {
        val source = scope ?: return
        val host = vertical()
        val dialog = openDialog(title, host)
        val ticket = detailGeneration
        fun request() {
            if (detailGeneration != ticket || scope != source || !live() || !dialog.isShowing) return
            host.removeAllViews()
            host.addView(label(R.string.ui_sequence_loading, true))
            invoke(operation, payload) { result, error ->
                if (detailGeneration != ticket || scope != source || !live() || !dialog.isShowing) return@invoke
                host.removeAllViews()
                if (result == null || error != null || result.has("_host_error") || runCatching { render(host, result) }.isFailure) {
                    host.removeAllViews()
                    host.addView(label(R.string.ui_sequence_error, true))
                    host.addView(row(context.getString(R.string.sequence_projection_definition_retry), "",
                        R.drawable.ic_ui_refresh) { request() })
                }
            }
        }
        request()
    }

    private fun lifecycle(host: LinearLayout, head: JSONObject) {
        val current = head.getString("state")
        val state = label(stateLabel(current), true).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        val on = Switch(context).apply {
            SettingsLayout.text(this, profile, 14)
            setText(if (current == "removed") R.string.sequence_management_restore else R.string.sequence_managed_enabled)
            isChecked = current == "enabled"
            minimumHeight = dp(profile.touchTarget)
            isEnabled = head.optBoolean("definition_available")
        }
        val remove = icon(R.drawable.ic_ui_trash, R.string.skill_remove).apply {
            isEnabled = current != "removed" && on.isEnabled
        }
        host.addView(SettingsActionRow(context, profile).apply {
            addView(on, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(remove, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        })
        host.addView(state)
        on.setOnClickListener {
            val enabled = on.isChecked
            on.isChecked = current == "enabled"
            confirmLifecycle(head, enabled, state, listOf(on, remove))
        }
        remove.setOnClickListener { confirmLifecycle(head, null, state, listOf(on, remove)) }
    }

    private fun confirmLifecycle(head: JSONObject, enabled: Boolean?, notice: TextView, controls: List<View>) {
        if (!live() || credentialDialog != null || writing != null) return
        val source = scope
        val pageTicket = generation
        val ticket = detailGeneration
        val operation = if (enabled == null) "management.remove" else "management.set_enabled"
        val title = when (enabled) {
            null -> R.string.skill_remove
            true -> R.string.skill_enable
            false -> R.string.skill_disable
        }
        val password = EditText(context).apply {
            SettingsLayout.input(this, profile)
            hint = context.getString(R.string.ui_identity_password)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            filters = arrayOf(InputFilter.LengthFilter(1024))
            isSingleLine = true
            isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        }
        val form = vertical().apply {
            setPadding(gap(16), gap(8), gap(16), gap(8))
            addView(label(head.getString("display_name")))
            addView(label(if (enabled == null) R.string.sequence_management_remove_confirmation
                else R.string.sequence_management_change_confirmation, true))
            addView(password)
        }
        val dialog = AlertDialog.Builder(context).setTitle(title)
            .setView(SettingsLayout.dialogContent(context, form))
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton(android.R.string.ok, null).create()
        credentialDialog = dialog
        dialog.setOnDismissListener {
            password.text.clear()
            if (credentialDialog === dialog) credentialDialog = null
        }
        dialog.show()
        SettingsLayout.dialog(dialog, profile,
            if (enabled == null) UiSemantics.CommandRole.DANGER else UiSemantics.CommandRole.PRIMARY)
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            if (!live() || scope != source || detailGeneration != ticket) { dialog.dismiss(); return@setOnClickListener }
            if (password.text.isEmpty()) {
                password.error = context.getString(R.string.ui_identity_fields_required)
                return@setOnClickListener
            }
            val request = JSONObject().put("skill_id", head.getString("skill_id"))
                .put("expected_revision", head.getLong("revision")).put("password", password.text.toString())
            if (enabled != null) request.put("enabled", enabled)
            val wasEnabled = controls.map { it.isEnabled }
            writing = request
            dialog.dismiss()
            controls.forEach { it.isEnabled = false }
            notice.setText(R.string.sequence_management_committing)
            invoke(operation, request) { result, error ->
                request.remove("password")
                if (writing === request) writing = null
                if (!live() || scope != source || generation != pageTicket) return@invoke
                val state = when (enabled) { null -> "removed"; true -> "enabled"; false -> "disabled" }
                val confirmed = error == null && result != null && runCatching {
                    result.getString("skill_id") == head.getString("skill_id") &&
                        result.getString("version") == head.getString("version") &&
                        result.getString("definition_hash") == head.getString("definition_hash") &&
                        result.getString("state") == state && result.getLong("revision") == head.getLong("revision") + 1 &&
                        result.getBoolean("history_preserved") && result.getString("inflight_policy") == "continue_frozen" &&
                        result.getBoolean("new_calls_allowed") == (state == "enabled")
                }.getOrDefault(false)
                if (confirmed) read()
                else if (detailGeneration == ticket) {
                    val receipt = result?.optJSONObject("_host_error")
                    val code = receipt?.optString("code").orEmpty().ifBlank { error.orEmpty() }
                    val rejectedBeforeWrite = receipt?.opt("outcome_unknown") == false && when (code) {
                        "mobile.sequence.management_authorization_failed",
                        "mobile.sequence.management_core_administrator_required",
                        "mobile.sequence.management_permission_denied" -> true
                        else -> false
                    }
                    notice.setText(when {
                        receipt?.optBoolean("outcome_unknown") == true || result == null || code.isBlank() ->
                            R.string.sequence_management_commit_unknown
                        "revision_conflict" in code -> R.string.sequence_management_revision_conflict
                        rejectedBeforeWrite -> R.string.skill_lifecycle_authorization_failed
                        else -> R.string.sequence_management_change_failed
                    })
                    if (rejectedBeforeWrite) controls.forEachIndexed { index, control ->
                        control.isEnabled = wasEnabled[index]
                    }
                }
            }
        }
    }

    private fun openDialog(title: String, host: LinearLayout): AlertDialog {
        detailDialog?.dismiss()
        detailGeneration++
        host.setPadding(gap(16), gap(8), gap(16), gap(12))
        return AlertDialog.Builder(context).setTitle(title).setView(SettingsLayout.dialogContent(context, host))
            .setPositiveButton(android.R.string.ok, null).create().also { dialog ->
                detailDialog = dialog
                dialog.setOnDismissListener {
                    if (detailDialog === dialog) {
                        detailGeneration++
                        credentialDialog?.dismiss()
                        detailDialog = null
                    }
                }
                dialog.show()
                SettingsLayout.dialog(dialog, profile)
            }
    }

    private fun scrollParent(): ScrollView? {
        var ancestor = parent
        while (ancestor != null && ancestor !is ScrollView) ancestor = ancestor.parent
        return ancestor as? ScrollView
    }

    private fun preserveScroll(action: () -> Unit) {
        val scroll = scrollParent()
        val offset = scroll?.scrollY ?: 0
        val ticket = generation
        val tree = activeTree
        action()
        scroll?.post {
            if (ticket == generation && tree == activeTree && live() && isAttachedToWindow) scroll.scrollTo(0, offset)
        }
    }

    private fun itemCount(count: Int) = context.getString(R.string.sequence_projection_tool_count, count)
    private fun toolCount(count: Int) = context.getString(R.string.skill_tool_count, count)
    private fun toolBadge(source: SkillProjection, tool: SequenceProjection.Tool): TextView =
        if (source.isDirectTool(tool)) badge(R.string.skill_tool_direct, UiSemantics.Tone.INFO)
        else badge(R.string.skill_tool_on_demand, UiSemantics.Tone.NEUTRAL)
    private fun disclosureIcon(open: Boolean) = if (open) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right
    private fun expansionLabel(open: Boolean) = context.getString(if (open) R.string.ui_detail_expanded else R.string.ui_detail_collapsed)
    private fun joined(first: String, second: String) = if (first.isBlank()) second else if (second.isBlank()) first
        else context.getString(R.string.sequence_projection_node_title, first, second)

    private fun mcpState(service: SkillProjection.McpService) = context.getString(
        if (service.configured) R.string.sequence_managed_not_probed else R.string.sequence_managed_disabled)

    private fun sourceLabel(source: String) = context.getString(when (source) {
        "official" -> R.string.skill_source_official
        "managed" -> R.string.skill_source_managed
        else -> R.string.skill_source_user
    })

    private fun stateLabel(state: String) = when (state) {
        "enabled" -> context.getString(R.string.sequence_management_enabled)
        "disabled" -> context.getString(R.string.sequence_management_disabled)
        "removed" -> context.getString(R.string.sequence_management_removed)
        "unavailable" -> context.getString(R.string.sequence_management_catalog_unready)
        else -> state
    }

    private fun fields(parent: LinearLayout, objectValue: JSONObject, vararg keys: String) {
        keys.filter(objectValue::has).forEach { key ->
            val title = when (key) {
                "skill_id", "capability_id", "tool_ref" -> context.getString(R.string.sequence_projection_identifier)
                "mcp_id" -> context.getString(R.string.sequence_managed_id)
                "input_schema" -> context.getString(R.string.sequence_projection_input_schema)
                "output_schema" -> context.getString(R.string.sequence_projection_output_schema)
                "nodes" -> context.getString(R.string.sequence_management_nodes)
                "bindings" -> context.getString(R.string.sequence_management_bindings)
                "tools" -> context.getString(R.string.skill_tools)
                else -> ReadableDetails.title(context, key)
            }
            ReadableDetails.field(parent, profile, title, objectValue.get(key))
        }
    }

    private fun row(title: String, summary: String, drawable: Int, depth: Int = 0, action: () -> Unit) =
        rowChrome(depth, action).apply {
            addView(glyph(drawable, Palette.accent), rowGlyphParams())
            addView(vertical().apply {
                addView(label(title))
                if (summary.isNotBlank()) addView(label(summary, true))
            }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        }

    private fun catalogRow(title: String, drawable: Int, trailing: Int, depth: Int = 0,
        action: () -> Unit, details: LinearLayout.() -> Unit = {}): LinearLayout = rowChrome(depth, action).apply {
        addView(glyph(drawable, NavigationCategory.KNOWLEDGE.ink), rowGlyphParams())
        addView(vertical().apply {
            addView(label(title).apply { setTypeface(typeface, Typeface.BOLD) })
            details()
        }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        addView(glyph(trailing, Palette.muted), LayoutParams(dp(profile.chevron), dp(profile.chevron)).apply { marginStart = gap(8) })
    }

    private fun LinearLayout.addPreview(description: String) {
        val preview = description.lineSequence().firstOrNull { it.isNotBlank() }?.trim() ?: return
        addView(label(preview, true).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END })
    }

    private fun LinearLayout.addBadgeLine(vararg badges: TextView) {
        addView(SettingsActionRow(context, profile).apply {
            badges.forEach { addView(it, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)) }
        }, wide())
    }

    private fun badge(id: Int, tone: UiSemantics.Tone, drawable: Int? = null) = badge(context.getString(id), tone, drawable)

    private fun badge(text: String, tone: UiSemantics.Tone, drawable: Int? = null) = label(text, true).apply {
        setTextColor(tone.ink)
        background = rounded(tone.surface, radius = 24)
        setPaddingRelative(gap(8), gap(3), gap(8), gap(3))
        if (drawable != null) {
            val icon = context.getDrawable(drawable)?.mutate()?.apply {
                val edge = dp(profile.settingsGlyph)
                setBounds(0, 0, edge, edge)
                setTint(tone.ink)
            }
            setCompoundDrawablesRelative(icon, null, null, null)
            compoundDrawablePadding = gap(4)
        }
    }

    private fun rounded(fill: Int, radius: Int = profile.corner, stroke: Boolean = false) = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = dp(radius).toFloat()
        if (stroke) setStroke(dp(1), Palette.divider)
    }

    private fun ripple(fill: Int, stroke: Boolean = false) =
        RippleDrawable(ColorStateList.valueOf(Palette.ripple), rounded(fill, stroke = stroke), null)

    private fun LinearLayout.card() = apply {
        background = ripple(Palette.surface, stroke = true)
        setPaddingRelative(gap(10), gap(8), gap(10), gap(8))
    }

    private fun wide() = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
    private fun cardParams(depth: Int = 0) = wide().apply {
        marginStart = gap(12) * depth.coerceAtMost(3)
        bottomMargin = gap(8)
    }

    private fun rowChrome(depth: Int, action: () -> Unit) = LinearLayout(context).apply {
        gravity = Gravity.CENTER_VERTICAL
        minimumHeight = dp(profile.touchTarget)
        setPaddingRelative(gap(12) * depth.coerceAtMost(3), gap(4), gap(8), gap(4))
        setBackgroundResource(rowBackground)
        isFocusable = true
        isScreenReaderFocusable = true
        setOnClickListener { if (live() && writing == null) action() }
    }

    private fun rowGlyphParams() = LayoutParams(dp(profile.toolbarGlyph), dp(profile.toolbarGlyph)).apply { marginEnd = gap(10) }

    private fun glyph(drawable: Int, color: Int) = ImageView(context).apply {
        setImageResource(drawable)
        imageTintList = ColorStateList.valueOf(color)
        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    private fun icon(drawable: Int, title: Int) = ImageButton(context).apply {
        setImageResource(drawable)
        contentDescription = context.getString(title)
        tooltipText = contentDescription
        imageTintList = ColorStateList.valueOf(Palette.accent)
        background = null
        SettingsLayout.icon(this, profile)
    }
    private fun label(id: Int, muted: Boolean = false) = label(context.getString(id), muted)
    private fun label(value: String, muted: Boolean = false) = TextView(context).apply {
        text = value
        SettingsLayout.text(this, profile, if (muted) 13 else 16)
        setTextColor(if (muted) Palette.muted else Palette.ink)
        setPadding(0, gap(3), 0, gap(3))
    }
    private fun vertical() = LinearLayout(context).apply { orientation = VERTICAL }
    private fun gap(value: Int) = dp(profile.spacing(value))
    private fun dp(value: Int) = (value * resources.displayMetrics.density + 0.5f).toInt()

    fun release() {
        generation++
        detailGeneration++
        scope = null
        credentialDialog?.dismiss()
        detailDialog?.dismiss()
        detailDialog = null
        writing?.remove("password")
        writing = null
        catalog = null
        panes.values.forEach { it.reset() }
        activeTree = Tree.TOOLS
        navigation.visibility = GONE
        tabs.values.forEach { it.view.isEnabled = false }
        body.visibility = GONE
        refresh.isEnabled = false
        status.visibility = VISIBLE
        status.setText(R.string.ui_sequence_disconnected)
    }

    override fun onVisibilityAggregated(isVisible: Boolean) {
        super.onVisibilityAggregated(isVisible)
        presentationVisible = isVisible
        if (!initialized) return
        if (isVisible) panes.getValue(activeTree).renderResults()
        else panes.values.forEach { it.cancelSearch() }
    }

    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }
}
