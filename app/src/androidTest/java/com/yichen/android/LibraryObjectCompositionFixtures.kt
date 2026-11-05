package com.yichen.android

import android.content.Context
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Literal, view-only records. No identity owner, model, filesystem, or write transport. */
internal object LibraryObjectCompositionFixtures {
    private const val SCOPE = "SYNTHETIC_OBJECT_COMPOSITION_SCOPE"
    private val noteKeys = listOf("current_inner_state", "ideas_and_wishes", "temporary_memo",
        "self_reflection_reference", "interests_and_arrangements", "emotion_calibration")
    private val noteNames = listOf("当前内在状态", "想法与愿望", "临时备忘", "自我反思参考", "兴趣与安排", "情绪校准")
    private val prose = "这是合成的长中文正文，用于核对内容与所属工具的比例。先保留正在做的事，再记录需要照顾的感受；" +
        "遇到不确定的地方不急着填满，留出后续核对的空间。混合标识 ObjectCompositionFixture_20261015 也应完整可读。"

    private fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
        (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()

    private fun hasText(view: View, text: String) = descendants(view).any { it is TextView && it.text.toString() == text }

    fun cases(context: Context, profile: UiDisplayProfile): List<ObjectCompositionCase> = listOf(
        noteCase(context, profile, "notebook_read_long"),
        noteCase(context, profile, "notebook_empty", empty = true),
        noteCase(context, profile, "notebook_emotion_draft", draft = true),
        socialCase(context, profile, "social_groups_long", "groups"),
        socialCase(context, profile, "social_people_long", "persons"),
        memoryCase(context, profile, "relationships_directory_long"),
        memoryCase(context, profile, "relationships_detail_long", detail = true),
        memoryCase(context, profile, "relationships_empty", empty = true),
    )

    private fun noteCase(context: Context, profile: UiDisplayProfile, name: String,
        empty: Boolean = false, draft: Boolean = false): ObjectCompositionCase {
        val page = NotebookPage(context, profile, { operation, _, reply ->
            check(operation == "read") { "fixture_must_not_write" }
            reply(JSONObject().put("total", 6).put("rows", JSONArray(noteKeys.mapIndexed { index, key ->
                JSONObject().put("field_key", key).put("display_name", noteNames[index])
                    .put("guidance", "合成区段说明：保留正文和修改理由，按本区段用途记录，不覆盖其他区段。")
                    .put("content", if (empty) "" else prose + "\n\n" + prose)
                    .put("reason", if (key == "emotion_calibration") "合成原因：需要一点安静时间整理思路。" else JSONObject.NULL)
                    .put("expression_scope", JSONArray(listOf("expression", "casual_chat")))
                    .put("revision", 3).put("modified_at", "2026-10-15T09:30:00Z").put("modified_by", "合成记录者")
            })).put("prompt", JSONObject().put("section", "notebook").put("source", "configuration")
                .put("state", "available").put("content", "合成笔记表当前内容，仅供展开核对。")), null)
        }, { SCOPE })
        val retained = if (!draft) null else JSONObject().put("scope", SCOPE).put("selected_key", noteKeys.last())
            .put("drafts", JSONObject().put(noteKeys.last(), JSONObject().put("revision", 3)
                .put("base_content", prose + "\n\n" + prose).put("base_reason", "合成原因：需要一点安静时间整理思路。")
                .put("content", "合成未保存草稿：\n" + prose).put("reason", "合成修改理由：今天更适合逐件完成。")
                .put("review", false).put("unknown", false).put("fresh", true)))
        return ObjectCompositionCase(name, page, open = {
            page.project(SCOPE, retained); page.setForeground(true)
            check(page.findViewWithTag<View>("notebook:detail").visibility == View.VISIBLE)
            check(page.findViewWithTag<TextView>("notebook:heading").text.toString() == noteNames[if (draft) 5 else 0])
            check(page.findViewWithTag<TextView>("notebook:content").text.toString() ==
                if (empty) context.getString(R.string.ui_memory_none) else prose + "\n\n" + prose)
            check(page.findViewWithTag<TextView>("notebook:status").text.toString() == context.getString(R.string.ui_notebook_read_ready))
            check(page.findViewWithTag<View>("notebook:committed").visibility == if (draft) View.GONE else View.VISIBLE)
            check(page.findViewWithTag<View>("notebook:draft-body").visibility == if (draft) View.VISIBLE else View.GONE)
            if (draft) {
                check(page.findViewWithTag<EditText>("notebook:editor").text.toString() == "合成未保存草稿：\n" + prose)
                check(page.findViewWithTag<EditText>("notebook:reason-editor").text.toString() == "合成修改理由：今天更适合逐件完成。")
                check(page.hasUnsavedChanges() && page.findViewWithTag<View>("notebook:save").isEnabled)
            }
        }, close = { page.setForeground(false); page.release() })
    }

    private fun groups() = listOf(
        JSONObject().put("group_id", "SYNTHETIC_GROUP_A").put("display_name", "创作协作与长期项目讨论成员")
            .put("soft_prompt_description", "合成说明：一起讨论作品与长期项目，记录明确的协作边界，不把认识关系当作额外授权。")
            .put("hard_permissions", JSONArray(listOf("workspace.write", "group.membership.assign"))).put("group_revision", 4),
        JSONObject().put("group_id", "SYNTHETIC_GROUP_B").put("display_name", "日常交流")
            .put("soft_prompt_description", "合成说明：普通交流成员。")
            .put("hard_permissions", JSONArray()).put("group_revision", 2),
        JSONObject().put("group_id", "SYNTHETIC_GROUP_C").put("display_name", "临时协作")
            .put("soft_prompt_description", "合成说明：这次共同任务的协作者。")
            .put("hard_permissions", JSONArray(listOf("workspace.write"))).put("group_revision", 1),
    )

    private fun socialCase(context: Context, profile: UiDisplayProfile, name: String,
        dataset: String): ObjectCompositionCase {
        val groupRecords = groups()
        val people = listOf(
            JSONObject().put("person_id", "SYNTHETIC_PERSON_A").put("display_name", "合成长中文姓名与跨语言协作伙伴 Alex")
                .put("permission_group_id", "SYNTHETIC_GROUP_A").put("relationship_revision", 3).put("protected", false),
            JSONObject().put("person_id", "SYNTHETIC_PERSON_B").put("display_name", "合成受保护成员")
                .put("permission_group_id", "SYNTHETIC_GROUP_B").put("relationship_revision", 2).put("protected", true),
        )
        val page = SocialGovernancePage(context, profile, { operation, payload, reply ->
            when (operation) {
                "snapshot" -> reply(JSONObject().put("governance_revision", 8).put("person_id", "SYNTHETIC_CURRENT_PERSON")
                    .put("groups", JSONObject().put("records", JSONArray(groupRecords)))
                    .put("assignable_permissions", JSONArray(listOf("workspace.write", "group.membership.assign", "system.settings"))), null)
                "page" -> {
                    check(payload.getInt("limit") in 1..32)
                    val values = when (payload.getString("dataset")) {
                        "groups" -> groupRecords
                        "persons" -> people
                        else -> emptyList()
                    }
                    reply(JSONObject().put("records", JSONArray(values)).put("total", values.size), null)
                }
                else -> error("fixture_must_not_write")
            }
        }, { SCOPE })
        return ObjectCompositionCase(name, page, open = {
            page.project(SCOPE)
            if (dataset != "groups") page.findViewWithTag<View>("social:tab:$dataset").performClick()
            val key = if (dataset == "groups") "SYNTHETIC_GROUP_A" else "SYNTHETIC_PERSON_A"
            val subject = page.findViewWithTag<View>("social:row-open:$key")
            val tool = page.findViewWithTag<View>(if (dataset == "groups") "social:group-menu:$key" else "social:person-assign:$key")
            check(subject.parent === tool.parent)
            check(hasText(subject, if (dataset == "groups") groupRecords.first().getString("display_name") else people.first().getString("display_name")))
            check(page.findViewWithTag<View>("social:row-detail:$key").visibility == View.GONE)
        }, close = { page.release() })
    }

    private fun relationships() = listOf(
        JSONObject().put("record_id", "SYNTHETIC_RELATIONSHIP_A").put("person_id", "SYNTHETIC_PERSON_A")
            .put("person_label", "合成长中文姓名与跨语言协作伙伴 Alex")
            .put("long_term_summary", prose + "\n\n" + prose)
            .put("objective_identity_attributes", JSONObject().put("name", "合成姓名").put("unknown_extra_key", "保留的未知字段"))
            .put("beichen_relationship", JSONObject().put("objective_relationships", JSONArray(listOf("合成协作伙伴")))
                .put("subjective_relationships", JSONArray(listOf("合成：相处自然"))).put("subjective_affinity", 3))
            .put("version", 4).put("modified_at", "2026-10-15T09:30:00Z"),
        JSONObject().put("record_id", "SYNTHETIC_RELATIONSHIP_B").put("person_id", "SYNTHETIC_PERSON_B")
            .put("person_label", "合成讨论伙伴").put("long_term_summary", "合成摘要：一起讨论阅读和最近的创作。")
            .put("version", 2).put("modified_at", "2026-10-14T10:10:00Z"),
        JSONObject().put("record_id", "SYNTHETIC_RELATIONSHIP_C").put("person_id", "SYNTHETIC_PERSON_C")
            .put("person_label", "合成临时协作者").put("long_term_summary", "合成摘要：在这次任务中认识，其他属性尚未确认。")
            .put("version", 1).put("modified_at", "2026-10-13T11:20:00Z"),
    )

    private fun memoryCase(context: Context, profile: UiDisplayProfile, name: String,
        detail: Boolean = false, empty: Boolean = false): ObjectCompositionCase {
        val records = if (empty) emptyList() else relationships()
        val page = MemoryBrowserPage(context, profile, { operation, payload, reply ->
            when (operation) {
                "business_query" -> {
                    check(payload.getInt("limit") == 10)
                    reply(JSONObject().put("records", JSONArray(records)).put("total", records.size).put("next_offset", JSONObject.NULL), null)
                }
                "business_get" -> {
                    check(payload.getInt("byte_offset") == 0)
                    val record = records.first { it.getString("record_id") == payload.getString("record_id") }
                    val chunk = record.toString(); val bytes = chunk.toByteArray(Charsets.UTF_8).size
                    check(bytes in 1..32768)
                    reply(JSONObject().put("dataset", payload.getString("dataset")).put("record_id", record.getString("record_id"))
                        .put("modified_at", record.getString("modified_at")).put("byte_offset", 0)
                        .put("chunk_text", chunk).put("chunk_bytes", bytes).put("total_bytes", bytes).put("next_offset", JSONObject.NULL), null)
                }
                else -> error("fixture_must_not_write")
            }
        }, { SCOPE }, onProjectionFailure = { throw it }, socialOnly = true)
        return ObjectCompositionCase(name, page, open = {
            page.project(SCOPE); page.setForeground(true)
            if (empty) {
                check(hasText(page, context.getString(R.string.ui_memory_empty)))
                check(page.findViewWithTag<View>("memory-browser:record:SYNTHETIC_RELATIONSHIP_A") == null)
            } else {
                check(page.findViewWithTag<View>("memory-browser:record:SYNTHETIC_RELATIONSHIP_A") != null)
                check(hasText(page, records.first().getString("person_label")))
            }
            if (detail) page.findViewWithTag<View>("memory-browser:record:SYNTHETIC_RELATIONSHIP_A").performClick()
            if (detail) check(hasText(page, records.first().getString("long_term_summary")))
            check(page.findViewWithTag<View>("memory-browser:list-tools").visibility == if (detail) View.GONE else View.VISIBLE)
            check(page.findViewWithTag<View>("memory-browser:detail-navigation").visibility == if (detail) View.VISIBLE else View.GONE)
        }, close = { page.setForeground(false); page.release() })
    }
}
