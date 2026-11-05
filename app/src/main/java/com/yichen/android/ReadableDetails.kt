package com.yichen.android

import android.content.Context
import android.graphics.Typeface
import android.view.Gravity
import android.view.View
import android.widget.ImageView
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Lossless named-field projection; nested values are populated only when opened. */
internal object ReadableDetails {
    fun fields(parent: LinearLayout, profile: UiDisplayProfile, value: JSONObject) {
        value.keys().forEach { key -> field(parent, profile, title(parent.context, key), value.get(key)) }
    }

    fun field(parent: LinearLayout, profile: UiDisplayProfile, name: String, value: Any?) {
        val context = parent.context
        val count = when (value) { is JSONObject -> value.length(); is JSONArray -> value.length(); else -> null }
        if (count == null || count == 0) {
            parent.addView(UiSemantics.labelValue(context, profile, name, scalar(context, value)))
            return
        }
        val children = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
        var populated = false
        val marker = ImageView(context).apply {
            setImageResource(R.drawable.ic_ui_chevron_right)
            imageTintList = android.content.res.ColorStateList.valueOf(UiSemantics.Tone.NEUTRAL.ink)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        val header = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            minimumHeight = dp(context, profile.touchTarget); isFocusable = true; isClickable = true
            addView(marker, LinearLayout.LayoutParams(dp(context, 16), dp(context, 16)).apply {
                marginEnd = dp(context, profile.spacing(8))
            })
            addView(TextView(context).apply {
                text = name; SettingsLayout.text(this, profile, 15); setTextColor(Palette.ink)
                setTypeface(typeface, Typeface.BOLD)
                setPadding(0, dp(context, profile.spacing(6)), 0, dp(context, profile.spacing(6)))
            }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(TextView(context).apply {
                text = context.getString(R.string.ui_detail_item_count, count)
                SettingsLayout.text(this, profile, 13); setTextColor(UiSemantics.Tone.NEUTRAL.ink)
            })
            stateDescription = context.getString(R.string.ui_detail_collapsed)
            setOnClickListener {
                val open = children.visibility != View.VISIBLE
                if (open && !populated) {
                    when (value) {
                        is JSONObject -> fields(children, profile, value)
                        is JSONArray -> array(children, profile, value)
                    }
                    populated = true
                }
                children.visibility = if (open) View.VISIBLE else View.GONE
                marker.setImageResource(if (open) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right)
                stateDescription = context.getString(if (open) R.string.ui_detail_expanded else R.string.ui_detail_collapsed)
            }
        }
        parent.addView(header); parent.addView(children)
    }

    private fun array(parent: LinearLayout, profile: UiDisplayProfile, value: JSONArray) {
        var next = 0
        val more = Button(parent.context).apply {
            SettingsLayout.command(this, profile, R.drawable.ic_ui_chevron_down, UiSemantics.CommandRole.SECONDARY)
        }
        fun appendBatch() {
            parent.removeView(more)
            val end = (next + 50).coerceAtMost(value.length())
            while (next < end) {
                field(parent, profile, parent.context.getString(R.string.ui_detail_item_number, next + 1), value.get(next))
                next++
            }
            if (next < value.length()) {
                more.text = parent.context.getString(R.string.ui_detail_more_items, value.length() - next)
                parent.addView(more)
            }
        }
        more.setOnClickListener { appendBatch() }
        appendBatch()
    }

    internal fun scalar(context: Context, value: Any?): String = when (value) {
        null, JSONObject.NULL -> context.getString(R.string.ui_detail_unprovided)
        is Boolean -> context.getString(if (value) R.string.ui_detail_yes else R.string.ui_detail_no)
        is JSONObject, is JSONArray -> context.getString(R.string.ui_detail_empty)
        is String -> value.ifEmpty { context.getString(R.string.ui_detail_empty_text) }
        else -> value.toString()
    }

    internal fun title(context: Context, key: String): String = labels[key]?.let(context::getString) ?: key

    private val labels = mapOf(
        "record_id" to R.string.ui_detail_record_id, "person_id" to R.string.ui_detail_person_id,
        "person_label" to R.string.ui_detail_person_name, "display_name" to R.string.ui_detail_display_name,
        "objective_identity_attributes" to R.string.ui_detail_identity_attributes,
        "channel_identities" to R.string.ui_detail_channel_identities, "channel_identity_index" to R.string.ui_detail_account_index,
        "permission_group_id" to R.string.ui_detail_permission_group, "account_key" to R.string.ui_detail_account_key,
        "account_value" to R.string.ui_detail_account, "account_id" to R.string.ui_detail_account,
        "account_ids" to R.string.ui_detail_accounts, "channel_account_id" to R.string.ui_detail_account,
        "nicknames" to R.string.ui_detail_nicknames, "attributes" to R.string.ui_detail_attributes,
        "name" to R.string.ui_detail_name, "gender" to R.string.ui_detail_gender, "age" to R.string.ui_detail_age,
        "address" to R.string.ui_detail_address, "nationality" to R.string.ui_detail_nationality,
        "source_person_id" to R.string.ui_detail_source_person, "source_person_label" to R.string.ui_detail_source_name,
        "target_person_id" to R.string.ui_detail_target_person, "target_person_label" to R.string.ui_detail_target_name,
        "source_record_id" to R.string.ui_detail_source_record, "target_record_id" to R.string.ui_detail_target_record,
        "relationship_record_id" to R.string.ui_detail_relationship_record,
        "objective_relationships" to R.string.ui_detail_objective_relationships,
        "subjective_relationships" to R.string.ui_detail_subjective_relationships,
        "subjective_affinity" to R.string.ui_detail_affinity, "person_relationships" to R.string.ui_detail_person_relationships,
        "relation_labels" to R.string.ui_detail_relationship_labels, "relation_label" to R.string.ui_detail_relationship_label,
        "beichen_relationship" to R.string.ui_detail_beichen_relationship,
        "organization_id" to R.string.ui_detail_organization_id, "organization_title" to R.string.ui_detail_organization_name,
        "other_organizations" to R.string.ui_detail_other_organizations, "organization_count" to R.string.ui_detail_organization_count,
        "person_record_id" to R.string.ui_detail_person_record, "member_count" to R.string.ui_detail_member_count,
        "summary" to R.string.ui_detail_summary, "content" to R.string.ui_detail_content, "title" to R.string.ui_detail_title,
        "notes" to R.string.ui_detail_notes, "long_term_summary" to R.string.ui_detail_long_term_summary,
        "temporary_notes" to R.string.ui_detail_temporary_notes, "knowledge_and_experiences" to R.string.ui_detail_experiences,
        "perception" to R.string.ui_detail_perception, "member_notes" to R.string.ui_detail_member_notes,
        "acquaintance_notes" to R.string.ui_detail_acquaintance_notes, "memo" to R.string.ui_detail_memo,
        "version" to R.string.ui_detail_version, "revision" to R.string.ui_detail_version,
        "created_at" to R.string.ui_detail_created, "modified_at" to R.string.ui_detail_modified,
        "recorded_at" to R.string.ui_detail_recorded, "experienced_start_at" to R.string.ui_detail_experienced_start,
        "experienced_end_at" to R.string.ui_detail_experienced_end, "occurred_week" to R.string.ui_detail_week,
        "period_start" to R.string.ui_detail_period_start, "period_end" to R.string.ui_detail_period_end,
        "source_refs" to R.string.ui_detail_sources, "source_ref_count" to R.string.ui_detail_source_count,
        "model_judgment" to R.string.ui_detail_judgment, "model_reasoning" to R.string.ui_detail_reasoning,
        "model_reasoning_summary" to R.string.ui_detail_reasoning_summary, "new_cognition_payload" to R.string.ui_detail_cognition,
        "all_old_refs" to R.string.ui_detail_old_refs, "old_ref_count" to R.string.ui_detail_old_count,
        "operations" to R.string.ui_detail_operations, "operation_kinds" to R.string.ui_detail_operation_kinds,
        "last_month_plan_review" to R.string.ui_detail_month_review, "new_month_plan" to R.string.ui_detail_month_plan,
    )

    private fun dp(context: Context, value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
}
