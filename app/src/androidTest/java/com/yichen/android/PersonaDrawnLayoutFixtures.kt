package com.yichen.android

import android.content.Context
import android.app.AlertDialog
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Actual Views with literal persona/display ports. No identity, prompt injection, storage, or model. */
internal object PersonaDrawnLayoutFixtures {
    private const val SCOPE = "SYNTHETIC_DRAWN_PERSONA_SCOPE"
    private const val REMARK = "仅给用户看的合成备注，不进入人格候选或提示词。"
    private val prose = "合成人格提示词：先理解问题的实际边界，区分已经验证的事实和需要进一步确认的假设。" +
        "保留独立判断，也给对方留下表达完整想法的空间。处理长内容时逐项阅读，不为了填满界面而省略正文。"

    fun cases(context: Context, profile: UiDisplayProfile): List<ObjectCompositionCase> = listOf(
        create(context, profile, "persona_drawn_default"),
        create(context, profile, "persona_drawn_long", long = true),
        create(context, profile, "persona_drawn_display_failure", failSave = true),
        create(context, profile, "persona_modes_pool", long = true, modePool = true),
    )

    private fun create(context: Context, profile: UiDisplayProfile, name: String,
        long: Boolean = false, failSave: Boolean = false, modePool: Boolean = false): ObjectCompositionCase {
        var scope = SCOPE
        var reads = 0
        var saves = 0
        var governanceWrites = 0
        var remoteRevision = 2L
        var remoteBirthday = "2000-01-02"
        var remoteRemark = if (long) REMARK.repeat(5) else REMARK
        var saveFailure: String? = "mobile.persona_display.publication_unknown"
        var createUnknown = false
        var holdCreate = false
        var heldCreate: ((JSONObject?, String?) -> Unit)? = null
        var lateRead: ((JSONObject?, String?) -> Unit)? = null
        var holdRead = false
        val events = mutableListOf<String>()
        fun projection() = JSONObject().put("revision", remoteRevision).put("values", JSONObject()
            .put("birthday", remoteBirthday).put("remark", remoteRemark))
        fun accepted() = JSONObject().put("proposal_id", "SYNTHETIC_ACCEPTED_$governanceWrites").put("state", "pending")
        val page = PersonaPage(context, profile, { operation, payload, reply ->
            when (operation) {
                "snapshot" -> reply(snapshot(long), null)
                "proposals" -> reply(JSONObject().put("records", JSONArray()).put("total", 0), null)
                "create" -> {
                    check(failSave && payload.getString("reason").isNotBlank())
                    val basic = payload.getJSONObject("basic_persona")
                    check(!basic.has("display_info") && !basic.has("birthday") && !basic.has("remark"))
                    check(!basic.toString().contains("SYNTHETIC_DISPLAY_"))
                    governanceWrites++; events.add("create")
                    if (holdCreate) heldCreate = reply
                    else if (createUnknown) reply(null, "component.operation_failed") else reply(accepted(), null)
                }
                else -> error("fixture_must_not_write_persona:$operation")
            }
        }, { scope }, displayInvoke = { operation, payload, reply ->
            when (operation) {
                "read" -> {
                    check(payload.length() == 0)
                    reads++
                    if (holdRead) lateRead = reply else reply(projection(), null)
                }
                "save" -> {
                    saves++
                    events.add("display-save")
                    check(failSave && payload.getLong("expected_revision") == remoteRevision)
                    check(payload.getJSONObject("values").keys().asSequence().toSet() == setOf("birthday", "remark"))
                    check(payload.getJSONObject("values").getString("birthday") == "2001-03-04")
                    check(payload.getJSONObject("values").getString("remark").startsWith("SYNTHETIC_DISPLAY_"))
                    if (saveFailure != null) reply(null, saveFailure) else {
                        remoteRevision++
                        remoteBirthday = payload.getJSONObject("values").getString("birthday")
                        remoteRemark = payload.getJSONObject("values").getString("remark")
                        reply(projection(), null)
                    }
                }
                else -> error("unexpected_synthetic_display_operation:$operation")
            }
        })
        fun <T : View> find(key: String): T = checkNotNull(page.findViewWithTag("persona:$key"))
        fun contains(root: View, target: View): Boolean = root === target || root is ViewGroup &&
            (0 until root.childCount).any { contains(root.getChildAt(it), target) }
        fun assertOwnership() {
            val identity = find<View>("identity")
            check(contains(identity, find("avatar-preview")))
            check(contains(identity, find("name")) && contains(identity, find("display-birthday")) && contains(identity, find("display-remark")))
            check(!contains(identity, find("personality")))
            check(find<EditText>("personality").parent === identity.parent)
            val table = find<LinearLayout>("mode-table")
            check(table.childCount == if (long) 3 else 1)
            val row = find<LinearLayout>("mode-row:1")
            check(row.orientation == LinearLayout.HORIZONTAL)
            check(contains(find("mode-identity:1"), find("mode-title:1")))
            check(contains(find("mode-content:1"), find("mode-prompt:1")))
            check(find<View>("mode-remove:1").visibility == View.GONE)
            val basic = checkNotNull(page.checkpoint()).getJSONObject("basic_persona")
            check(!basic.has("birthday") && !basic.has("remark") && !basic.has("display_info"))
            check(!basic.getJSONObject("appearance").has("birthday") && !basic.getJSONObject("appearance").has("remark"))
            check(!basic.toString().contains(REMARK) && !basic.toString().contains("SYNTHETIC_DISPLAY_"))
            check(page.findViewWithTag<View>("persona:display-save") == null && page.findViewWithTag<View>("persona:display-reload") == null)
            check(page.findViewWithTag<View>("persona:display-status") == null)
            check(find<TextView>("display-birthday-caption").text.toString() == "生日（不计入提示词，仅便于用户记忆用）")
            check(find<TextView>("display-remark-caption").text.toString() == "备注（不计入提示词，仅便于用户记忆用）")
        }
        return ObjectCompositionCase(name, page, open = {
            page.project(scope)
            check(reads == 1 && saves == 0)
            check(find<EditText>("name").text.toString() == "北辰 · 合成样本")
            check(find<EditText>("display-birthday").text.toString() == "2000-01-02")
            check(find<EditText>("display-remark").text.toString() == if (long) REMARK.repeat(5) else REMARK)
            check(find<EditText>("personality").text.toString() == if (long) List(45) { prose }.joinToString("\n\n") else prose)
            val personality = find<EditText>("personality")
            val eightLineMinimum = personality.lineHeight * 8 + personality.compoundPaddingTop + personality.compoundPaddingBottom
            // TextView.minHeight selects pixel mode, so getMinLines() then reports -1.
            check(personality.minHeight >= eightLineMinimum && personality.maxLines >= 16) {
                "fixture_personality_minimum:minHeight=${personality.minHeight},eightLines=$eightLineMinimum," +
                    "minLines=${personality.minLines},maxLines=${personality.maxLines}"
            }
            check(find<TextView>("create").text.toString() == "保存" && governanceWrites == 0)
            assertOwnership()
            if (modePool) {
                fun ids(): List<Int> = page.checkpoint()!!.getJSONObject("basic_persona").getJSONArray("work_modes").let { values ->
                    (0 until values.length()).map { values.getJSONObject(it).getInt("mode_id") }
                }
                check(find<View>("mode-add").performClick())
                check(ids() == listOf(1, 3, 7, 2)) { "fixture_persona_smallest_free_mode_not_reused" }
                fun delete(id: Int) {
                    check(find<View>("mode-remove:$id").performClick())
                    val field = PersonaPage::class.java.getDeclaredField("dialog").apply { isAccessible = true }
                    val dialog = field.get(page) as AlertDialog
                    check(dialog.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
                }
                delete(2)
                check(governanceWrites == 0 && saves == 0) { "fixture_persona_mode_draft_wrote_business" }
            }
            if (failSave) {
                find<EditText>("display-birthday").setText("2001-03-04")
                find<EditText>("display-remark").setText("SYNTHETIC_DISPLAY_DRAFT")
                check(!page.checkpoint()!!.getBoolean("dirty"))
                check(find<View>("create").isEnabled && find<View>("create").performClick())
                check(saves == 1 && governanceWrites == 0 && !find<View>("create").isEnabled)
                check(!find<TextView>("status").text.contains("已保存"))
                val retained = page.checkpoint()!!
                check(retained.getJSONObject("display_info").getBoolean("dirty"))
                check(retained.getJSONObject("display_info").getBoolean("read_required"))
                page.release(); page.project(scope, retained)
                check(reads == 1 && saves == 1 && !find<View>("create").isEnabled)
                check(find<EditText>("display-remark").text.toString() == "SYNTHETIC_DISPLAY_DRAFT")
                remoteRevision = 3L
                check(find<View>("refresh").performClick())
                check(reads == 2 && find<View>("create").isEnabled)
                check(find<EditText>("display-remark").text.toString() == "SYNTHETIC_DISPLAY_DRAFT")
                saveFailure = null
                check(find<View>("create").performClick())
                check(saves == 2 && governanceWrites == 0 && remoteRevision == 4L)
                check(find<EditText>("display-birthday").text.toString() == "2001-03-04")
                check(find<EditText>("display-remark").text.toString() == "SYNTHETIC_DISPLAY_DRAFT")
                check(!page.checkpoint()!!.getJSONObject("display_info").getBoolean("dirty"))
                assertOwnership()

                find<EditText>("name").setText("合成新名字")
                find<EditText>("reason").setText("合成人格修改理由")
                find<EditText>("display-remark").setText("SYNTHETIC_DISPLAY_MIXED")
                holdCreate = true; saveFailure = "mobile.persona_display.save_failed"
                check(find<View>("create").performClick())
                check(governanceWrites == 1 && saves == 2)
                check(listOf("name", "personality", "display-birthday", "display-remark", "create")
                    .all { !find<View>(it).isEnabled })
                check(page.checkpoint()!!.getBoolean("create_unknown"))
                checkNotNull(heldCreate).invoke(accepted(), null); holdCreate = false
                check(events.takeLast(2) == listOf("create", "display-save"))
                check(saves == 3 && governanceWrites == 1)
                check(!page.checkpoint()!!.getBoolean("dirty") && !page.checkpoint()!!.getBoolean("create_unknown"))
                check(page.checkpoint()!!.getString("submitted_proposal_id") == "SYNTHETIC_ACCEPTED_1")
                check(find<TextView>("status").text.contains("人格提案已提交") && find<TextView>("status").text.contains("未保存"))
                val partial = page.checkpoint()!!
                page.release(); page.project(scope, partial)
                check(find<EditText>("display-remark").text.toString() == "SYNTHETIC_DISPLAY_MIXED")
                check(!page.checkpoint()!!.getBoolean("dirty"))
                saveFailure = null
                check(find<View>("create").performClick())
                check(governanceWrites == 1 && saves == 4 && remoteRevision == 5L)

                find<EditText>("personality").setText(prose + "合成新改动")
                find<EditText>("reason").setText("合成第二次修改理由")
                find<EditText>("display-remark").setText("SYNTHETIC_DISPLAY_CORE_UNKNOWN")
                createUnknown = true
                check(find<View>("create").performClick())
                check(governanceWrites == 2 && saves == 4 && !find<View>("create").isEnabled)
                find<EditText>("display-remark").setText("SYNTHETIC_DISPLAY_CORE_UNKNOWN_EDIT")
                find<View>("create").performClick()
                check(governanceWrites == 2 && saves == 4 && page.checkpoint()!!.getBoolean("create_unknown"))

                page.release(); scope = "SYNTHETIC_DRAWN_PERSONA_SCOPE_B"; holdRead = true
                page.project(scope)
                val oldRead = checkNotNull(lateRead)
                check(listOf("name", "personality", "display-birthday", "display-remark", "create")
                    .all { !find<View>(it).isEnabled })
                page.release(); scope = "SYNTHETIC_DRAWN_PERSONA_SCOPE_C"; holdRead = false
                page.project(scope)
                oldRead(JSONObject().put("revision", 99).put("values", JSONObject()
                    .put("birthday", "1999-01-01").put("remark", "SYNTHETIC_STALE_REPLY")), null)
                check(find<EditText>("display-remark").text.toString() == "SYNTHETIC_DISPLAY_MIXED")
                check(page.checkpoint()!!.getJSONObject("display_info").getLong("revision") == 5L)
                find<EditText>("display-birthday").setText("2001-03-04")
                find<EditText>("display-remark").setText("SYNTHETIC_DISPLAY_DRAFT")
                saveFailure = "mobile.persona_display.save_failed"
                check(find<View>("create").performClick() && saves == 5 && governanceWrites == 2)
                check(find<EditText>("display-remark").text.toString() == "SYNTHETIC_DISPLAY_DRAFT")
                assertOwnership()
            }
        }, close = { page.release() }, verify = {
            val table = find<LinearLayout>("mode-table")
            for (index in 0 until table.childCount) {
                val row = table.getChildAt(index) as LinearLayout
                val id = row.tag.toString().substringAfterLast(':').toInt()
                val remove = find<View>("mode-remove:$id")
                val header = find<LinearLayout>("mode-header:$id")
                check(remove.parent === header && header.orientation == LinearLayout.HORIZONTAL)
                if (id != 1) {
                    check(remove.width >= (profile.touchTarget * context.resources.displayMetrics.density).toInt())
                    check(remove.width - remove.paddingLeft - remove.paddingRight <= (17 * context.resources.displayMetrics.density).toInt())
                    check(header.bottom <= find<View>("mode-title:$id").top) { "fixture_persona_mode_remove_below_title" }
                }
            }
            if (modePool) {
                // AlertDialog delivers the confirmed delete on the main queue, before this verification phase.
                check(page.findViewWithTag<View>("persona:mode-row:2") == null) { "fixture_persona_confirmed_delete_not_applied" }
                check(find<View>("mode-add").performClick())
                val modes = page.checkpoint()!!.getJSONObject("basic_persona").getJSONArray("work_modes")
                val ids = (0 until modes.length()).map { modes.getJSONObject(it).getInt("mode_id") }
                check(ids == listOf(1, 3, 7, 2)) { "fixture_persona_deleted_id_not_reused:$ids" }
                check(governanceWrites == 0 && saves == 0)
            }
        })
    }

    private fun snapshot(long: Boolean) = JSONObject().put("expected_base_revision", 7L)
        .put("appearance", JSONObject().put("ai_name", "北辰 · 合成样本").put("avatar_data_url", JSONObject.NULL))
        .put("personality", if (long) List(45) { prose }.joinToString("\n\n") else prose)
        .put("work_modes", JSONArray().put(JSONObject().put("mode_id", 1).put("title", "日常模式")
            .put("prompt", if (long) List(15) { prose }.joinToString("\n") else ""))
            .apply {
                if (long) {
                    put(JSONObject().put("mode_id", 3).put("title", "专注工作与复杂问题核查")
                        .put("prompt", List(18) { prose }.joinToString("\n")))
                    put(JSONObject().put("mode_id", 7).put("title", "创作讨论")
                        .put("prompt", "合成状态提示词：按用户明确的创作目标展开。"))
                }
            })
        .put("work_mode_selection", JSONObject().put("mode_id", if (long) 3 else 1))
}
