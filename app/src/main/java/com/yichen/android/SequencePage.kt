package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.Editable
import android.text.TextUtils
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Read-only views of the same original registry, independent of the module's lifetime. */
internal class SequencePage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
) : LinearLayout(context), SettingsPageHeaderProvider {
    private var scope: String? = null
    private var generation = 0L
    private var detailGeneration = 0L
    private var loaded = false
    private var pending = false
    private var projection: SequenceProjection? = null
    private var detailDialog: AlertDialog? = null
    private var managementPage: SequenceManagementPage? = null
    private var connectionsPage: SequenceManagedConnectionsPage? = null
    private val expanded = mutableSetOf<String>()
    private val searchCollapsed = mutableSetOf<String>()
    private val limits = mutableMapOf<String, Int>()
    private val heading = text(R.string.ui_sequence_registry, true)
    private val status = text(R.string.ui_sequence_disconnected, muted = true)
    private val search = EditText(context).apply {
        tag = "sequence:search"
        hint = context.getString(R.string.sequence_projection_search)
        SettingsLayout.input(this, profile)
        setTextColor(Palette.ink)
        setHintTextColor(Palette.muted)
        setSingleLine(true)
        setPadding(0, gap(4), 0, gap(4))
        background = null
        isEnabled = false
    }
    private val clearSearch = icon(R.drawable.ic_ui_x, R.string.sequence_projection_clear).apply {
        tag = "sequence:clear-search"
        visibility = View.GONE
        setOnClickListener { search.setText("") }
    }
    private val refresh = Button(context).apply {
        tag = "sequence:refresh"
        setText(R.string.ui_persona_refresh); SettingsLayout.command(this, profile)
        contentDescription = context.getString(R.string.ui_sequence_refresh); tooltipText = contentDescription
        setTextColor(Palette.accent); background = null
        isEnabled = false
        setOnClickListener { read() }
    }
    private val body = LinearLayout(context).apply { orientation = VERTICAL }
    private val pageHeading = horizontal().apply {
        addView(heading, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        addView(refresh, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
    }

    init {
        orientation = VERTICAL
        tag = "sequence:page"
        addView(pageHeading)
        addView(status)
        addView(leaf(context.getString(R.string.sequence_management_title), "", 0, R.drawable.ic_ui_settings).apply {
            tag = "sequence:open-management"
            setOnClickListener { showManagement() }
        })
        addView(leaf(context.getString(R.string.sequence_managed_title), "", 0, R.drawable.ic_ui_settings).apply {
            tag = "sequence:open-connections"
            setOnClickListener { showConnections() }
        })
        addView(horizontal().apply {
            setPadding(gap(8), 0, 0, 0)
            background = GradientDrawable().apply {
                setColor(Palette.neutralSoft)
                cornerRadius = dp(profile.corner).toFloat()
            }
            addView(ImageView(context).apply {
                setImageResource(R.drawable.ic_ui_search)
                imageTintList = ColorStateList.valueOf(Palette.muted)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LayoutParams(dp(profile.toolbarGlyph), dp(profile.toolbarGlyph)).apply { marginEnd = gap(8) })
            addView(search, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(clearSearch, squareParams())
        })
        addView(body)
        search.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(value: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(value: CharSequence?, start: Int, before: Int, count: Int) {
                limits.clear()
                searchCollapsed.clear()
                clearSearch.visibility = if (value.isNullOrEmpty()) View.GONE else View.VISIBLE
                render()
            }
            override fun afterTextChanged(value: Editable?) = Unit
        })
    }

    override fun takeHeaderRefresh(): View = refresh.also {
        (it.parent as? ViewGroup)?.removeView(it)
        pageHeading.visibility = GONE
    }

    fun project(value: String?) {
        if (value != scope) {
            closeDetail()
            generation++
            scope = value
            pending = false
            loaded = false
            projection = null
            expanded.clear()
            searchCollapsed.clear()
            limits.clear()
            search.setText("")
            body.removeAllViews()
            status.setText(R.string.ui_sequence_disconnected)
        }
        refresh.isEnabled = scope != null && !pending
        search.isEnabled = projection != null && scope != null
        if (scope != null && !loaded) { loaded = true; read() }
    }

    private fun read() {
        val source = scope ?: return
        if (pending || currentScope() != source) return
        closeDetail()
        pending = true
        refresh.isEnabled = false
        status.setText(R.string.ui_sequence_loading)
        val ticket = ++generation
        invoke("snapshot", JSONObject()) { result, error ->
            if (generation != ticket || scope != source || currentScope() != source) return@invoke
            pending = false
            refresh.isEnabled = true
            projection = if (result != null && error == null) {
                runCatching { SequenceProjection.parse(result) }.getOrNull()
            } else null
            search.isEnabled = projection != null
            if (projection == null) {
                body.removeAllViews()
                status.setText(R.string.ui_sequence_error)
            } else {
                preserveScroll { render() }
            }
        }
    }

    private fun render() {
        body.removeAllViews()
        val catalog = projection ?: return
        val selection = catalog.select(search.text.toString())
        status.text = if (selection.query.isEmpty()) {
            context.getString(R.string.ui_sequence_count, catalog.tools.size, catalog.protocols.size)
        } else context.getString(R.string.sequence_projection_matches, selection.toolCount, selection.protocols.size)
        body.addView(text(R.string.ui_sequence_packages, true))
        val unassigned = selection.unassigned()
        if (unassigned.isNotEmpty()) {
            val key = "unassigned"
            val open = isOpen(key, selection.query)
            body.addView(branch(context.getString(R.string.sequence_projection_unassigned),
                context.getString(R.string.sequence_projection_tool_count, unassigned.size), open, 0) {
                toggle(key, selection.query)
            })
            if (open) addBatch(body, unassigned, key, 1) { tool, depth -> toolRow(tool, depth) }
        }
        addBatch(body, selection.roots(), "roots", 0) { id, depth ->
            packageBranch(catalog.packages.getValue(id), selection, depth)
        }
        if (selection.packageCount == 0 && unassigned.isEmpty()) body.addView(text(R.string.sequence_projection_no_matches, muted = true))
        body.addView(text(R.string.ui_sequence_protocols, true))
        if (catalog.protocols.isEmpty()) body.addView(text(R.string.ui_sequence_empty, muted = true))
        else if (selection.protocols.isEmpty()) body.addView(text(R.string.sequence_projection_no_matches, muted = true))
        else addBatch(body, selection.protocols, "protocols", 0) { protocol, depth -> protocolRow(protocol, depth) }
    }

    private fun packageBranch(item: SequenceProjection.Package, selection: SequenceProjection.Selection, depth: Int): View {
        val container = LinearLayout(context).apply { orientation = VERTICAL }
        val key = "package:${item.id}"
        val open = isOpen(key, selection.query)
        container.addView(branch(item.title, context.getString(R.string.sequence_projection_tool_count,
            selection.toolCount(item.id)), open, depth) { toggle(key, selection.query) }.apply {
            tag = "sequence:package:${item.id}"
        })
        if (open) {
            if (item.description.isNotBlank()) container.addView(text(item.description, muted = true).apply {
                setPadding(indent(depth + 1), gap(3), 0, gap(6))
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
            })
            val entries = selection.entries(item.id)
            addBatch(container, entries, key, depth + 1) { entry, childDepth ->
                when (entry) {
                    is SequenceProjection.Entry.PackageEntry -> packageBranch(entry.value, selection, childDepth)
                    is SequenceProjection.Entry.ToolEntry -> toolRow(entry.value, childDepth)
                }
            }
        }
        return container
    }

    private fun isOpen(key: String, query: String) = if (query.isNotEmpty()) key !in searchCollapsed else key in expanded
    private fun toggle(key: String, query: String) {
        if (query.isNotEmpty()) {
            if (!searchCollapsed.add(key)) searchCollapsed.remove(key)
        } else if (!expanded.add(key)) expanded.remove(key)
        preserveScroll { render() }
    }

    private fun <T> addBatch(parent: LinearLayout, values: List<T>, key: String, depth: Int, view: (T, Int) -> View) {
        val batch = SequenceProjection.batch(values, limits[key] ?: SequenceProjection.BATCH_SIZE)
        batch.values.forEach { parent.addView(view(it, depth)) }
        if (batch.remaining > 0) parent.addView(command(context.getString(R.string.sequence_projection_more, batch.remaining),
            R.drawable.ic_ui_chevron_down).apply {
            tag = "sequence:more:$key"
            setPadding(indent(depth), 0, 0, 0)
            setOnClickListener {
                limits[key] = batch.values.size + SequenceProjection.BATCH_SIZE
                preserveScroll { render() }
            }
        })
    }

    private fun toolRow(tool: SequenceProjection.Tool, depth: Int) = leaf(tool.title,
        tool.definition.optString("llm_name", tool.id), depth, R.drawable.ic_ui_layers).apply {
        tag = "sequence:entry:${tool.id}"
        setOnClickListener { showTool(tool) }
    }

    private fun protocolRow(protocol: SequenceProjection.Protocol, depth: Int) = leaf(protocol.title,
        context.getString(R.string.sequence_projection_protocol_count, protocol.definition.getJSONArray("nodes").length(),
            protocol.definition.getJSONArray("bindings").length()), depth, R.drawable.ic_ui_shield).apply {
        tag = "sequence:entry:${protocol.id}"
        setOnClickListener { showProtocol(protocol) }
    }

    private fun showTool(tool: SequenceProjection.Tool) {
        val catalog = projection ?: return
        val source = scope ?: return
        if (pending || currentScope() != source || catalog.tools[tool.id] !== tool) return
        closeDetail()
        val ticket = ++detailGeneration
        val catalogTicket = generation
        val content = detailBody()
        description(content, tool.description)
        fields(content, tool.definition, listOf("capability_id", "llm_name", "package_id", "definition_hash"))
        fold(content, R.string.sequence_projection_registry_metadata) {
            fields(it, tool.definition, listOf("behavior_path", "exposure_mode", "access_profile", "side_effect",
                "enabled", "llm_callable", "canonical_action_ref", "prerequisite_kind"))
        }
        val schemaHost = LinearLayout(context).apply { orientation = VERTICAL }
        content.addView(schemaHost)
        detailDialog = dialog(tool.title, content)
        fun request() {
            if (!currentDetail(catalog, source, ticket, catalogTicket)) return
            schemaHost.removeAllViews()
            schemaHost.addView(text(R.string.sequence_projection_definition_loading, muted = true))
            val payload = runCatching { catalog.toolDefinitionRequest(tool) }.getOrNull()
            if (payload == null) {
                schemaHost.removeAllViews()
                schemaHost.addView(text(R.string.sequence_projection_definition_error, muted = true))
                return
            }
            invoke("tool.definition", payload) { result, error ->
                if (!currentDetail(catalog, source, ticket, catalogTicket)) return@invoke
                schemaHost.removeAllViews()
                val definition = if (result != null && error == null) {
                    runCatching { catalog.verifiedToolDefinition(tool, result) }.getOrNull()
                } else null
                if (definition == null) {
                    schemaHost.addView(text(R.string.sequence_projection_definition_error, muted = true))
                    schemaHost.addView(command(context.getString(R.string.sequence_projection_definition_retry),
                        android.R.drawable.ic_popup_sync).apply { setOnClickListener { request() } })
                } else {
                    fold(schemaHost, R.string.sequence_projection_input_schema) { rawJson(it, definition.getJSONObject("input_schema")) }
                    fold(schemaHost, R.string.sequence_projection_output_schema) {
                        if (definition.isNull("output_schema")) it.addView(text(R.string.sequence_projection_output_unspecified, muted = true))
                        else rawJson(it, definition.getJSONObject("output_schema"))
                    }
                    fold(schemaHost, R.string.sequence_projection_execution_contract) {
                        fields(it, definition, listOf("strict", "foundational", "failure_policy", "timeout_seconds", "allowed_control_modes"))
                    }
                }
            }
        }
        request()
    }

    private fun currentDetail(catalog: SequenceProjection, source: String, ticket: Long, catalogTicket: Long) =
        detailGeneration == ticket && generation == catalogTicket && projection === catalog &&
            scope == source && currentScope() == source && detailDialog?.isShowing == true

    private fun showProtocol(protocol: SequenceProjection.Protocol) {
        val catalog = projection ?: return
        if (pending || scope == null || currentScope() != scope || catalog.protocols.none { it === protocol }) return
        closeDetail()
        val content = detailBody()
        description(content, protocol.description)
        fields(content, protocol.definition, listOf("protocol_id", "version", "entry_node"))
        fold(content, R.string.sequence_projection_protocol_metadata) {
            fields(it, protocol.definition, listOf("disclosure", "group_id", "allow_normal_users", "allowed_node_types", "tags"))
        }
        fold(content, R.string.sequence_projection_protocol_contract) {
            fields(it, protocol.definition, listOf("when_to_use", "when_not_to_use", "output_contract", "repair_notes",
                "frontend_fields", "metadata"))
        }
        val nodes = SequenceProjection.objects(protocol.definition.getJSONArray("nodes"))
        fold(content, context.getString(R.string.sequence_projection_nodes, nodes.size)) { host ->
            addDetailBatch(host, nodes) { node ->
                fold(host, context.getString(R.string.sequence_projection_node_title,
                    node.getString("title"), node.getString("node_type"))) {
                    fields(it, node, listOf("node_id", "node_type", "description", "interface_ref", "instruction", "frontend_fields", "metadata"))
                }
            }
        }
        val bindings = SequenceProjection.objects(protocol.definition.getJSONArray("bindings"))
        fold(content, context.getString(R.string.sequence_projection_bindings, bindings.size)) { host ->
            addDetailBatch(host, bindings) { binding ->
                fold(host, context.getString(R.string.sequence_projection_binding_title,
                    binding.getString("from_node"), binding.getString("to_node"))) {
                    fields(it, binding, listOf("from_node", "to_node", "label", "condition", "is_default"))
                }
            }
        }
        detailDialog = dialog(protocol.title, content)
    }

    private fun showManagement() {
        val source = scope ?: return
        if (pending || currentScope() != source) return
        closeDetail()
        val page = SequenceManagementPage(context, profile, invoke, currentScope)
        managementPage = page
        val content = detailBody().apply { setPadding(0, 0, 0, 0); addView(page) }
        detailDialog = dialog(context.getString(R.string.sequence_management_title), content)
        page.project(source)
    }

    private fun showConnections() {
        val source = scope ?: return
        if (pending || currentScope() != source) return
        closeDetail()
        val page = SequenceManagedConnectionsPage(context, profile, invoke, currentScope)
        connectionsPage = page
        detailDialog = dialog(context.getString(R.string.sequence_managed_title),
            detailBody().apply { setPadding(0, 0, 0, 0); addView(page) })
        page.project(source)
    }

    private fun <T> addDetailBatch(parent: LinearLayout, values: List<T>, append: (T) -> Unit) {
        var count = 0
        fun next() {
            val end = (count + SequenceProjection.BATCH_SIZE).coerceAtMost(values.size)
            values.subList(count, end).forEach(append)
            count = end
            if (count < values.size) parent.addView(command(context.getString(R.string.sequence_projection_more,
                values.size - count), R.drawable.ic_ui_chevron_down).apply {
                setOnClickListener { parent.removeView(this); next() }
            })
        }
        next()
    }

    private fun dialog(title: String, content: LinearLayout): AlertDialog = AlertDialog.Builder(context)
        .setTitle(title).setView(SettingsLayout.dialogContent(context, content))
        .setPositiveButton(android.R.string.ok, null).create().apply {
            setOnDismissListener {
                if (detailDialog === this) {
                    detailGeneration++
                    managementPage?.release()
                    managementPage = null
                    connectionsPage?.release()
                    connectionsPage = null
                    detailDialog = null
                }
            }
            show(); SettingsLayout.dialog(this, profile)
        }

    private fun detailBody() = LinearLayout(context).apply {
        orientation = VERTICAL
        setPadding(gap(16), gap(8), gap(16), gap(12))
    }

    private fun description(parent: LinearLayout, value: String) {
        if (value.isNotBlank()) parent.addView(text(value).apply { setTextIsSelectable(true) })
    }

    private fun fields(parent: LinearLayout, value: JSONObject, names: List<String>) {
        names.filter { value.has(it) }.forEach { name ->
            ReadableDetails.field(parent, profile, fieldTitle(name), value.get(name))
        }
    }

    private fun rawJson(parent: LinearLayout, value: JSONObject) {
        parent.addView(text(value.toString(2)).apply {
            typeface = Typeface.MONOSPACE
            setTextIsSelectable(true)
        })
    }

    private fun fieldTitle(name: String): String {
        val label = when (name) {
            "capability_id", "protocol_id", "node_id" -> R.string.sequence_projection_identifier
            "llm_name" -> R.string.sequence_projection_llm_name
            "package_id" -> R.string.sequence_projection_package
            "definition_hash" -> R.string.sequence_projection_definition_hash
            "behavior_path" -> R.string.sequence_projection_behavior_path
            "exposure_mode" -> R.string.sequence_projection_exposure
            "access_profile" -> R.string.sequence_projection_access
            "side_effect" -> R.string.sequence_projection_side_effect
            "enabled" -> R.string.sequence_projection_enabled
            "llm_callable" -> R.string.sequence_projection_llm_callable
            "canonical_action_ref" -> R.string.sequence_projection_canonical
            "prerequisite_kind" -> R.string.sequence_projection_prerequisite
            "version" -> R.string.sequence_projection_version
            "entry_node" -> R.string.sequence_projection_entry_node
            "node_type" -> R.string.sequence_projection_node_type
            "interface_ref" -> R.string.sequence_projection_interface
            "instruction" -> R.string.sequence_projection_instruction
            "description" -> R.string.sequence_projection_description
            else -> return name
        }
        return "${context.getString(label)} ($name)"
    }

    private fun fold(parent: LinearLayout, resource: Int, content: (LinearLayout) -> Unit) = fold(parent, context.getString(resource), content)
    private fun fold(parent: LinearLayout, title: String, content: (LinearLayout) -> Unit) {
        val container = LinearLayout(context).apply { orientation = VERTICAL }
        val inner = LinearLayout(context).apply { orientation = VERTICAL; visibility = View.GONE }
        var populated = false
        val header = branch(title, "", false, 0) {
            val open = inner.visibility != View.VISIBLE
            if (open && !populated) { populated = true; content(inner) }
            inner.visibility = if (open) View.VISIBLE else View.GONE
            (container.getChildAt(0) as LinearLayout).getChildAt(0).let { icon ->
                (icon as ImageView).setImageResource(if (open) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right)
            }
        }
        container.addView(header)
        container.addView(inner)
        parent.addView(container)
    }

    private fun branch(title: String, summary: String, open: Boolean, depth: Int, action: () -> Unit): LinearLayout =
        horizontal().apply {
            minimumHeight = dp(profile.touchTarget)
            setPadding(indent(depth), gap(4), 0, gap(4))
            isFocusable = true
            isClickable = true
            contentDescription = title
            addView(ImageView(context).apply {
                setImageResource(if (open) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right)
                imageTintList = ColorStateList.valueOf(Palette.muted)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LayoutParams(dp(profile.chevron), dp(profile.chevron)).apply { marginEnd = gap(8) })
            addView(text(title, true).apply { setPadding(0, 0, 0, 0) }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            if (summary.isNotBlank()) addView(text(summary, muted = true).apply {
                setPadding(gap(6), 0, 0, 0)
                maxLines = Int.MAX_VALUE
            }, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
            setOnClickListener { if (scope != null && currentScope() == scope) action() }
        }

    private fun leaf(title: String, summary: String, depth: Int, drawable: Int) = horizontal().apply {
        minimumHeight = dp(profile.touchTarget)
        setPadding(indent(depth), gap(6), 0, gap(6))
        isFocusable = true
        addView(ImageView(context).apply {
            setImageResource(drawable)
            imageTintList = ColorStateList.valueOf(Palette.accent)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }, LayoutParams(dp(profile.toolbarGlyph), dp(profile.toolbarGlyph)).apply { marginEnd = gap(8) })
        addView(LinearLayout(context).apply {
            orientation = VERTICAL
            addView(text(title).apply { setPadding(0, 0, 0, 0) })
            addView(text(summary, muted = true).apply {
                textSize = profile.font(12)
                setPadding(0, gap(3), 0, 0)
            })
        }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        addView(ImageView(context).apply {
            setImageResource(R.drawable.ic_ui_chevron_right)
            imageTintList = ColorStateList.valueOf(Palette.muted)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }, LayoutParams(dp(profile.chevron), dp(profile.chevron)).apply { marginStart = gap(6) })
    }

    private fun command(title: String, drawable: Int) = leaf(title, "", 0, drawable).apply {
        (getChildAt(1) as LinearLayout).getChildAt(1).visibility = View.GONE
        getChildAt(2).visibility = View.GONE
    }

    private fun icon(drawable: Int, label: Int) = ImageButton(context).apply {
        setImageResource(drawable)
        contentDescription = context.getString(label)
        tooltipText = contentDescription
        imageTintList = ColorStateList.valueOf(Palette.accent)
        SettingsLayout.icon(this, profile)
        background = null
        minimumWidth = dp(profile.touchTarget)
        minimumHeight = dp(profile.touchTarget)
    }

    private fun text(resource: Int, strong: Boolean = false, muted: Boolean = false) = text(context.getString(resource), strong, muted)
    private fun text(value: String, strong: Boolean = false, muted: Boolean = false) = TextView(context).apply {
        text = value
        SettingsLayout.text(this, profile, if (muted) 13 else 16)
        setTextColor(if (muted) Palette.muted else Palette.ink)
        if (strong) setTypeface(typeface, Typeface.BOLD)
        setPadding(0, gap(8), 0, gap(6))
        layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
    }
    private fun horizontal() = SettingsActionRow(context, profile)
    private fun squareParams() = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
    private fun indent(depth: Int) = gap(12) * depth.coerceAtMost(3)
    private fun gap(value: Int) = dp(profile.spacing(value))
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    private fun preserveScroll(action: () -> Unit) {
        var ancestor = parent
        while (ancestor != null && ancestor !is ScrollView) ancestor = ancestor.parent
        val scroll = ancestor as? ScrollView
        val offset = scroll?.scrollY ?: 0
        val ticket = generation
        action()
        scroll?.post {
            if (generation == ticket && scope != null && currentScope() == scope && isAttachedToWindow) scroll.scrollTo(0, offset)
        }
    }

    private fun closeDetail() {
        detailGeneration++
        managementPage?.release()
        managementPage = null
        connectionsPage?.release()
        connectionsPage = null
        detailDialog?.dismiss()
        detailDialog = null
    }

    fun release() {
        generation++
        scope = null
        projection = null
        loaded = false
        pending = false
        closeDetail()
        expanded.clear()
        searchCollapsed.clear()
        limits.clear()
        body.removeAllViews()
        refresh.isEnabled = false
        search.isEnabled = false
    }
    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }
}
