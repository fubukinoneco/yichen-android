package com.yichen.android

import android.app.AlertDialog
import android.app.Instrumentation
import android.content.pm.ApplicationInfo
import android.net.Uri
import android.os.Build
import android.os.Looper
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.Switch
import android.widget.TextView
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.nio.CharBuffer
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Device-only checks on the authenticated, labelled 0.2.2 upgrade install. */
internal object Verification022Ui {
    private const val ACCOUNT = "labelled-upgrade-retention"
    private const val NONCE = "10f71e865c2649558aaf061e32c1c633"
    private const val USER_SKILL = "test.android.retention.enabled_output"
    private const val SKILL_VERSION = "1.0.0"
    private const val HISTORY_ROWS = 256
    private val OFFICIAL_SKILLS = setOf(
        "beichen.skill.authoring_guide", "beichen.xingshi.operating_guide",
        "beichen.android.phone_control_guide", "yichen.framework.operating_guide",
        "beichen.hub.operating_guide", "beichen.data_chart.design", "beichen.multimedia.read",
    )

    fun run(instrumentation: Instrumentation, activity: MainActivity, runCorrectAdmin: Boolean = false): JSONObject =
        Probe(instrumentation, activity).run(runCorrectAdmin)

    fun runD2(instrumentation: Instrumentation, activity: MainActivity, runCorrectAdmin: Boolean = false): JSONObject =
        Probe(instrumentation, activity).runD2(runCorrectAdmin)

    fun runFreshD2(instrumentation: Instrumentation, activity: MainActivity): JSONObject =
        Probe(instrumentation, activity).runFreshD2()

    private class Probe(private val instrumentation: Instrumentation, private val activity: MainActivity) {
        private var stage = "fixture"
        private lateinit var owner: Any
        private lateinit var scope: String

        fun run(runCorrectAdmin: Boolean): JSONObject {
            val report = JSONObject().put("test_only", true).put("passed", false)
            try {
                verifyFixture()
            } catch (_: Exception) {
                return report.put("fixture_verified", false)
                    .put("D2", unrun()).put("F2", unrun())
            }
            val d2 = gate { skill(it, runCorrectAdmin) }
            val f2 = gate(::conversation)
            return report.put("fixture_verified", true).put("D2", d2).put("F2", f2)
                .put("passed", d2.getBoolean("passed") && f2.getBoolean("passed"))
        }

        fun runD2(runCorrectAdmin: Boolean): JSONObject {
            try { verifyFixture() }
            catch (_: Exception) { return unrun().put("fixture_verified", false) }
            return gate { skill(it, runCorrectAdmin) }.put("fixture_verified", true).put("test_only", true)
        }

