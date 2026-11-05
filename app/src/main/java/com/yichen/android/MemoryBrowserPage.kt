package com.yichen.android

import android.content.Context
import android.app.DatePickerDialog
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.AdapterView
import android.widget.EditText
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.TextView
import android.widget.RadioButton
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** Read-only projection of the human query/get ports, independent of model Runs. */
internal class MemoryBrowserPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
    private val onProjectionFailure: (Exception) -> Unit = {},
    private val onMaintain: ((String) -> Unit)? = null,
    private val socialOnly: Boolean = false,
    private val readOnlyDataset: String? = null,
) : LinearLayout(context) {
    private val fixedDataset = readOnlyDataset?.also {
        require(it in subjectiveDatasets && !socialOnly)
    }
    private val maintenanceAllowed = !socialOnly && fixedDataset == null
    private val memoryLibrary = !socialOnly && fixedDataset == null
    private val datasets = listOf(
        "formal_memory" to R.string.ui_memory_raw,
        "formal_memory_dialogue" to R.string.ui_memory_dialogue,
        "event_records" to R.string.ui_memory_events,
        "cognition_records" to R.string.ui_memory_cognitions,
        "temporary_knowledge" to R.string.ui_memory_knowledge,
        "relationship_records" to R.string.ui_memory_relationships,
        "social_organizations" to R.string.ui_memory_organizations,
        "weekly_journals" to R.string.ui_memory_weeks,
        "monthly_journals" to R.string.ui_memory_months,
        "yearly_journals" to R.string.ui_memory_years,
        "relationship_person_edges" to R.string.ui_memory_person_edges,
        "relationship_account_bindings" to R.string.ui_memory_accounts,
        "social_organization_memberships" to R.string.ui_memory_memberships,
        "cognition_revision_ledger" to R.string.ui_memory_revisions,
    ).filter {
        when {
            socialOnly -> it.first in socialDatasets
            fixedDataset != null -> it.first == fixedDataset
            else -> it.first == "formal_memory"
        }
    }
    private var scope: String? = null
    private var foreground = false
    private var epoch = 0L
    private var pending = false
    private var loaded = false
    private var readBlocked = false
    private var dataset = datasets.first().first
    private var offset = 0
    private var nextOffset: Int? = null
    private var submittedQuery = ""
    private var dateMode = "today"
    private var rangeStart: String? = null
    private var rangeEnd: String? = null
    private var contentView = "body"
    private var effectiveRange: JSONObject? = null
    private var selected: JSONObject? = null
    private val chunkOffsets = mutableListOf(0)
    private var chunkIndex = 0
    private var nextChunk: Int? = null
    private val status = label("").apply { textSize = profile.font(13); setTextColor(UiSemantics.Tone.NEUTRAL.ink) }
    private val listTools = LinearLayout(context).apply { orientation = VERTICAL; tag = "memory-browser:list-tools" }
    private val detailNavigation = SettingsActionRow(context, profile).apply { tag = "memory-browser:detail-navigation" }
    private val detailScope = label("").apply { textSize = profile.font(13); setTextColor(UiSemantics.Tone.NEUTRAL.ink) }
    private val rangeLabel = label(context.getString(R.string.ui_memory_today))
    private val dates = icon(R.drawable.ic_ui_calendar, R.string.ui_memory_date_range, "memory-browser:dates") {
        chooseDateRange()
    }
    private val today = icon(R.drawable.ic_ui_clock, R.string.ui_memory_today, "memory-browser:today") {
        dateMode = "today"; rangeStart = null; rangeEnd = null; resetList(); readList()
    }
    private val views = SettingsChoiceGroup(context, profile).apply {
        tag = "memory-browser:content-view"
        for ((index, title) in listOf(R.string.ui_memory_body_view, R.string.ui_memory_runtime_view).withIndex()) {
            addView(RadioButton(context).apply {
                id = View.generateViewId(); tag = if (index == 0) "body" else "runtime"
                setText(title); SettingsLayout.text(this, profile, 14)
                minimumHeight = dp(profile.touchTarget)
            }, android.widget.RadioGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        check(getChildAt(0).id)
    }
    private val body = LinearLayout(context).apply { orientation = VERTICAL }
    private val query = EditText(context).apply {
        tag = "memory-browser:query"
        hint = context.getString(R.string.ui_memory_search)
        SettingsLayout.input(this, profile)
        setSingleLine(true)
        filters = arrayOf(android.text.InputFilter.LengthFilter(4096))
        minHeight = dp(profile.touchTarget)
    }
    private val selector = Spinner(context).apply {
        tag = "memory-browser:dataset"
        adapter = object : ArrayAdapter<String>(context, android.R.layout.simple_spinner_dropdown_item,
            datasets.map { context.getString(it.second) }) {
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
                super.getView(position, convertView, parent).apply {
                    (this as? TextView)?.apply {
                        SettingsLayout.choiceItem(this, profile)
                    }
                    minimumHeight = dp(profile.touchTarget)
                }
            override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View =
                super.getDropDownView(position, convertView, parent).apply {
                    (this as? TextView)?.let { SettingsLayout.choiceItem(it, profile) }
                    minimumHeight = dp(profile.touchTarget)
                }
        }
        minimumHeight = dp(profile.touchTarget)
    }
    private val search = icon(R.drawable.ic_ui_search, R.string.ui_memory_search, "memory-browser:search") {
        submittedQuery = query.text.toString()
        selected = null; offset = 0; readList()
    }
    private val previous = icon(R.drawable.ic_ui_arrow_left, R.string.ui_memory_previous, "memory-browser:previous") {
        if (selected != null) { if (chunkIndex > 0) { chunkIndex--; readChunk() } }
        else if (offset > 0) { offset = (offset - PAGE_SIZE).coerceAtLeast(0); readList() }
    }
    private val next = icon(R.drawable.ic_ui_chevron_right, R.string.ui_memory_next, "memory-browser:next") {
        if (selected != null) nextChunk?.let {
            if (chunkIndex + 1 == chunkOffsets.size) chunkOffsets.add(it)
            chunkIndex++; readChunk()
        } else nextOffset?.let { offset = it; readList() }
    }
    private val back = icon(R.drawable.ic_ui_arrow_left, R.string.ui_memory_back_list, "memory-browser:back-list") {
        handleBack()
    }
    private val maintain = icon(R.drawable.ic_ui_pencil, R.string.ui_memory_maintenance_open, "memory-browser:maintain") {
        if (maintenanceAllowed) selected?.let { onMaintain?.invoke(it.getString("record_id")) }
    }
    private val history = icon(R.drawable.ic_ui_clock, R.string.ui_memory_revisions, "memory-browser:history") {
        if (!maintenanceAllowed) return@icon
        val target = selected ?: return@icon
        val position = datasets.indexOfFirst { it.first == "cognition_revision_ledger" }
        if (position < 0) return@icon
        selected = null; offset = 0; loaded = false
        query.setText(target.getString("record_id"))
        submittedQuery = query.text.toString()
        selector.setSelection(position)
    }

    init {
        orientation = VERTICAL
        tag = "memory-browser:page"
        if (datasets.size > 1) listTools.addView(selector)
        if (memoryLibrary) {
            listTools.addView(views)
            listTools.addView(SettingsActionRow(context, profile).apply {
                addView(rangeLabel, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                addView(dates); addView(today)
            })
        }
        listTools.addView(SettingsActionRow(context, profile).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(query, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(search)
        })
        addView(listTools)
        detailNavigation.addView(back)
        detailNavigation.addView(detailScope, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        if (maintenanceAllowed) detailNavigation.addView(maintain)
        if (maintenanceAllowed) detailNavigation.addView(history)
        addView(detailNavigation)
        addView(status)
        addView(body)
        addView(SettingsActionRow(context, profile).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(previous)
            addView(View(context), LayoutParams(0, 1, 1f))
            addView(next)
        })
        selector.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onNothingSelected(parent: AdapterView<*>?) {}
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                val value = datasets[position].first
                if (value == dataset) return
                epoch++; pending = false; loaded = false
                dataset = value; selected = null; offset = 0; nextOffset = null
                chunkOffsets.clear(); chunkOffsets.add(0); chunkIndex = 0; nextChunk = null
                body.removeAllViews(); status.text = ""
                submittedQuery = query.text.toString()
                controls()
                if (foreground && !readBlocked) readList()
            }
        }
        views.setOnCheckedChangeListener { group, id ->
            val value = group.findViewById<View>(id)?.tag as? String ?: return@setOnCheckedChangeListener
            if (contentView != value) { contentView = value; resetList(); if (foreground) readList() }
        }
        controls()
    }

    fun project(value: String?) {
        if (value != scope) {
            epoch++; pending = false; loaded = false; scope = value
            selected = null; offset = 0; nextOffset = null
            submittedQuery = ""
            dateMode = "today"; rangeStart = null; rangeEnd = null; effectiveRange = null; contentView = "body"
            views.check(views.getChildAt(0).id)
            query.text.clear(); body.removeAllViews(); status.text = ""
        }
        controls()
        if (readBlocked) status.setText(R.string.ui_memory_organizing)
        if (foreground && !readBlocked && !loaded) { if (selected == null) readList() else readSelected() }
    }

    fun setReadBlocked(value: Boolean) {
        if (readBlocked == value) return
        readBlocked = value
        epoch++; pending = false; loaded = false
        selected = null; nextOffset = null; nextChunk = null
        chunkOffsets.clear(); chunkOffsets.add(0); chunkIndex = 0
        body.removeAllViews()
        status.text = if (value) context.getString(R.string.ui_memory_organizing) else ""
        controls()
        if (!value && foreground) readList()
    }

    fun setForeground(value: Boolean) {
        if (value && !foreground && memoryLibrary && dateMode == "today") {
            if (todayRangeChanged()) resetList() else if (selected == null) loaded = false
        }
        foreground = value
        if (!value) { epoch++; if (pending) loaded = false; pending = false }
        controls()
        if (value && !readBlocked && !loaded) { if (selected == null) readList() else readSelected() }
    }

    fun handleBack(): Boolean {
        if (readBlocked || selected == null || !foreground || scope == null || scope != currentScope()) return false
        epoch++; pending = false; selected = null; loaded = false
        chunkOffsets.clear(); chunkOffsets.add(0); chunkIndex = 0; nextChunk = null
        body.removeAllViews(); controls(); readList()
        return true
    }

    private fun request(operation: String, payload: JSONObject, done: (JSONObject) -> Unit) {
        val source = scope
        if (readBlocked || !foreground || pending || source == null || currentScope() != source) return
        val ticket = ++epoch
        pending = true; loaded = false; controls(); status.setText(R.string.ui_memory_loading)
        invoke(operation, payload) { value, error ->
            if (readBlocked || ticket != epoch || scope != source || currentScope() != source || !foreground) return@invoke
            pending = false; controls()
            val failure = error ?: value?.optJSONObject("_host_error")?.optString("code")
            if (value == null || !failure.isNullOrBlank()) {
                loaded = true
                status.text = context.getString(R.string.ui_memory_read_failed, failure ?: "component.operation_failed")
            } else {
                try {
                    loaded = true; done(value)
                } catch (error: Exception) {
                    loaded = true
                    status.text = context.getString(R.string.ui_memory_read_failed, "component.response_invalid")
                    onProjectionFailure(error)
                }
                controls()
            }
        }
    }

    private fun readList() {
        if (todayRangeChanged()) offset = 0
        nextOffset = null
        val payload = JSONObject().put("dataset", dataset).put("query_text", submittedQuery)
            .put("limit", PAGE_SIZE).put("offset", offset).put("max_output_bytes", 40960)
        if (memoryLibrary) {
            val range = JSONObject().put("mode", dateMode)
            if (dateMode == "custom") range.put("start_date", rangeStart).put("end_date", rangeEnd)
            payload.put("date_range", range).put("content_view", contentView)
        }
        request("business_query", payload) { value ->
            if (memoryLibrary) {
                effectiveRange = value.optJSONObject("date_range")
                updateRangeLabel()
            }
            nextOffset = value.opt("next_offset").let { if (it is Number) it.toInt() else null }
            status.text = context.getString(R.string.ui_memory_page, offset / PAGE_SIZE + 1, value.optInt("total"))
            body.removeAllViews()
            val records = value.getJSONArray("records")
            if (records.length() == 0) body.addView(label(context.getString(R.string.ui_memory_empty)))
            for (index in 0 until records.length()) {
                val row = records.getJSONObject(index)
                val target = JSONObject(row.toString())
                val item = LinearLayout(context).apply {
                    orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                    tag = "memory-browser:record:${row.getString("record_id")}"
                    setPadding(0, dp(profile.spacing(10)), 0, dp(profile.spacing(10)))
                    minimumHeight = dp(profile.touchTarget)
                    isFocusable = true; isClickable = true
                    addView(LinearLayout(context).apply {
                        orientation = VERTICAL
                        addView(label(listPreview(row), socialOnly).apply {
                            tag = "memory-browser:record-subject:${row.getString("record_id")}"
                            maxLines = if (socialOnly) 2 else 3; ellipsize = android.text.TextUtils.TruncateAt.END
                        })
                        if (socialOnly) listOf("long_term_summary", "summary", "content_preview")
                            .map { row.optString(it) }.firstOrNull { it.isNotBlank() && it != "null" && it != listPreview(row) }
                            ?.let { preview -> addView(label(preview).apply {
                                textSize = profile.font(13); setTextColor(UiSemantics.Tone.NEUTRAL.ink)
                                maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
                            }) }
                        recordStamp(row).takeIf { it.isNotBlank() }?.let { stamp -> addView(label(stamp).apply {
                            setTextColor(UiSemantics.Tone.NEUTRAL.ink); textSize = profile.font(12)
                            maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
                        }) }
                    }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
                    addView(ImageView(context).apply {
                        setImageResource(R.drawable.ic_ui_chevron_right)
                        imageTintList = android.content.res.ColorStateList.valueOf(UiSemantics.Tone.NEUTRAL.ink)
                        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                    }, LayoutParams(dp(profile.chevron), dp(profile.chevron)).apply { marginStart = dp(profile.spacing(12)) })
                    setOnClickListener {
                        if (readBlocked || pending || !this@MemoryBrowserPage.foreground || scope != currentScope()) return@setOnClickListener
                        selected = target; chunkOffsets.clear(); chunkOffsets.add(0); chunkIndex = 0; nextChunk = null
                        body.removeAllViews(); loaded = false; readSelected()
                    }
                }
                body.addView(item, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                body.addView(View(context).apply { setBackgroundColor(Palette.divider) }, LayoutParams(LayoutParams.MATCH_PARENT, dp(1)))
            }
        }
    }

    private fun readSelected() {
        val target = selected ?: return
        if (dataset !in queryOnlyDatasets) { readChunk(); return }
        if (readBlocked || !foreground || scope == null || scope != currentScope()) return
        nextChunk = null; loaded = true
        body.removeAllViews()
        renderHeading(target)
        renderBusinessDetail(target)
        status.setText(R.string.ui_memory_relation_snapshot)
        controls()
    }

    private fun readChunk() {
        val target = selected ?: return
        nextChunk = null
        val readDataset = fixedDataset ?: target.optString("read_dataset").ifBlank { dataset }
        request("business_get", JSONObject().put("dataset", readDataset).put("record_id", target.getString("record_id"))
            .put("modified_at", target.getString("modified_at")).put("byte_offset", chunkOffsets[chunkIndex])
            .put("max_output_bytes", 32768)) { value ->
            check(value.getString("dataset") == readDataset && value.getString("record_id") == target.getString("record_id"))
            check(value.getString("modified_at") == target.getString("modified_at") && value.getInt("byte_offset") == chunkOffsets[chunkIndex])
            val chunk = value.getString("chunk_text")
            val chunkBytes = value.getInt("chunk_bytes")
            val end = chunkOffsets[chunkIndex] + chunkBytes
            val total = value.getInt("total_bytes")
            check(chunkBytes in 1..32768 && chunkBytes == chunk.toByteArray(Charsets.UTF_8).size && end <= total)
            val following = value.opt("next_offset").let { if (it is Number) it.toInt() else null }
            check(if (following == null) end == total else following == end && end < total)
            nextChunk = following
            body.removeAllViews()
            renderHeading(target)
            val whole = if (chunkOffsets[chunkIndex] == 0 && nextChunk == null) try { JSONObject(chunk) } catch (_: Exception) { null } else null
            if (memoryLibrary && whole != null && whole.has("body_parts")) {
                renderMemoryDetail(whole, target)
            } else if (whole != null && whole.has("body_parts")) {
                for ((field, title) in listOf("path" to R.string.ui_memory_path,
                    "memory_type" to R.string.ui_memory_type, "source_identity" to R.string.ui_memory_source,
                    "body_parts" to R.string.ui_memory_body, "relations" to R.string.ui_memory_links,
                    "memory_status" to R.string.ui_memory_state, "final_standard_information" to R.string.ui_memory_original)) {
                    if (!whole.has(field)) continue
                    body.addView(label(context.getString(title), true))
                    body.addView(label(pretty(whole.opt(field))).apply { setTextIsSelectable(true) })
                }
            } else if (whole != null) renderBusinessDetail(whole)
            else if (memoryLibrary) renderRawRecord(chunk)
            else body.addView(label(chunk).apply { setTextIsSelectable(true) })
            status.text = context.getString(R.string.ui_memory_chunk, chunkIndex + 1,
                chunkOffsets[chunkIndex], chunkOffsets[chunkIndex] + value.getInt("chunk_bytes"), value.getInt("total_bytes"))
        }
    }

    private fun recordStamp(record: JSONObject): String {
        if (memoryLibrary) {
            val sender = when (record.optString("sender_kind")) {
                "beichen" -> context.getString(R.string.ui_memory_sender_beichen)
                "human" -> record.optString("sender_label").takeIf { it.isNotBlank() && it != "null" }
                    ?: context.getString(R.string.ui_memory_sender_human)
                else -> context.getString(R.string.ui_memory_sender_system)
            }
            val stamp = try {
                val zone = effectiveRange?.optString("timezone_name")?.takeIf { it.isNotBlank() }?.let(ZoneId::of)
                if (zone == null) "" else DateTimeFormatter.ofPattern("MM-dd HH:mm").withZone(zone)
                    .format(Instant.parse(record.getString("experienced_at")))
            } catch (_: Exception) { "" }
            return listOf(sender, stamp).filter { it.isNotBlank() }.joinToString(" · ")
        }
        return listOfNotNull(
        record.optString("source_channel").takeIf { it.isNotBlank() && it != "null" },
        record.opt("version").let { if (it is Number) context.getString(R.string.ui_memory_version, it.toString()) else null },
        record.optString("modified_at").takeIf { it.isNotBlank() && it != "null" },
        ).joinToString(" · ")
    }

    private fun listPreview(record: JSONObject): String {
        if (!memoryLibrary) return recordPreview(record, dataset)
        record.optString("content_preview").takeIf { it.isNotBlank() && it != "null" }?.let { return it }
        return context.getString(when (record.optString("preview_kind")) {
            "attachment" -> R.string.ui_memory_attachment
            "mention" -> R.string.ui_memory_mention
            "reference" -> R.string.ui_memory_reference
            "response_error" -> R.string.ui_memory_response_error
            else -> R.string.ui_memory_runtime_view
        })
    }

    private fun resetList() {
        epoch++; pending = false; loaded = false; selected = null; offset = 0; nextOffset = null
        chunkOffsets.clear(); chunkOffsets.add(0); chunkIndex = 0; nextChunk = null
        body.removeAllViews(); status.text = ""; controls()
    }

    private fun updateRangeLabel() {
        val range = effectiveRange
        val start = range?.optString("start_date") ?: rangeStart
        val end = range?.optString("end_date") ?: rangeEnd
        rangeLabel.text = if (dateMode == "today") {
            if (start.isNullOrBlank()) context.getString(R.string.ui_memory_today)
            else context.getString(R.string.ui_memory_today_date, start)
        } else if (start == end) start else context.getString(R.string.ui_memory_date_span, start, end)
        rangeLabel.contentDescription = listOfNotNull(rangeLabel.text.toString(), range?.optString("timezone_name")).joinToString(" · ")
    }

    private fun todayRangeChanged(): Boolean {
        if (!memoryLibrary || dateMode != "today") return false
        val range = effectiveRange ?: return false
        val zone = range.optString("timezone_name").takeIf { it.isNotBlank() } ?: return false
        return range.optString("today_date") != LocalDate.now(ZoneId.of(zone)).toString()
    }

    private fun chooseDateRange() {
        val source = scope ?: return
        val range = effectiveRange ?: return
        val start = LocalDate.parse(range.optString("start_date"))
        val end = LocalDate.parse(range.optString("end_date"))
        val ticket = epoch
        fun current() = foreground && !readBlocked && ticket == epoch && scope == source && currentScope() == source
        val first = DatePickerDialog(context, { _, year, month, day ->
            if (current()) {
                val from = LocalDate.of(year, month + 1, day)
                val last = DatePickerDialog(context, { _, lastYear, lastMonth, lastDay ->
                    if (current()) {
                        val until = LocalDate.of(lastYear, lastMonth + 1, lastDay)
                        if (from.year < 1970 || until.year > 9998) status.setText(R.string.ui_memory_invalid_range)
                        else if (until < from) status.setText(R.string.ui_memory_invalid_dates)
                        else {
                            dateMode = "custom"; rangeStart = from.toString(); rangeEnd = until.toString()
                            resetList(); readList()
                        }
                    }
                }, end.year, end.monthValue - 1, end.dayOfMonth)
                last.setTitle(R.string.ui_memory_end_date); last.show(); SettingsLayout.dialog(last, profile)
            }
        }, start.year, start.monthValue - 1, start.dayOfMonth)
        first.setTitle(R.string.ui_memory_start_date); first.show(); SettingsLayout.dialog(first, profile)
    }

    fun captureDraft(): JSONObject? = if (!memoryLibrary || scope == null) null else JSONObject()
        .put("mode", dateMode).put("start_date", rangeStart).put("end_date", rangeEnd)
        .put("content_view", contentView).put("query", query.text.toString()).put("submitted_query", submittedQuery)

    fun restoreDraft(draft: JSONObject) {
        if (!memoryLibrary || scope == null) return
        val mode = draft.optString("mode")
        val start = draft.optString("start_date"); val end = draft.optString("end_date")
        if (mode !in setOf("today", "custom")) return
        if (mode == "custom") {
            try {
                val from = LocalDate.parse(start); val until = LocalDate.parse(end)
                if (from > until || from.year < 1970 || until.year > 9998) return
            } catch (_: Exception) { return }
        }
        dateMode = mode; rangeStart = start.takeIf { mode == "custom" }; rangeEnd = end.takeIf { mode == "custom" }
        contentView = draft.optString("content_view").takeIf { it in setOf("body", "runtime") } ?: "body"
        views.check(views.getChildAt(if (contentView == "body") 0 else 1).id)
        query.setText(draft.optString("query").take(4096)); submittedQuery = draft.optString("submitted_query").take(4096)
        updateRangeLabel()
    }

    private fun renderHeading(record: JSONObject) {
        if (!memoryLibrary) {
            body.addView(label(recordPreview(record, dataset), true).apply { tag = "memory-browser:detail-heading" })
        }
        recordStamp(record).takeIf { it.isNotBlank() }?.let { body.addView(label(it).apply {
            textSize = profile.font(13); setTextColor(UiSemantics.Tone.NEUTRAL.ink)
        }) }
    }

    private fun renderMemoryDetail(record: JSONObject, target: JSONObject) {
        val parts = record.getJSONArray("body_parts")
        var displayed = false
        for (index in 0 until parts.length()) {
            val part = parts.optJSONObject(index) ?: continue
            val value = when (part.optString("kind")) {
                "text" -> part.optString("text")
                "attachment" -> part.optString("filename").ifBlank { context.getString(R.string.ui_memory_attachment) }
                "mention" -> part.optString("display_name_snapshot").ifBlank {
                    part.optString("channel_account_id").ifBlank { context.getString(R.string.ui_memory_mention) }
                }
                "reference" -> part.optString("excerpt").ifBlank { context.getString(R.string.ui_memory_reference) }
                "structured" -> when (part.optString("content_type")) {
                    "emoji" -> part.optJSONObject("data")?.optString("content")
                    "beichen.interaction.input_request", "beichen.interaction.confirmation_request" ->
                        part.optJSONObject("data")?.optString("prompt")
                    else -> null
                }
                else -> null
            }
            if (!value.isNullOrBlank() && value != "null") {
                body.addView(label(value).apply { setTextIsSelectable(true) })
                displayed = true
            }
        }
        if (!displayed) body.addView(label(listPreview(target)))
        renderRawRecord(record.toString(2))
    }

    private fun renderRawRecord(value: String) {
        val raw = label(value).apply { visibility = GONE; setTextIsSelectable(true) }
        val row = LinearLayout(context).apply { orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val toggle = icon(R.drawable.ic_ui_chevron_right, R.string.ui_memory_raw_record,
            "memory_raw_record") {
            raw.visibility = if (raw.visibility == GONE) VISIBLE else GONE
            (row.getChildAt(0) as ImageButton).setImageResource(
                if (raw.visibility == GONE) R.drawable.ic_ui_chevron_right else R.drawable.ic_ui_chevron_down)
        }
        row.addView(toggle)
        row.addView(label(context.getString(R.string.ui_memory_raw_record)).apply {
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
            setOnClickListener { toggle.performClick() }
        })
        body.addView(row)
        body.addView(raw)
    }

    private fun renderBusinessDetail(record: JSONObject) {
        val sections = businessDetailSections(record, dataset)
        sections.firstOrNull { it.first == R.string.ui_memory_body }?.let { (_, fields) ->
            ReadableDetails.fields(body, profile, fields)
        }
        if (socialOnly && record.has("relation_label")) ReadableDetails.field(body, profile,
            context.getString(R.string.ui_detail_relationship_label), record.get("relation_label"))
        for ((title, fields) in sections.filter { it.first != R.string.ui_memory_body }) {
            ReadableDetails.field(body, profile, context.getString(title), fields)
        }
        renderRawRecord(record.toString(2))
    }

    private fun pretty(value: Any?): String = when (value) {
        is JSONObject -> value.toString(2)
        is org.json.JSONArray -> value.toString(2)
        null, JSONObject.NULL -> context.getString(R.string.ui_memory_none)
        else -> value.toString()
    }

    private fun controls() {
        val enabled = !readBlocked && foreground && scope != null && scope == currentScope() && !pending
        listTools.visibility = if (selected == null && !readBlocked) VISIBLE else GONE
        detailNavigation.visibility = if (selected != null && !readBlocked) VISIBLE else GONE
        detailScope.text = context.getString(datasets.first { it.first == dataset }.second)
        selector.isEnabled = enabled && selected == null; query.isEnabled = enabled && selected == null
        search.isEnabled = enabled && selected == null
        dates.isEnabled = enabled && selected == null && effectiveRange != null
        today.isEnabled = enabled && selected == null
        for (index in 0 until views.childCount) views.getChildAt(index).isEnabled = enabled && selected == null
        back.visibility = if (selected == null) GONE else VISIBLE; back.isEnabled = enabled
        maintain.visibility = if (maintenanceAllowed && onMaintain != null && selected?.let {
            it.optString("read_dataset").ifBlank { dataset } == "formal_memory"
        } == true) VISIBLE else GONE
        maintain.isEnabled = enabled && maintenanceAllowed
        history.visibility = if (maintenanceAllowed && selected != null && dataset == "cognition_records") VISIBLE else GONE
        history.isEnabled = enabled && maintenanceAllowed
        previous.isEnabled = enabled && if (selected == null) offset > 0 else chunkIndex > 0
        next.isEnabled = enabled && if (selected == null) nextOffset != null else nextChunk != null
    }

    private fun icon(drawable: Int, name: Int, key: String, action: () -> Unit) = ImageButton(context).apply {
        tag = key; setImageResource(drawable); contentDescription = context.getString(name); tooltipText = contentDescription
        background = GradientDrawable().apply { setColor(Color.TRANSPARENT); cornerRadius = dp(8).toFloat() }
        SettingsLayout.icon(this, profile)
        layoutParams = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
        setOnClickListener { action() }
    }

    private fun label(value: String, strong: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile)
        setTextColor(Palette.ink); setPadding(0, dp(profile.spacing(5)), 0, dp(profile.spacing(5)))
        if (strong) setTypeface(typeface, android.graphics.Typeface.BOLD)
    }

    fun release() {
        epoch++; foreground = false; pending = false; loaded = false; scope = null
        selected = null; nextChunk = null; nextOffset = null
        query.text.clear(); body.removeAllViews(); controls()
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    companion object {
        private const val PAGE_SIZE = 10
        internal val subjectiveDatasets = setOf("event_records", "cognition_records", "temporary_knowledge",
            "weekly_journals", "monthly_journals", "yearly_journals")
        internal val queryOnlyDatasets = setOf("relationship_person_edges", "relationship_account_bindings", "social_organization_memberships")
        private val socialDatasets = queryOnlyDatasets + setOf("relationship_records", "social_organizations")
        internal val journalDatasets = setOf("weekly_journals", "monthly_journals", "yearly_journals")

        internal fun recordPreview(record: JSONObject, dataset: String? = null): String {
            if (dataset in journalDatasets) {
                record.optString("title").takeIf { it.isNotBlank() && it != "null" }?.let { return it }
                val period = listOf("period_start", "period_end").map { record.optString(it) }
                    .filter { it.isNotBlank() && it != "null" }.distinct().joinToString(" ~ ")
                return period.ifBlank { record.getString("record_id") }
            }
            if (record.has("source_person_id") && record.has("target_person_id")) {
                val source = record.optString("source_person_label").ifBlank { record.getString("source_person_id") }
                val target = record.optString("target_person_label").ifBlank { record.getString("target_person_id") }
                return "$source → $target"
            }
            if (record.has("organization_title") && record.has("person_id")) {
                val person = record.optString("person_label").ifBlank { record.getString("person_id") }
                return "$person → ${record.getString("organization_title")}"
            }
            return listOf("person_label", "content_preview", "summary", "content", "title", "long_term_summary", "model_judgment", "person_id")
                .map { record.optString(it) }.firstOrNull { it.isNotBlank() && it != "null" }
                ?: record.getString("record_id")
        }

        internal fun businessDetailSections(record: JSONObject, dataset: String? = null): List<Pair<Int, JSONObject>> {
            val definitions = listOf(
                R.string.ui_memory_person_identity to listOf("person_id", "objective_identity_attributes", "channel_identities", "channel_identity_index", "permission_group_id", "account_key", "account_value", "relationship_record_id"),
                R.string.ui_memory_links to listOf("person_label", "source_record_id", "target_record_id", "source_person_id", "target_person_id", "source_person_label", "target_person_label", "objective_relationships", "subjective_relationships", "subjective_affinity", "person_relationships", "relation_labels", "beichen_relationship"),
                R.string.ui_memory_memberships to listOf("organization_id", "organization_title", "person_record_id", "relation_label", "other_organizations", "organization_count", "member_count"),
                R.string.ui_memory_revisions to listOf("revision_id", "new_cognition_id", "new_cognition_payload", "all_old_refs", "old_ref_count", "model_judgment", "model_reasoning", "model_reasoning_summary", "operations", "operation_kinds"),
                R.string.ui_memory_body to listOf("summary", "content", "title", "notes", "long_term_summary", "temporary_notes", "knowledge_and_experiences", "perception", "member_notes", "acquaintance_notes", "memo", "last_month_plan_review", "new_month_plan"),
                R.string.ui_memory_business_source to listOf("source_refs", "source_ref_count", "origin_run_id", "origin_step_id", "origin_item_index", "commit_id", "mutation_id", "mutation_origin_run_id", "mutation_origin_step_id", "creation_provenance_kind", "creation_bootstrap_ref"),
                R.string.ui_memory_versions to listOf("version", "created_at", "modified_at", "recorded_at", "experienced_start_at", "experienced_end_at", "occurred_week", "period_start", "period_end"),
            )
            val remaining = JSONObject(record.toString())
            // Journal titles are already displayed in the heading; keep the raw record untouched.
            if (dataset in journalDatasets) remaining.remove("title")
            val sections = definitions.mapNotNull { (title, names) ->
                val fields = JSONObject()
                for (name in names) if (remaining.has(name)) fields.put(name, remaining.remove(name))
                if (fields.length() == 0) null else title to fields
            }.toMutableList()
            if (remaining.length() > 0) sections.add(R.string.ui_memory_other_fields to remaining)
            return sections
        }
    }
}