        fun runFreshD2(): JSONObject = gate { report ->
            stage = "fresh_d2_sandbox"
            check(instrumentation is AttachmentSendReopenInstrumentation && Build.HARDWARE in setOf("ranchu", "goldfish"))
            check((activity.applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0)
            main {
                owner = checkNotNull(field(activity, "owner"))
                check(!identity().optBoolean("authenticated") && identity().getJSONArray("local_identities").length() == 0)
                StartupPermissionTestSupport.chooseLaterIfShown(activity)
            }
            val account = "skill-d2-" + UUID.randomUUID().toString().take(8)
            val password = ("LABELLED device-only " + UUID.randomUUID()).toCharArray()
            try {
                await("fresh_d2_registration", 45_000) {
                    val accountInput = input("identity:account") ?: return@await false
                    val submit = tagged("identity:submit")?.takeIf { it.isEnabled } ?: return@await false
                    accountInput.setText(account)
                    checkNotNull(input("identity:name")).setText("LABELLED D2 fixture")
                    checkNotNull(input("identity:password")).setText(CharBuffer.wrap(password))
                    checkNotNull(input("identity:password-confirm")).setText(CharBuffer.wrap(password))
                    press(submit)
                    true
                }
            } finally {
                password.fill('\u0000')
            }
            await("fresh_d2_backup_pending", 60_000) {
                val state = identity()
                state.optBoolean("backup_confirmation_required") && state.getJSONArray("local_identities").let {
                    it.length() == 1 && it.getJSONObject(0).getString("account_name") == account
                }
            }
            val backup = File.createTempFile("skill-d2-", ".yid", activity.cacheDir)
            try {
                main { call(owner, "backupIdentity", Uri.fromFile(backup), identity()) }
                await("fresh_d2_authenticated", 60_000) {
                    val state = identity()
                    state.optBoolean("authenticated") && state.optBoolean("formal_ready") &&
                        !state.optBoolean("backup_confirmation_required") && !state.getJSONObject("remembered_login").optBoolean("enabled")
                }
            } finally {
                check(backup.delete())
            }
            main {
                scope = identity().getString("auth_session_id")
                check(scope.isNotBlank())
                assertScope()
                StartupPermissionTestSupport.chooseLaterIfShown(activity)
            }
            seedReadOnlySkill()
            report.put("fixture_verified", true).put("fresh_identity_registered", true)
                .put("identity_export_copy_removed", true).put("fixture_skill_memory_only", true)
                .put("native_password_bridge", true)
            skill(report, runCorrectAdmin = false)
        }.put("test_only", true)

        private fun seedReadOnlySkill() {
            val python = Python.getInstance()
            stage = "fresh_d2_prepare_local"
            python.getModule("android_bridge").callAttr("prepare_local", File(activity.filesDir, "beichen").absolutePath)
            stage = "fresh_d2_read_only_skill_fixture"
            val namespace = python.getModule("builtins").callAttr("dict")
            python.getModule("builtins").callAttr("exec", """
def seed(skill_id, session_id):
    import android_bridge as bridge
    from core.beichen_hub.contracts import AbilityProtocol, ProtocolNode, ProtocolNodeType, sequence_canonical_hash

    owner = bridge._require_owner()
    if not owner.local_only or owner.formal_host.scope.auth_session_id != session_id:
        raise RuntimeError("d2_synthetic_local_scope_required")
    activation = owner.app.sequence_activation_owner
    skill = AbilityProtocol(protocol_id=skill_id, protocol_name="LABELLED D2 fixture", version="1.0.0",
        description="Test-only catalog entry, never invoked", entry_node="out",
        nodes=[ProtocolNode(node_id="out", node_type=ProtocolNodeType.OUTPUT, title="LABELLED D2 output")])
    digest = sequence_canonical_hash(skill.model_dump(mode="json"))
    head = {"protocol_id": skill_id, "version": skill.version, "definition_hash": digest,
            "state": "enabled", "revision": 1}
    with activation.store.lock:
        if skill_id in activation.store.heads or any(not activation._bundled(key) for key in activation.store.heads):
            raise RuntimeError("d2_existing_user_activation_heads")
        activation.store.protocols[(skill_id, skill.version, digest)] = skill
        activation.store.heads[skill_id] = head
        activation._sync_catalog(head)
""".trimIndent(), namespace)
            namespace.callAttr("get", "seed").callAttr("__call__", USER_SKILL, scope)
        }

        private fun unrun() = JSONObject().put("passed", false).put("failure_stage", "synthetic_fixture_required")

        private fun gate(action: (JSONObject) -> Unit): JSONObject {
            val evidence = JSONObject().put("passed", false)
            try {
                action(evidence)
                evidence.put("passed", true)
            } catch (failure: Exception) {
                val cause = generateSequence<Throwable>(failure) { it.cause }.last()
                evidence.put("failure_stage", stage).put("failure_type", cause.javaClass.simpleName)
                if (stage == "fresh_d2_read_only_skill_fixture") {
                    Regex("d2_(synthetic_local_scope_required|existing_user_activation_heads)")
                        .find(cause.message.orEmpty())?.let { evidence.put("failure_code", it.value) }
                }
                if (cause is NoSuchElementException && cause.message == "Key 2 is missing in the map." &&
                    cause.stackTrace.any { it.className == "com.yichen.android.UiDisplayProfile" && it.methodName == "spacing" } &&
                    cause.stackTrace.any { it.className == "com.yichen.android.SkillPage" && it.methodName == "label" }) {
                    evidence.put("failure_code", "skill_page_spacing_key_2_missing")
                }
            }
            return evidence
        }

        private fun verifyFixture() {
            check(Looper.myLooper() != Looper.getMainLooper())
            check(instrumentation is AttachmentSendReopenInstrumentation && Build.HARDWARE in setOf("ranchu", "goldfish"))
            val install = activity.packageManager.getPackageInfo(activity.packageName, 0)
            check(install.versionName == "0.2.2" && install.longVersionCode == 85L)
            val fixture = File(activity.filesDir, "instrumentation-upgrade-retention/$NONCE")
            val baseline = JSONObject(File(fixture, "baseline.json").readText(Charsets.UTF_8))
            check(baseline.getString("nonce") == NONCE &&
                baseline.getJSONObject("enabled_private_sequence").getString("protocol_id") == USER_SKILL)
            main {
                owner = checkNotNull(field(activity, "owner"))
                val identity = identity()
                val local = identity.getJSONArray("local_identities")
                val original = baseline.getJSONObject("identity")
                check(!activity.isFinishing && !activity.isDestroyed && identity.optBoolean("formal_ready") &&
                    identity.optBoolean("authenticated") && identity.optString("auth_method") == "password" &&
                    local.length() == 1 && local.getJSONObject(0).getString("account_name") == ACCOUNT &&
                    listOf("formal_person_id", "identity_directory", "workspace_database_key").all {
                        original.getString(it).isNotBlank() && identity.getString(it) == original.getString(it)
                    })
                scope = identity.getString("auth_session_id")
                check(scope.isNotBlank())
            }
        }

        private fun skill(report: JSONObject, runCorrectAdmin: Boolean) {
            stage = "skill_before_navigation_chat"
            chat()
            val started = SystemClock.elapsedRealtime()
            stage = "native_skill_route_open"
            main { call(activity, "navigate", "skill") }
            report.put("navigation_entry", "native_skill_route")
            await("sequence_skill_branch_ready", 45_000) { tagged("skill:branch:skills")?.isEnabled == true }
            main { click("skill:branch:skills") }
            await("skill_sources_visible") { tagged("skill:branch:skills:source:user") != null }
            main {
                click("skill:branch:skills:source:official")
                click("skill:branch:skills:source:user")
            }
            await("skill_catalog_visible", 45_000) {
                tagged("page:skill") != null && input("skill:search")?.isEnabled == true &&
                    skillRows().containsAll(OFFICIAL_SKILLS + USER_SKILL)
            }
            report.put("open_catalog_ms", SystemClock.elapsedRealtime() - started)
                .put("official_entries_rendered", OFFICIAL_SKILLS.size)

            val queries = listOf("beichen.skill.authoring_guide", "LABELLED-no-such-skill-022", USER_SKILL)
            val startSearch = SystemClock.elapsedRealtime()
            for (query in queries) {
                main {
                    val search = checkNotNull(input("skill:search"))
                    val previousRows = skillRows()
                    for (edit in listOf("beichen", "beichen.android", query)) search.setText(edit)
                    check(skillRows() == previousRows)
                }
                val expected = if (query.startsWith("LABELLED")) emptySet() else setOf(query)
                await("skill_latest_search") {
                    input("skill:search")?.text?.toString() == query && skillRows() == expected
                }
            }
            report.put("rapid_edit_bursts", queries.size).put("latest_search_won", true)
                .put("previous_results_held_during_burst", true)
                .put("search_bursts_ms", SystemClock.elapsedRealtime() - startSearch)

            stage = "skill_read_initial_head"
            val before = skillHead()
            check(before.enabled && before.registered)
            val detail = openSkillDetail(true)
            val wrong = credential(detail, R.string.skill_disable)
            stage = "wrong_password_submit"
            main { submit(wrong, "LABELLED-022-deliberately-incorrect") }
            await("wrong_password_retry_controls") {
                dialog("credentialDialog") == null && dialog("detailDialog") === detail &&
                    wrong.input.text.isEmpty() && textPresent(detail, R.string.skill_lifecycle_authorization_failed) &&
                    skillSwitch(detail)?.let { it.isChecked && it.isEnabled } == true &&
                    descendants(detail.window!!.decorView).any {
                        it.isShown && it.isEnabled && it.contentDescription?.toString() == activity.getString(R.string.skill_remove)
                    }
            }
            stage = "wrong_password_unchanged_head"
            check(skillHead() == before)
            report.put("wrong_password_rejected", true).put("wrong_password_head_unchanged", true)
            val retry = credential(detail, R.string.skill_disable)
            stage = "retry_blank_password_field"
            main { check(retry.input !== wrong.input && retry.input.text.isEmpty()) }
            report.put("retry_reopened_same_detail_with_empty_input", true)
                .put("correct_password_attempted", false)

            if (!runCorrectAdmin) {
                main { press(retry.dialog.getButton(AlertDialog.BUTTON_NEGATIVE)) }
                report.put("correct_password_not_run", true)
                return
            }

            val password = fixturePassword()
            try {
                stage = "correct_password_retry_submit"
                check(!password.contentEquals("LABELLED-022-deliberately-incorrect".toCharArray()))
                report.put("correct_password_attempted", true)
                main { submit(retry, CharBuffer.wrap(password)) }
                await("correct_password_disabled_in_ui") { dialog("detailDialog") == null && rowEnabled(false) }
                stage = "correct_password_disabled_head"
                check(skillHead() == before.copy(enabled = false, registered = false, revision = before.revision + 1))
                report.put("correct_password_disabled_exact_skill", true)
            } finally {
                try {
                    if (report.getBoolean("correct_password_attempted")) {
                        cleanup(report, "skill_restore") { restoreSkill(report, before, password) }
                    }
                } finally {
                    password.fill('\u0000')
                }
            }
        }

        private data class SkillHead(val enabled: Boolean, val registered: Boolean, val hash: String, val revision: Long)

        private fun skillHead(): SkillHead {
            main { assertScope() }
            val payload = JSONObject().put("skill_id", USER_SKILL).put("expected_source", "user")
                .put("expected_version", SKILL_VERSION)
            val raw = JSONObject(Python.getInstance().getModule("android_bridge")
                .callAttr("component_invoke", "skill", "skill.definition", payload.toString()).toString())
            val head = raw.getJSONObject("lifecycle")
            val state = head.getString("state")
            val hash = head.getString("definition_hash")
            check(raw.getString("skill_id") == USER_SKILL && raw.getString("source") == "user" &&
                head.getString("skill_id") == USER_SKILL && head.getString("version") == SKILL_VERSION &&
                head.getBoolean("manageable") && head.getBoolean("definition_available") &&
                head.getBoolean("history_preserved") && state in setOf("enabled", "disabled") &&
                raw.getString("state") == state && raw.getString("definition_hash") == hash &&
                hash.matches(Regex("[0-9a-f]{64}")))
            return SkillHead(state == "enabled", head.getBoolean("registered"), hash, head.getLong("revision"))
        }

        private fun restoreSkill(report: JSONObject, before: SkillHead, password: CharArray) {
            await("skill_restore_write_settled") { field(checkNotNull(field(activity, "skillPage")), "writing") == null }
            val after = skillHead()
            if (after != before) {
                check(after == before.copy(enabled = false, registered = false, revision = before.revision + 1))
                // Reopen only from an exact disabled readback; never repeat an unknown write.
                if (!main { rowEnabled(false) }) {
                    main { click("skill:refresh") }
                    await("skill_restore_fresh_disabled_ui") { rowEnabled(false) }
                }
                val restore = credential(openSkillDetail(false), R.string.skill_enable)
                main { submit(restore, CharBuffer.wrap(password)) }
                await("skill_restore_enabled_in_ui") { dialog("detailDialog") == null && rowEnabled(true) }
                stage = "skill_restore_exact_head"
                check(skillHead() == before.copy(revision = before.revision + 2))
            }
            report.put("original_skill_enabled_state_restored", true)
                .put("lifecycle_revision_delta", if (after == before) 0 else 2)
        }

        private fun fixturePassword(): CharArray {
            stage = "labelled_fixture_password"
            val assignment = instrumentation.context.assets.open("upgrade_retention_probe.py").bufferedReader().use {
                it.lineSequence().single { line -> line.startsWith("PASSWORD = ") }.removePrefix("PASSWORD = ")
            }
            return JSONArray("[$assignment]").getString(0).toCharArray().also { check(it.size in 1..256) }
        }

        private fun skillRows() = descendants(checkNotNull(tagged("skill:page"))).mapNotNull {
            (it.tag as? String)?.takeIf { tag -> it.isShown && tag.startsWith("skill:entry:") }?.removePrefix("skill:entry:")
        }.toSet()

        private fun rowEnabled(enabled: Boolean): Boolean {
            val row = tagged("skill:entry:$USER_SKILL") ?: return false
            val state = activity.getString(if (enabled) R.string.sequence_management_enabled else R.string.sequence_management_disabled)
            return descendants(row).filterIsInstance<TextView>().any { it.isShown && it.text.toString() == state }
        }

        private fun openSkillDetail(enabled: Boolean): AlertDialog {
            stage = "skill_open_detail"
            main { click("skill:entry:$USER_SKILL") }
            await("skill_detail_loaded") {
                dialog("detailDialog")?.let { detail ->
                    skillSwitch(detail)?.let { it.isEnabled && it.isChecked == enabled } == true &&
                        textPresent(detail, if (enabled) R.string.sequence_management_enabled else R.string.sequence_management_disabled)
                } == true
            }
            return main { checkNotNull(dialog("detailDialog")) }
        }

        private data class Credential(val dialog: AlertDialog, val input: EditText)

        private fun credential(detail: AlertDialog, title: Int): Credential = main {
            stage = "skill_credential_dialog"
            check(detail === dialog("detailDialog") && dialog("credentialDialog") == null)
            press(checkNotNull(skillSwitch(detail)))
            val popup = checkNotNull(dialog("credentialDialog"))
            check(textPresent(popup, title))
            val input = descendants(popup.window!!.decorView).filterIsInstance<EditText>().single {
                it.isShown && it.hint?.toString() == activity.getString(R.string.ui_identity_password)
            }
            check(input.isEnabled && input.text.isEmpty())
            Credential(popup, input)
        }

        private fun submit(credential: Credential, password: CharSequence) {
            assertScope()
            check(credential.dialog === dialog("credentialDialog"))
            credential.input.setText(password)
            try { press(credential.dialog.getButton(AlertDialog.BUTTON_POSITIVE)) }
            finally { if (credential.dialog.isShowing) credential.input.text.clear() }
        }

        private fun skillSwitch(detail: AlertDialog): Switch? =
            descendants(detail.window!!.decorView).filterIsInstance<Switch>().singleOrNull { it.isShown }

        private fun textPresent(dialog: AlertDialog, text: Int): Boolean =
            descendants(dialog.window!!.decorView).filterIsInstance<TextView>().any {
                it.isShown && it.text.toString() == activity.getString(text)
            }

        private fun dialog(name: String): AlertDialog? = field(activity, "skillPage")?.let {
            (field(it, name) as? AlertDialog)?.takeIf(AlertDialog::isShowing)
        }

        private data class Session(val id: String, val draft: String, val lastBody: String)

        private fun conversation(report: JSONObject) {
            stage = "conversation_navigation"
            chat()
            val store = main { assertScope(); field(owner, "conversationStore") as ConversationStore }
            val original = store.selected()
            check(!original.hidden)
            val term = "LABELLED-022-" + UUID.randomUUID().toString().take(8)
            val seeded = mutableListOf<String>()
            try {
                stage = "conversation_seed_only_synthetic_rows"
                fun seed(mark: String): Session {
                    val draft = "LABELLED verification-only draft $mark"
                    val id = store.create("LABELLED 0.2.2 verification $mark", draft).sessionId
                    seeded.add(id)
                    val messages = List(HISTORY_ROWS) { index -> ChatMessage(MessageRole.SYSTEM, "$term$mark history $index") }
                    store.append(id, messages)
                    return Session(id, draft, messages.last().text)
                }
                val (a, b) = try { seed("A") to seed("B") } finally { store.select(original.sessionId) }
                main {
                    call(owner, "refreshConversations")
                    call(owner, "publish")
                    click("nav:drawer")
                }
                report.put("labelled_history_rows", HISTORY_ROWS * 2)
                val start = SystemClock.elapsedRealtime()
                main { checkNotNull(input("drawer:search")).setText("$term" + "A") }
                await("conversation_real_text_search") {
                    tagged("conversation:${a.id}") != null && tagged("conversation:${b.id}") == null &&
                        tagged("drawer:search-status") == null
                }
                report.put("natural_text_search_ms", SystemClock.elapsedRealtime() - start)
                controlledSearchSwitch(a, b, term, report)
                stage = "conversation_final_durable_selection"
                check(store.selected().sessionId == b.id && listOf(a, b).all {
                    store.messageCount(it.id) == HISTORY_ROWS.toLong() && store.projection(it.id).draft == it.draft
                })
                main {
                    click("nav:drawer")
                    check(tagged("conversation:${b.id}")?.isSelected == true &&
                        tagged("conversation:${a.id}")?.isSelected == false &&
                        input("drawer:search")?.text?.isEmpty() == true && tagged("drawer:search-status") == null)
                    click("drawer:scrim")
                }
                report.put("latest_session_draft_and_history_retained", true)
            } finally {
                if (seeded.isNotEmpty()) cleanup(report, "conversation_restore") {
                    chat()
                    main {
                        assertScope()
                        check(call(owner, "selectConversation", original.sessionId) == true)
                    }
                    await("conversation_original_selection") { field(activity, "renderedSessionId") == original.sessionId }
                    main {
                        check(seeded.all { call(owner, "hideConversation", it) == true })
                    }
                    check(store.selected() == original && seeded.all { store.find(it)?.hidden == true })
                    report.put("original_selection_restored", true).put("labelled_test_rows_hidden_not_deleted", true)
                }
            }
        }

        private fun controlledSearchSwitch(a: Session, b: Session, term: String, report: JSONObject) {
            stage = "conversation_controlled_search_lane"
            val queues = main { field(owner, "requestQueues") as MobileBridgeRequestQueues }
            val entered = CountDownLatch(1)
            val release = CountDownLatch(1)
            val drained = CountDownLatch(1)
            val expired = AtomicBoolean(false)
            // Only schedule a bounded backlog. Both the real search and selections retain their original workers and replies.
            queues.execute(MobileBridgeLane.BEICHEN) {
                entered.countDown()
                if (!release.await(18, TimeUnit.SECONDS)) expired.set(true)
            }
            try {
                check(entered.await(8, TimeUnit.SECONDS))
                main { checkNotNull(input("drawer:search")).setText(term) }
                await("conversation_search_dispatched_pending", 5_000) { searchPending() }
                stage = "conversation_two_switches_before_search_reply"
                main {
                    check(!expired.get() && searchPending() && tagged("conversation:${a.id}") == null)
                    click("drawer:search-clear")
                    val generation = field(owner, "selectionGeneration") as Long
                    val originalRender = field(activity, "renderedSessionId")
                    click("conversation:${a.id}")
                    click("nav:drawer")
                    click("conversation:${b.id}")
                    check(tagged("page:drawer") == null && field(activity, "renderedSessionId") == originalRender &&
                        field(owner, "selectionGeneration") == generation + 2)
                }
                await("conversation_latest_ui_before_search_reply", 8_000) { projected(b, a) }
                check(!expired.get())
                report.put("controlled_search_outstanding_at_switch", true).put("rapid_ui_selection_count", 2)
                queues.execute(MobileBridgeLane.BEICHEN) {
                    activity.runOnUiThread { drained.countDown() }
                }
            } finally {
                release.countDown()
            }
            stage = "conversation_original_search_lane_drained"
            check(drained.await(15, TimeUnit.SECONDS) && !expired.get())
            check(main { projected(b, a) })
            report.put("late_search_did_not_replace_latest_ui", true)
        }

        private fun searchPending(): Boolean = field(activity, "drawerSearchTask") == null &&
            field(activity, "drawerSearchPending") == true &&
            (tagged("drawer:search-status") as? TextView)?.text?.toString() == activity.getString(R.string.ui_search_loading)

        private fun projected(current: Session, prior: Session): Boolean {
            if (tagged("page:drawer") != null || field(activity, "renderedSessionId") != current.id ||
                input("chat:input")?.text?.toString() != current.draft) return false
            val messages = tagged("chat:messages") ?: return false
            val bodies = descendants(messages).filterIsInstance<TextView>()
                .filter { it.isShown }.map { it.text.toString() }.toSet()
            return current.lastBody in bodies && prior.lastBody !in bodies
        }

        private fun identity() = call(owner, "currentIdentity") as JSONObject

        private fun assertScope() {
            val identity = identity()
            check(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready") &&
                identity.optString("auth_session_id") == scope && field(owner, "activeRunId") == null)
        }

        private fun chat() {
            main {
                dialog("credentialDialog")?.let { press(it.getButton(AlertDialog.BUTTON_NEGATIVE)) }
                dialog("detailDialog")?.let { press(it.getButton(AlertDialog.BUTTON_POSITIVE)) }
            }
            instrumentation.waitForIdleSync()
            repeat(8) {
                if (main {
                        when {
                            tagged("page:drawer") != null -> click("drawer:scrim")
                            tagged("chat:input") != null -> return@main true
                            else -> click("nav:back")
                        }
                        false
                    }) return
                instrumentation.waitForIdleSync()
            }
            error("022_chat_not_visible")
        }

        private fun cleanup(report: JSONObject, code: String, action: () -> Unit) {
            val prior = stage
            stage = code
            try { action(); stage = prior }
            catch (failure: Exception) {
                report.put("cleanup_failure_stage", stage)
                throw failure
            }
        }

        private fun input(tag: String) = tagged(tag) as? EditText
        private fun tagged(tag: String): View? = shownWithTag(activity.window.decorView, tag)
        private fun shownWithTag(view: View, tag: String): View? {
            if (!view.isShown) return null
            if (view.tag == tag) return view
            if (view is ViewGroup) for (index in 0 until view.childCount) {
                shownWithTag(view.getChildAt(index), tag)?.let { return it }
            }
            return null
        }
        private fun click(tag: String) = press(checkNotNull(tagged(tag)))
        private fun press(view: View) { check(view.isShown && view.isEnabled && view.isClickable && view.performClick()) }
        private fun field(target: Any, name: String): Any? =
            target.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(target)
        private fun call(target: Any, name: String, vararg args: Any?): Any? =
            target.javaClass.declaredMethods.single { it.name == name && it.parameterCount == args.size }
                .apply { isAccessible = true }.invoke(target, *args)

        private fun descendants(view: View): Sequence<View> = sequence {
            yield(view)
            if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(descendants(view.getChildAt(index)))
        }

        private fun await(name: String, timeoutMs: Long = 15_000, condition: () -> Boolean) {
            stage = name
            val deadline = SystemClock.elapsedRealtime() + timeoutMs
            do {
                if (main(condition)) return
                Thread.sleep(40)
            } while (SystemClock.elapsedRealtime() < deadline)
            error("022_ui_timeout")
        }

        private fun <T> main(block: () -> T): T {
            val result = AtomicReference<Result<T>>()
            instrumentation.runOnMainSync { result.set(runCatching(block)) }
            return result.get().getOrThrow()
        }
    }
}
