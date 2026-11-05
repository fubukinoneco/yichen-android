package com.yichen.android

import android.app.Instrumentation
import android.app.ActivityManager
import android.app.AlertDialog
import android.app.KeyguardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.ImageDecoder
import android.graphics.drawable.AnimatedImageDrawable
import android.os.Bundle
import android.os.Looper
import android.os.Process
import android.os.PowerManager
import android.os.SystemClock
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.lang.reflect.InvocationTargetException
import java.lang.reflect.Proxy
import java.nio.file.Files
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.time.LocalDate
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.ExecutorService
import java.util.concurrent.ThreadPoolExecutor

/** One sealed finite recipe. No listener, arbitrary method, Python program, JNI or database operation. */
class PdiJointRecipeInstrumentation : Instrumentation() {
    private enum class FailedCleanupStage { ADMISSION_FREEZE, NORMAL_CLOSE, WORKER_BARRIER, DRAIN_OBSERVATION, DRAIN_RECEIPT, TERMINAL_FINISH }
    private lateinit var recipe: JSONObject
    private lateinit var activity: MainActivity
    private lateinit var hub: Any
    private lateinit var member: Any
    private lateinit var personalOwner: Any
    private lateinit var output: File
    private var guard: PyObject? = null
    private var deadline = 0L
    private var monotonicDeadline = 0L
    private var recipeSha256 = ""
    private var validatedReleaseSha256 = ""
    private var validatedReleasePath = ""
    private var validatedReleaseLength = 0L
    private var validatedReleaseModified = 0L
    private var newAdmissionsClosed = false
    private var pythonStartAttempted = false
    private var activityStartAttempted = false
    private var preauthIdentitySnapshotObserved = false
    private var authenticatedIdentityObserved = false
    private var unlockAttempted = false
    private var failedCleanupStage = FailedCleanupStage.ADMISSION_FREEZE
    private var sequence = 0
    private val results = mutableMapOf<String, JSONObject>()
    private val receiptLookups = mutableSetOf<String>()
    private val consumedAppearanceCheckpoints = mutableSetOf<String>()
    private val activeNativeCalls = AtomicInteger(0)
    private val nativeObservationLock = Any()
    private val observedNativeOwners = mutableSetOf<String>()
    private var successfulNativeCloses = 0
    private var failureDiagnostic: JSONObject? = null
    private var fixtureImportFailure: JSONObject? = null
    private var stickerObservationFailure: JSONObject? = null
    private var lastDrainSample: JSONObject? = null

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        try {
            require(arguments != null && arguments.keySet() == setOf("recipeSha256", "releaseApkSha256", "allowTestOnly", "acknowledgeProcessRestart"))
            require(arguments.getString("allowTestOnly") == "true" && arguments.getString("acknowledgeProcessRestart") == "true")
            val bytes = asset("joint-recipe.json", 65536)
            recipeSha256 = sha(bytes)
            check(recipeSha256 == arguments.getString("recipeSha256"))
            recipe = JSONObject(String(bytes, Charsets.UTF_8))
            check(recipe.getInt("schema_version") == 1 && recipe.getBoolean("test_only"))
            check(recipe.getString("failure_cleanup") == "fixed_normal_owner_abort_drain_v1")
            check(recipe.getString("release_apk_sha256") == arguments.getString("releaseApkSha256"))
            check(recipe.getString("nonce").matches(Regex("[a-f0-9]{32}")))
            check(recipe.getJSONObject("expected_identity").getString("person_id").matches(Regex("[a-f0-9]{64}")))
            check(recipe.getJSONObject("expected_identity").getString("device_id").matches(Regex("[a-f0-9]{32}")))
            check(recipe.getString("mode") in setOf("preparation_only", "human_no_model", "guarded_model"))
            val steps = recipe.getJSONArray("steps")
            check(steps.length() in 1..64 && recipe.getLong("maximum_duration_ms") in 1000L..5_400_000L)
            val release = File(targetContext.applicationInfo.sourceDir).canonicalFile
            validatedReleaseSha256 = installedApkSha256(File(targetContext.applicationInfo.sourceDir))
            check(validatedReleaseSha256 == recipe.getString("release_apk_sha256"))
            validatedReleasePath = release.absolutePath
            validatedReleaseLength = release.length()
            validatedReleaseModified = release.lastModified()
            val external = checkNotNull(targetContext.getExternalFilesDir(null)).canonicalFile
            check(targetOutputRootMatches(targetContext.packageName, Process.myUid(), targetContext.applicationInfo.uid, external.absolutePath))
            val parent = File(external, "pdi-joint")
            check(parent.canonicalFile.parentFile == external && !Files.isSymbolicLink(parent.toPath()))
            val directory = File(parent, recipe.getString("nonce"))
            check(!directory.exists() && directory.mkdirs())
            val canonical = directory.canonicalFile
            check(canonical.parentFile == parent.canonicalFile && parent.canonicalFile.parentFile == external &&
                !Files.isSymbolicLink(parent.toPath()) && !Files.isSymbolicLink(directory.toPath()))
            output = canonical
            deadline = minOf(System.currentTimeMillis() + recipe.getLong("maximum_duration_ms"), recipe.getLong("deadline_unix_ms"))
            monotonicDeadline = SystemClock.elapsedRealtime() + recipe.getLong("maximum_duration_ms")
            check(deadline > System.currentTimeMillis() + 120000L)
            if (recipe.getString("mode") == "human_no_model" && recipe.has("appearance_assets")) preserveAppearanceDiagnosticLog()
            start()
        } catch (failure: Throwable) { reportFailure(failure, "preflight_no_business") }
    }

    override fun onStart() {
        try {
            check(!Python.isStarted()) { "guard_must_precede_python" }
            val script = owned("pdi_simulated_model_guard.py")
            val guardBytes = asset("pdi_simulated_model_guard.py", 160 * 1024)
            check(sha(guardBytes) == recipe.getString("guard_sha256"))
            script.writeBytes(guardBytes)
            pythonStartAttempted = true
            Python.start(AndroidPlatform(targetContext.applicationContext))
            guard = Python.getInstance().getModule("runpy").callAttr("run_path", script.absolutePath)
            val installed = if (recipe.getString("mode") == "guarded_model") {
                val binding = recipe.getJSONObject("simulated_binding")
                val intent = asset("simulated-intent.json", 32768)
                val routes = asset("simulated-routes.json", 16384)
                check(sha(intent) == binding.getString("intent_sha256") && sha(routes) == binding.getString("routes_sha256"))
                python("install_json", String(intent, Charsets.UTF_8), String(routes, Charsets.UTF_8),
                    recipe.getString("release_apk_sha256"), binding.getString("intent_sha256"), binding.toString(),
                    recipe.optString("hold_prepared_case", "")).also {
                    check(it.getString("stage") == "installed_disarmed" && !it.getBoolean("frozen"))
                    val bound = python("bind_recipe_deadline_json", binding.getString("round_id"), binding.getString("intent_sha256"),
                        recipeSha256, deadline, recipe.getLong("maximum_duration_ms"), remainingMs())
                    check(bound.getString("stage") == "original_recipe_dispatch_deadline_bound_once")
                    it.put("dispatch_deadline", bound)
                }
            } else python("install_preparation_json", recipe.getString("round_id"),
                recipe.getString("release_apk_sha256"), recipe.getString("release_apk_sha256"),
                recipe.optJSONObject("server_grant_return_fault")?.let { fault -> JSONObject(fault.toString())
                    .put("person_id", recipe.getJSONObject("expected_identity").getString("person_id"))
                    .put("device_id", recipe.getJSONObject("expected_identity").getString("device_id")).toString() } ?: "null").also {
                check(it.getString("stage") == "preparation_only_all_model_http_blocked" && !it.getBoolean("armed"))
            }
            newAdmissionsClosed = installed.optBoolean("frozen") || !installed.optBoolean("armed")
            emit("model_http_guard_installed_before_launcher", installed)
            activityStartAttempted = true
            activity = startActivitySync(Intent(Intent.ACTION_MAIN).setClass(targetContext, MainActivity::class.java)
                .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) as MainActivity
            main {
                // Only this pre-existing field is accessed; the recipe cannot supply a class or method name.
                hub = MainActivity::class.java.getDeclaredField("owner").apply { isAccessible = true }.get(activity)
                member = fixed(hub, "serverMemberClient")!!
                personalOwner = fixed(hub, "workspaceClient")!!
                installNativeCloseObserver()
            }
            val steps = recipe.getJSONArray("steps")
            for (index in 0 until steps.length()) {
                check(remainingMs() > 60000L) { "exit_margin_reached" }
                val step = steps.getJSONObject(index)
                val id = step.getString("id")
                check(id.matches(Regex("[a-z0-9][a-z0-9-]{0,63}")) && !results.containsKey(id))
                val claim = JSONObject().put("id", id).put("sequence", index).put("outcome", "unknown_no_replay")
                createJson("claim-$index.json", claim)
                emit("action_claimed", claim)
                val value = execute(step)
                results[id] = value
                createJson("result-$index.json", value)
                emit("action_observed", JSONObject().put("id", id).put("result", value))
                if (step.getString("operation") in setOf("meme_fixture_import", "framework_sticker_fixture_import") &&
                    value.optBoolean("fixture_import_failed")) {
                    fixtureImportFailure = JSONObject(value.toString())
                    error("fixture_import_failed")
                }
            }
            val state = guardSnapshot()
            check(state.getLong("real_provider_http_requests") == 0L)
            if (recipe.getString("mode") != "guarded_model") check(state.getLong("mock_http_requests") == 0L)
            else check(state.getBoolean("complete") && state.getBoolean("owner_quiet"))
            emit("finite_recipe_completed_not_process_teardown", JSONObject().put("guard", state)
                .put("actions", results.size).put("business_acceptance_requires_case_assertions", true))
            exportDiagnostics()
            // The host may explicitly end only this test process, after observing the case receipts.
            val teardown = owned("teardown.json")
            emit("awaiting_explicit_test_teardown", JSONObject().put("path", teardown.absolutePath))
            val expected = sequence
            while (remainingMs() > 0L && !teardown.exists()) SystemClock.sleep(500)
            if (teardown.isFile && teardown.length() in 1..2048 && !Files.isSymbolicLink(teardown.toPath())) {
                val request = JSONObject(teardown.readText(Charsets.UTF_8))
                check(request.keys().asSequence().toSet() == setOf("nonce", "expected_sequence", "acknowledge_test_process_teardown")
                    && request.getString("nonce") == recipe.getString("nonce") && request.getInt("expected_sequence") == expected
                    && request.getBoolean("acknowledge_test_process_teardown"))
                val stateNow = guardSnapshot()
                check(stateNow.getLong("real_provider_http_requests") == 0L)
                check(!server().getBoolean("connected") && personal().isNull("receive_peer_id")) { "normal_disconnect_required_before_test_teardown" }
                if (recipe.getString("mode") == "guarded_model") check(stateNow.getBoolean("complete") && stateNow.getBoolean("owner_quiet"))
                val drained = awaitNormalOwnerDrain()
                failedCleanupStage = FailedCleanupStage.DRAIN_RECEIPT
                emit("normal_owner_native_close_and_queue_drain_observed", drained)
                createJson("teardown-claim.json", request)
                failedCleanupStage = FailedCleanupStage.TERMINAL_FINISH
                finish(0, Bundle().apply { putString("stream", "test_process_teardown_after_separate_business_evidence\n") })
            } else {
                if (recipe.getString("mode") == "guarded_model") newAdmissionsClosed = python("freeze_json").optBoolean("frozen")
                emit("teardown_deadline_hold_application_retained", JSONObject().put("no_force_stop", true).put("new_model_admissions_closed", true))
            }
        } catch (failure: Throwable) { reportFailure(failure, "failed_or_unknown_no_replay_application_retained") }
    }

    private fun execute(step: JSONObject): JSONObject {
        val operation = step.getString("operation")
        if (recipe.getString("mode") == "preparation_only") check(operation in PREPARATION) { "preparation_business_forbidden" }
        return when (operation) {
            "identity_snapshot" -> identity().also {
                if (it.opt("authenticated") == false) preauthIdentitySnapshotObserved = true
            }
            "unlock_original" -> {
                val started = SystemClock.elapsedRealtime()
                val before = waitFor(stepRemainder(step, started)) { main {
                    stepRemainder(step, started)
                    idleOriginalIdentity()
                } }
                var dispatched = false
                if (before.opt("authenticated") != true) {
                    check(before.opt("authenticated") == false) { "original_identity_state_unknown_no_auth_dispatch" }
                    val secret = credentials(stepRemainder(step, started))
                    try {
                        waitFor(stepRemainder(step, started)) { main {
                            stepRemainder(step, started)
                            val current = idleOriginalIdentity() ?: return@main null
                            if (current.opt("authenticated") == true) {
                                check(originalWorkspaceIdentityReady(current)) { "original_authenticated_identity_not_ready_hold" }
                                identity()
                            } else {
                                check(current.opt("authenticated") == false) { "original_identity_state_unknown_no_auth_dispatch" }
                                unlockAttempted = true
                                dispatched = true
                                fixed(hub, "unlockIdentity", secret.getString("identity_account"), secret.getString("identity_password"), 0)
                            }
                            JSONObject()
                        } }
                    }
                    finally { secret.remove("identity_password") }
                }
                waitFor(stepRemainder(step, started)) { main {
                    stepRemainder(step, started)
                    val current = idleOriginalIdentity() ?: return@main null
                    if (!originalWorkspaceIdentityReady(current)) null else identity()
                } }.also { if (!dispatched) it.put("existing_stage_not_replayed", true) }
            }
            "server_snapshot" -> {
                val started = SystemClock.elapsedRealtime()
                val version = if (step.has("appearance_step")) {
                    check(step.optBoolean("wait_for_appearance"))
                    val completed = results[step.getString("appearance_step")] ?: error("completed_original_appearance_step_required")
                    completed.getJSONObject("native_projection").getString("content_version").also {
                        check(it.matches(Regex("[a-f0-9]{64}")))
                    }
                } else null
                val originalSource = if (version != null) server().also { check(it.getBoolean("connected")) }.getJSONObject("source") else null
                val observed = if (step.optBoolean("wait_for_appearance")) waitFor(step) {
                    server().also { state ->
                        if (originalSource != null) check(state.getBoolean("connected") && equalJson(originalSource, state.optJSONObject("source"))) {
                            "appearance_wait_server_source_changed"
                        }
                    }.takeIf { !it.getBoolean("busy") && !it.getBoolean("appearance_busy") && if (version != null)
                        it.isNull("error") && it.isNull("appearance_error") && it.optString("appearance_content_version") == version &&
                            it.getBoolean("appearance_published")
                    else !it.isNull("error") || !it.isNull("appearance_error") || it.getBoolean("appearance_published") }
                } else server()
                if (step.has("media_expectation")) observeMedia(stepRemainder(step, started), true) else observed
            }
            "installation_snapshot" -> installation()
            "server_restore" -> restoreSavedServer(step)
            "server_invalid_invitation" -> invalidInvitation(step)
            "server_prepare" -> memberActionOnce(step, "prepare", step.getString("invitation"), step.optString("locator").takeIf { it.isNotEmpty() })
            "server_register" -> registerRefusal(step)
            "server_password" -> {
                val state = server(); check(!state.getBoolean("connected") && state.getBoolean("prepared"))
                val started = SystemClock.elapsedRealtime()
                val secret = credentials(step); val password = secret.getString("server_password").toByteArray(Charsets.UTF_8)
                try {
                    admitMemberOnce(step, started) { state ->
                        check(!state.getBoolean("connected") && state.getBoolean("prepared"))
                        recipe.optJSONObject("server_grant_return_fault")?.let { fault ->
                            val prepared = property(fixed(member, "snapshot")!!, "prepared")!!
                            check(property(prepared, "serverId") == fault.getString("server_id") &&
                                property(prepared, "workspaceId") == fault.getString("workspace_id"))
                        }
                        // The asynchronous owner clears its own buffer after authentication.
                        fixed(member, "password", secret.getString("server_account"), password.copyOf())
                    }
                }
                finally { password.fill(0); secret.remove("server_password") }
                awaitMember(stepRemainder(step, started)).also {
                    if (recipe.has("server_grant_return_fault")) emit("server_grant_return_fault_observed",
                        guardSnapshot().getJSONObject("server_grant_return_fault").put("prepared_source_verified", true).put("server", it))
                    check(it.getBoolean("connected"))
                }
            }
            "server_visible" -> { main { fixed(member, "visible", step.getBoolean("visible")) }; server() }
            "select_public" -> memberActionOnce(step, "selectPublic")
            "select_member" -> memberActionOnce(step, "selectMember", step.getString("member_id"))
            "select_thread" -> memberActionOnce(step, "selectThread", step.getString("thread_id"))
            "more_directory" -> memberActionOnce(step, "moreDirectory")
            "more_guests" -> memberActionOnce(step, "moreGuests")
            "more_threads" -> memberActionOnce(step, "moreThreads")
            "send_once", "send_once_drop_kotlin_return" -> send(step)
            "resolve_original" -> {
                val result = results[step.getString("send_step")] ?: error("original_send_required")
                check(result.getString("intent_state") == "UNKNOWN")
                memberActionOnce(step, "resolve", result.getString("mutation_id"))
            }
            "resolve_persisted_original" -> resolvePersistedOriginal(step)
            "typing_observe" -> typingObserve(step)
            "observe_server" -> observeServer(step)
            "observe_appearance" -> observeAppearance(step)
            "await_message" -> waitFor(step) {
                server().takeIf { state -> (0 until state.getJSONArray("messages").length()).any { index ->
                    val message = state.getJSONArray("messages").getJSONObject(index)
                    message.getString("body_sha256") == step.getString("body_sha256") &&
                        message.getString("author_member_id") == step.getString("author_member_id")
                } }
            }
            "server_disconnect" -> { main { fixed(member, "retire") }; server().also { check(!it.getBoolean("connected")) } }
            "personal_snapshot" -> {
                val started = SystemClock.elapsedRealtime()
                val observed = if (step.optBoolean("wait_for_idle")) {
                    awaitPersonalWorker(minOf(30000L, step.optLong("timeout_ms", 30000L)))
                    waitFor(stepRemainder(step, started)) { personal().takeIf { !it.getBoolean("busy") } }
                } else {
                    awaitPersonalWorker()
                    personal()
                }
                if (step.has("media_expectation")) observeMedia(stepRemainder(step, started), false) else observed
            }
            "personal_select_saved" -> { main { fixed(personalOwner, "selectPeer", step.getString("peer_id")) }; waitFor(step) { personal().takeIf { it.getBoolean("online") } } }
            "personal_select_conversation" -> {
                val started = SystemClock.elapsedRealtime()
                val expectedSource = if (step.has("source")) {
                    check(recipe.getString("mode") == "human_no_model" && step.isNull("conversation_id"))
                    step.getJSONObject("source")
                } else null
                val selectedContact = expectedSource?.let { source ->
                    waitFor(step) { main {
                        val raw = fixed(personalOwner, "snapshot")!!
                        if (property(raw, "online") != true || property(raw, "busy") != false) null else {
                            val peer = (property(raw, "peers") as List<*>).filterNotNull()
                                .singleOrNull { property(it, "id") == source.getString("peer_id") }
                            check(property(raw, "selectedPeerId") == source.getString("peer_id") && peer != null &&
                                property(peer, "deviceId") == source.getString("device_id") &&
                                property(peer, "workspaceId") == source.getString("workspace_id")) { "original_personal_source_changed" }
                            val candidates = (property(raw, "contacts") as List<*>).filterNotNull().filter {
                                property(it, "public") == false &&
                                    (property(it, "actorId") as? String)?.matches(Regex("[a-f0-9]{32}")) == true &&
                                    property(it, "deviceId") == source.getString("device_id") &&
                                    property(it, "workspaceId") == source.getString("workspace_id")
                            }
                            check(candidates.size <= 1) { "unique_original_host_ai_contact_required" }
                            candidates.singleOrNull()?.let { contact ->
                                (fixed(contact, "json") as JSONObject).also {
                                    it.remove("display_name"); it.remove("avatar_data_url"); it.remove("profile_revision")
                                }
                            }
                        }
                    } }
                }
                val conversation = selectedContact?.getString("conversation_id") ?: step.getString("conversation_id")
                check(conversation.matches(Regex("[a-f0-9]{32}")))
                main { fixed(personalOwner, "selectContact", conversation) }
                waitFor(if (selectedContact == null) step else stepRemainder(step, started)) {
                    personal().also {
                        if (expectedSource != null) check(equalJson(it.optJSONObject("source"), expectedSource)) { "original_personal_source_changed" }
                    }.takeIf { it.optString("selected_conversation_id") == conversation && !it.getBoolean("busy") }
                }.also { if (selectedContact != null) it.put("selected_contact", selectedContact) }
            }
            "meme_fixture_import" -> {
                check(recipe.getString("mode") == "guarded_model")
                identity().also { check(it.getBoolean("authenticated")) }
                val assets = recipe.getJSONObject("meme_assets")
                val static = asset("joint-meme-static.png", 10 * 1024 * 1024)
                val animated = asset("joint-meme-animated.gif", 10 * 1024 * 1024)
                check(sha(static) == assets.getString("joint-meme-static.png") && sha(animated) == assets.getString("joint-meme-animated.gif"))
                python("import_meme_fixtures_json", static, animated, recipe.getString("nonce"), recipe.getString("round_id"),
                    recipe.getJSONObject("expected_identity").toString())
            }
            "framework_sticker_fixture_import" -> {
                check(recipe.getString("mode") == "human_no_model")
                identity().also { check(it.getBoolean("authenticated")) }
                val assets = recipe.getJSONObject("sticker_assets")
                val static = asset("joint-meme-static.png", 10 * 1024 * 1024)
                val animated = asset("joint-meme-animated.gif", 10 * 1024 * 1024)
                check(sha(static) == assets.getString("joint-meme-static.png") && sha(animated) == assets.getString("joint-meme-animated.gif"))
                python("import_framework_sticker_fixtures_json", static, animated, recipe.getString("nonce"),
                    recipe.getJSONObject("expected_identity").toString())
            }
            "send_framework_sticker_once" -> sendFrameworkSticker(step)
            "local_framework_sticker_snapshot" -> localStickerSnapshot(step)
            "framework_sticker_isolation" -> python("framework_sticker_isolation_json")
            "expect_framework_sticker_ingress" -> {
                check(recipe.getString("mode") == "human_no_model")
                val expected = JSONObject(step.getJSONObject("expectation").toString())
                    .put("local_identity", recipe.getJSONObject("expected_identity"))
                if (expected.getString("origin") == "server") {
                    val status = callback(minOf(30000L, step.getLong("timeout_ms"))) { complete ->
                        main { fixed(personalOwner, "readScopeStatus", complete) }
                    }
                    emit("framework_sticker_server_scope", status)
                    val server = status.getJSONObject("server")
                    val scope = server.optJSONObject("scope")
                    val intended = expected.getJSONObject("scope")
                    check(server.getString("state") == "eligible" && scope != null &&
                        scope.optString("server_id") == intended.getString("server_id") &&
                        scope.optString("workspace_id") == intended.getString("workspace_id")) {
                        "original_server_ai_relay_not_ready"
                    }
                }
                python("expect_framework_sticker_ingress_json", step.getString("id"), expected.toString())
            }
            "await_framework_sticker_ingress" -> {
                check(recipe.getString("mode") == "human_no_model")
                val original = results[step.getString("expect_step")] ?: error("original_sticker_ingress_expectation_required")
                val run = original.optString("run_id")
                val local = original.optString("destination") == "local"
                waitFor(step) {
                    python("framework_sticker_ingress_json", step.getString("expect_step"), run).takeIf {
                        val evidence = it.optJSONObject("evidence")
                        it.optBoolean("matched") && evidence != null && evidence.optBoolean("actual_image_attachment") &&
                            evidence.optBoolean("tags_in_original_root_event") &&
                            (!local || (evidence.optBoolean("original_model_boundary_observed") &&
                                evidence.optBoolean("tags_present_at_original_model_boundary"))) &&
                            it.optBoolean("settled")
                    }
                }
            }
            "personal_receive" -> receiving(step.getBoolean("enabled"), step)
            "personal_disconnect" -> { main { fixed(personalOwner, "disconnect") }; waitFor(step) { personal().takeIf { it.isNull("receive_peer_id") } } }
            "guard_snapshot" -> guardSnapshot()
            "await_host_window" -> awaitHostWindow(step)
            "await_appearance_checkpoint" -> awaitAppearanceCheckpoint(step)
            "await_original_source_ready" -> {
                check(recipe.getString("mode") == "guarded_model")
                waitFor(step) {
                    guardSnapshot().takeIf { it.optBoolean("source_observation_available") && it.optBoolean("source_connected") &&
                        it.optBoolean("receive_observation_available") && it.optBoolean("receiving_enabled") &&
                        it.optBoolean("owner_quiet") && !it.optBoolean("frozen") && personal().getBoolean("online") }
                }
            }
            "arm_model_guard" -> {
                check(recipe.getString("mode") == "guarded_model")
                waitFor(step) { guardSnapshot().takeIf { it.optBoolean("ready_to_arm") } }
                val binding = recipe.getJSONObject("simulated_binding")
                python("arm_recipe_json", binding.getString("round_id"), binding.getString("intent_sha256"), recipeSha256).also {
                    check(it.getBoolean("armed") && it.getString("stage") == "armed")
                    newAdmissionsClosed = false
                }
            }
            "arm_accepted_response_gate" -> {
                check(recipe.getString("mode") == "guarded_model" && step.getString("case") == "public")
                python("arm_response_gate_json", "public", recipeSha256).also {
                    check(it.getString("state") == "armed" && it.getInt("maximum_wait_ms") == 10000)
                }
            }
            "accepted_response_off_release" -> acceptedResponseOffRelease(step)
            "await_model_complete" -> {
                check(recipe.getString("mode") == "guarded_model")
                waitFor(step) { guardSnapshot().takeIf { it.optBoolean("complete") && it.optBoolean("owner_quiet") } }
            }
            "await_model_case" -> {
                check(recipe.getString("mode") == "guarded_model")
                val name = step.getString("case")
                check(name in setOf("server_to_phone_private", "win_to_phone_private", "public", "group"))
                var heldEmitted = false
                waitFor(step) {
                    val state = guardSnapshot(); val rows = state.getJSONArray("cases")
                    state.optJSONObject("prepared_outbound_hold")?.let { proof ->
                        if (!heldEmitted && proof.optString("case_id") == name && proof.optString("state") == "held") {
                            emit("prepared_outbound_held_not_delivered", proof)
                            heldEmitted = true
                        }
                    }
                    val delivered = itDelivered(state, rows, name)
                    if (!delivered) null else {
                        val checkpoint = python("checkpoint_case_json", name)
                        state.takeIf { checkpoint.optString("state") in setOf("historical_terminal_receipt_checkpointed", "historical_terminal_receipt_already_checkpointed") }
                            ?.put("terminal_checkpoint", checkpoint)
                    }
                }
            }
            "hide_observe" -> {
                val duration = step.getLong("duration_ms"); check(duration in 1000L..1_800_000L)
                val begin = SystemClock.elapsedRealtime()
                main { fixed(member, "visible", false); activity.moveTaskToBack(true) }
                while (SystemClock.elapsedRealtime() - begin < duration) {
                    check(remainingMs() > 60000L)
                    SystemClock.sleep(maxOf(1L, minOf(60000L, duration - (SystemClock.elapsedRealtime() - begin))))
                    emit("actual_hidden_observation", JSONObject().put("elapsed_ms", SystemClock.elapsedRealtime() - begin)
                        .put("server", server()).put("personal", personal()))
                }
                JSONObject().put("actual_elapsed_ms", SystemClock.elapsedRealtime() - begin).put("view_hidden", true)
            }
            "diagnostics" -> exportDiagnostics()
            "appearance_snapshot", "appearance_reset", "appearance_import_custom", "appearance_import_metadata" -> appearance(step)
            else -> error("fixed_recipe_operation_required")
        }
    }

    private fun itDelivered(state: JSONObject, rows: JSONArray, name: String): Boolean = state.optBoolean("owner_quiet") &&
        (0 until rows.length()).any { index ->
                        val row = rows.getJSONObject(index)
                        row.optString("case_id") == name && row.optBoolean("delivered") && row.optBoolean("reply_matched")
        }

    private fun awaitHostWindow(step: JSONObject): JSONObject {
        val window = step.getString("window_id")
        check(window.matches(Regex("[a-z0-9-]{1,64}")))
        val binding = recipe.getJSONObject("host_windows").getJSONObject(window)
        val file = owned("host-window-$window.json")
        emit("awaiting_original_host_window", JSONObject().put("window_id", window).put("path", file.absolutePath))
        val expected = sequence
        return waitFor(step) {
            if (!file.isFile) null else {
                check(file.length() in 1..16384 && !Files.isSymbolicLink(file.toPath()))
                val proof = JSONObject(file.readText(Charsets.UTF_8))
                check(proof.keys().asSequence().toSet() == setOf("nonce", "expected_sequence", "window_id", "windows_build_id",
                    "source", "personal_hosting", "descriptor_sha256", "host_readiness_proof_sha256"))
                check(proof.getString("nonce") == recipe.getString("nonce") && proof.getInt("expected_sequence") == expected &&
                    proof.getString("window_id") == window && proof.getString("windows_build_id") == recipe.getString("windows_build_id"))
                check(equalJson(proof.getJSONObject("source"), binding.getJSONObject("source")) &&
                    equalJson(proof.getJSONObject("personal_hosting"), binding.getJSONObject("personal_hosting")))
                check(listOf("descriptor_sha256", "host_readiness_proof_sha256").all { proof.getString(it).matches(Regex("[a-f0-9]{64}")) })
                createJson("host-window-$window-consumed.json", proof)
                proof.put("barrier_only_not_native_authority", true)
            }
        }
    }

    private fun awaitAppearanceCheckpoint(step: JSONObject): JSONObject {
        check(recipe.getString("mode") == "human_no_model") { "appearance_checkpoint_not_model_authority" }
        val origin = step.getString("origin")
        val appearanceCase = step.getString("appearance_case")
        val phase = step.getString("phase")
        val id = appearanceCheckpointId(origin, appearanceCase, phase) ?: error("fixed_appearance_checkpoint_required")
        val half = if (appearanceCase in setOf("default", "custom")) "first" else "second"
        val window = "p6-appearance-$origin-$half"
        check(recipe.getJSONObject("host_windows").has(window))
        check(id !in consumedAppearanceCheckpoints) { "appearance_checkpoint_already_consumed_no_replay" }
        val file = owned("host-window-$id.json")
        emit("awaiting_appearance_checkpoint", JSONObject().put("origin", origin).put("appearance_case", appearanceCase)
            .put("phase", phase).put("checkpoint_id", id).put("path", file.absolutePath)
            .put("nonce", recipe.getString("nonce")).put("recipe_sha256", recipeSha256))
        val expected = sequence
        val fields = listOf("nonce", "recipe_sha256", "checkpoint_id", "origin", "appearance_case", "phase", "kind")
        val original = listOf(recipe.getString("nonce"), recipeSha256, id, origin, appearanceCase, phase, "appearance_observation_checkpoint_ack_v1")
        return waitFor(step) {
            if (!file.isFile) null else {
                check(file.length() in 1..4096 && !Files.isSymbolicLink(file.toPath()))
                val ack = JSONObject(file.readText(Charsets.UTF_8))
                check(ack.keys().asSequence().toSet() == fields.toSet() + setOf("schema_version", "test_only", "expected_sequence",
                    "host_evidence_sha256", "no_new_source_authority"))
                check(appearanceCheckpointAckMatches(original, fields.map { ack.opt(it) as? String }, expected,
                    ack.opt("expected_sequence") as? Int, ack.opt("schema_version") as? Int, ack.opt("test_only") == true,
                    ack.opt("no_new_source_authority") == true, ack.opt("host_evidence_sha256") as? String)) { "appearance_checkpoint_ack_binding_mismatch" }
                check(consumedAppearanceCheckpoints.add(id))
                createJson("appearance-checkpoint-$id-consumed.json", ack)
                ack.put("observation_ack_only_not_native_authority", true)
            }
        }
    }

    private fun equalJson(left: Any?, right: Any?): Boolean = when {
        left is JSONObject && right is JSONObject -> left.keys().asSequence().toSet() == right.keys().asSequence().toSet() &&
            left.keys().asSequence().all { equalJson(left.get(it), right.get(it)) }
        left is JSONArray && right is JSONArray -> left.length() == right.length() && (0 until left.length()).all { equalJson(left.get(it), right.get(it)) }
        else -> left == right
    }

    private fun send(step: JSONObject): JSONObject {
        val started = SystemClock.elapsedRealtime()
        val body = step.getString("body"); check(body.startsWith("R2-SYNTHETIC-") && body.length <= 2048)
        val destination = step.optString("destination", "server")
        check(destination in setOf("personal", "server"))
        if (destination == "personal") {
            check(step.getString("operation") == "send_once" && recipe.getString("mode") == "human_no_model")
            awaitPersonalWorker(minOf(30000L, stepRemainder(step, started).getLong("timeout_ms")))
            val identityBefore = identity().also { check(it.getBoolean("authenticated")) }
            val before = personal().also { check(it.getBoolean("online") && !it.getBoolean("busy")) }
            val source = before.getJSONObject("source")
            val conversation = before.getString("selected_conversation_id")
            val bodySha = sha(body.toByteArray(Charsets.UTF_8))
            val old = before.getJSONArray("messages").let { rows ->
                (0 until rows.length()).map { rows.getJSONObject(it).getString("message_id") }.toSet()
            }
            // submit reports enqueue acceptance; publication needs the owner's real message projection.
            val admission = callback(minOf(stepRemainder(step, started).getLong("timeout_ms"), remainingMs() - 60000L)) { complete ->
                val receive: (Boolean, String?) -> Unit = { accepted, error ->
                    complete(JSONObject().put("accepted", accepted).put("error", error ?: JSONObject.NULL), null)
                }
                main { fixed(personalOwner, "submit", body, receive) }
            }
            val after = personal()
            check(equalJson(identity(), identityBefore) && equalJson(after.optJSONObject("source"), source) &&
                after.optString("selected_conversation_id") == conversation) { "original_personal_send_source_changed_no_replay" }
            val added = after.getJSONArray("messages").let { rows -> (0 until rows.length()).map { rows.getJSONObject(it) }.filter {
                it.getString("message_id") !in old && it.getString("conversation_id") == conversation &&
                    it.getString("body_sha256") == bodySha && !it.isNull("mutation_id") && it.getString("mutation_id").length in 1..256 &&
                    it.getJSONObject("author").let { author -> author.optString("actor_kind") == "human" &&
                        author.optString("source_device_id") == identityBefore.getString("device_id") &&
                        author.optString("source_workspace_id") == identityBefore.getString("source_workspace_id") }
            } }
            val result = admission.put("destination", destination).put("source", source).put("conversation_id", conversation)
                .put("body_sha256", bodySha).put("confirmed_message_observed", added.size == 1)
            if (!admission.getBoolean("accepted") || added.size != 1) {
                result.put("pending", main { rows(fixed(personalOwner, "snapshot")!!, "pending") {
                    ids(it, listOf("mutationId", "state", "peerId", "deviceId", "workspaceId", "conversationId"))
                } })
                emit("personal_text_publication_unknown_no_replay", result.put("personal_snapshot", after))
                error("personal_text_publication_unknown_no_replay")
            }
            val message = added.single()
            return result.put("message_id", message.getString("message_id")).put("mutation_id", message.getString("mutation_id"))
                .put("message", message)
        }
        var old = emptySet<String>()
        var restore: () -> Unit = {}
        val after = try {
            admitMemberOnce(step, started) { before ->
                check(before.getBoolean("connected") && before.getBoolean("selected"))
                old = before.getJSONArray("intents").let { rows -> (0 until rows.length()).map { rows.getJSONObject(it).getString("mutation_id") }.toSet() }
                if (step.getString("operation") == "send_once_drop_kotlin_return") restore = installReturnDrop(body)
                fixed(member, "setDraft", body); fixed(member, "submit")
            }
            awaitMember(stepRemainder(step, started))
        } finally { restore() }
        val rows = after.getJSONArray("intents"); val added = (0 until rows.length()).map { rows.getJSONObject(it) }.filter { it.getString("mutation_id") !in old }
        check(added.size == 1) { "send_intent_not_exactly_once_no_retry" }
        if (step.getString("operation") == "send_once_drop_kotlin_return") check(added.single().getString("state") == "UNKNOWN")
        return JSONObject().put("mutation_id", added.single().getString("mutation_id"))
            .put("intent_state", added.single().getString("state")).put("body_sha256", sha(body.toByteArray(Charsets.UTF_8)))
            .put("original_intent", added.single()).put("source", after.getJSONObject("source"))
    }

    private fun sendFrameworkSticker(step: JSONObject): JSONObject {
        check(recipe.getString("mode") == "human_no_model")
        val started = SystemClock.elapsedRealtime()
        val batch = results[step.getString("fixture_step")] ?: error("original_framework_sticker_import_required")
        val fixture = batch.getJSONObject("fixtures").getJSONObject(step.getString("fixture"))
        val sticker = fixture.getJSONObject("sticker")
        val small = fixture.getJSONObject("small")
        val draft = step.getString("draft")
        check(draft.startsWith("R2-SYNTHETIC-") && draft.length <= 2048)
        val draftSha = sha(draft.toByteArray(Charsets.UTF_8))
        val destination = step.getString("destination")
        val identityBefore = identity().also { check(it.getBoolean("authenticated")) }
        fun left() = minOf(step.optLong("timeout_ms", 30000L) - (SystemClock.elapsedRealtime() - started), remainingMs() - 60000L)
            .also { check(it >= 1000L) { "original_sticker_step_deadline_no_replay" } }
        if (destination == "local") {
            val before = main { fixed(hub, "snapshot")!! }
            val session = property(property(before, "selectedConversation")!!, "sessionId") as String
            check(property(before, "activeRunId") == null && property(before, "busy") == false)
            main { fixed(hub, "saveViewport", draft, 0, true) }
            val expected = JSONObject().put("origin", "local").put("conversation_id", session)
                .put("local_identity", recipe.getJSONObject("expected_identity")).put("nonce", batch.getString("nonce"))
                .put("sticker", sticker).put("media", small)
            python("expect_framework_sticker_ingress_json", step.getString("id"), expected.toString())
            val registered = callback(left()) { complete -> main { fixed(hub, "registerFrameworkStickerLocal", sticker.getString("id"), session, complete) } }
            check(!registered.has("_host_error")) { "original_sticker_registration_failed_no_replay" }
            val token = registered.getString("token").also { check(it.matches(Regex("[a-f0-9]{32}"))) }
            val admitted = callback(left()) { complete ->
                val receive: (String?, String?) -> Unit = { run, error -> complete(run?.let { JSONObject().put("run_id", it) }, error) }
                val current = { equalJson(identity(), identityBefore) && main {
                    property(property(fixed(hub, "snapshot")!!, "selectedConversation")!!, "sessionId") == session
                } }
                main { fixed(hub, "submit", "", null, {}, current, receive, listOf(token), true) }
            }
            val after = main { fixed(hub, "snapshot")!! }
            check(property(property(after, "selectedConversation")!!, "sessionId") == session &&
                sha((property(after, "draft") as String).toByteArray(Charsets.UTF_8)) == draftSha && equalJson(identity(), identityBefore))
            val proof = python("framework_sticker_ingress_json", step.getString("id"), admitted.getString("run_id"))
            check(proof.getBoolean("matched")) { "actual_local_sticker_image_and_tags_not_observed" }
            val projections = (property(after, "messages") as List<*>).filterNotNull().mapNotNull { message ->
                property(message, "sticker")?.takeIf { property(it, "token") == token }
            }
            check(projections.size == 1) { "exact_local_human_sticker_message_required" }
            val messageRef = fixed(projections.single(), "toJson") as JSONObject
            val localRead = localStickerSnapshot(JSONObject().put("session_id", session).put("message_ref", messageRef)
                .put("media", small).put("timeout_ms", left()))
            return admitted.put("destination", destination).put("sticker", sticker).put("small", small)
                .put("draft_preserved", true).put("draft_sha256", draftSha).put("ingress", proof).put("local_message", localRead)
        }
        check(destination in setOf("personal", "server"))
        val before = if (destination == "server") awaitMember(stepRemainder(step, started)) else {
            awaitPersonalWorker(minOf(30000L, left())); personal()
        }
        val target = if (destination == "server") before.getJSONObject("selected_target") else null
        val conversation = if (destination == "server" && before.isNull("selected_thread_id")) null else
            before.getString(if (destination == "server") "selected_thread_id" else "selected_conversation_id")
        if (conversation != null) check(conversation.matches(Regex("[a-f0-9]{32}")))
        else check(destination == "server" && target!!.getString("kind") == "direct_member")
        var confirmedConversation = conversation
        val old = before.getJSONArray("messages").let { rows -> (0 until rows.length()).map { rows.getJSONObject(it).getString("message_id") }.toSet() }
        val originalSource = before.getJSONObject("source")
        main { fixed(if (destination == "server") member else personalOwner, "setDraft", draft) }
        if (destination == "personal") awaitPersonalWorker(minOf(30000L, left()))
        val preparedValue = callback(left()) { complete -> main {
            fixed(hub, "requestFrameworkSticker", "prepare", JSONObject().put("sticker_id", sticker.getString("id")), complete)
        } }
        check(!preparedValue.has("_host_error")) { "original_sticker_prepare_failed_no_replay" }
        val attachment = preparedValue.getJSONObject("attachment")
        val ref = attachment.getJSONObject("media_ref")
        check(equalJson(attachment.getJSONObject("metadata"), JSONObject().put("sticker", sticker)) &&
            listOf("sha256", "byte_length", "mime_type", "width", "height", "animated").all { equalJson(ref.get(it), small.get(it)) })
        val companion = Class.forName("com.yichen.android.workspace.WorkspacePreparedMedia").getField("Companion").get(null)
        val prepared = fixed(companion, "from", preparedValue)!!
        if (destination == "server") {
            admitMemberOnce(step, started) { state ->
                check(equalJson(state.getJSONObject("source"), originalSource) && equalJson(state.optJSONObject("selected_target"), target) &&
                    (if (conversation == null) state.isNull("selected_thread_id") else state.getString("selected_thread_id") == conversation))
                fixed(member, "sendSticker", prepared)
            }
            val confirmed = awaitMember(stepRemainder(step, started))
            check(equalJson(confirmed.getJSONObject("source"), originalSource) && equalJson(confirmed.optJSONObject("selected_target"), target))
            confirmedConversation = confirmed.getString("selected_thread_id").also {
                check(it.matches(Regex("[a-f0-9]{32}")) && (conversation == null || it == conversation))
            }
        } else {
            callback(left()) { complete ->
                val receive: (Boolean, String?) -> Unit = { confirmed, error -> complete(JSONObject().put("confirmed", confirmed), error) }
                main { fixed(personalOwner, "sendSticker", prepared, receive) }
            }.also { check(it.getBoolean("confirmed")) { "original_human_sticker_publication_unconfirmed_no_replay" } }
        }
        val author = if (destination == "server") JSONObject().put("member_id", originalSource.getString("memberId")) else batch.getJSONObject("human_author")
        val expectedPart = JSONObject(small.toString()).apply { remove("frames"); put("kind", "attachment"); put("sticker", sticker) }
        val expected = JSONObject().put("conversation_id", confirmedConversation ?: error("original_sticker_thread_receipt_required"))
            .put("source", originalSource).put("author", author)
            .put("nonce", batch.getString("nonce")).put("parts", JSONArray().put(expectedPart))
        val observation = observeMedia(JSONObject(stepRemainder(step, started).toString()).put("media_expectation", expected), destination == "server")
        val media = observation.getJSONObject("media_observation")
        check(media.getString("message_id") !in old && observation.getString("draft_sha256") == draftSha && equalJson(identity(), identityBefore))
        val result = JSONObject().put("destination", destination).put("sticker", sticker).put("small", small)
            .put("draft_preserved", true).put("draft_sha256", draftSha).put("media_observation", media)
        if (destination == "server") {
            val rows = observation.getJSONArray("intents")
            val intent = (0 until rows.length()).map { rows.getJSONObject(it) }.single { it.optString("message_id") == media.getString("message_id") }
            check(intent.getString("state") == "CONFIRMED")
            result.put("mutation_id", intent.getString("mutation_id")).put("intent_state", intent.getString("state"))
        }
        return result
    }

    private fun localStickerSnapshot(step: JSONObject): JSONObject {
        check(recipe.getString("mode") == "human_no_model")
        val session = step.getString("session_id")
        val expected = step.getJSONObject("message_ref")
        val media = step.getJSONObject("media")
        val before = main { fixed(hub, "snapshot")!! }
        check(property(property(before, "selectedConversation")!!, "sessionId") == session)
        val candidates = (property(before, "messages") as List<*>).filterNotNull().filter { property(it, "role").toString() == "USER" }
            .mapNotNull { property(it, "sticker") }.filter {
                equalJson(JSONObject((fixed(it, "toJson") as JSONObject).toString()), JSONObject(expected.toString()))
            }
        check(candidates.size == 1) { "exact_owned_local_sticker_history_reference_required" }
        val value = callback(minOf(step.optLong("timeout_ms", 30000L), remainingMs() - 60000L)) { complete -> main {
            fixed(hub, "requestFrameworkStickerPreview", candidates.single(), session, complete)
        } }
        check(!value.has("_host_error")) { "owned_local_sticker_preview_unavailable" }
        val bytes = android.util.Base64.decode(value.getString("content_base64"), android.util.Base64.NO_WRAP)
        val digest = sha(bytes)
        check(bytes.size.toLong() == media.getLong("byte_length") && digest == media.getString("sha256") &&
            expected.getLong("size_bytes") == bytes.size.toLong() && expected.getString("sha256") == digest &&
            value.getString("mime_type") == media.getString("mime_type"))
        val drawable = ImageDecoder.decodeDrawable(ImageDecoder.createSource(ByteBuffer.wrap(bytes)))
        check(drawable.intrinsicWidth == media.getInt("width") && drawable.intrinsicHeight == media.getInt("height") &&
            (drawable is AnimatedImageDrawable) == media.getBoolean("animated"))
        if (drawable is AnimatedImageDrawable) drawable.stop()
        val after = main { fixed(hub, "snapshot")!! }
        check(property(property(after, "selectedConversation")!!, "sessionId") == session && property(after, "draft") == property(before, "draft"))
        return JSONObject().put("session_id", session).put("message_ref", expected).put("media", media)
            .put("observed_sha256", digest).put("observed_byte_length", bytes.size).put("decoded_width", drawable.intrinsicWidth)
            .put("decoded_height", drawable.intrinsicHeight).put("decoded_animated", drawable is AnimatedImageDrawable)
            .put("business_submit_called", false).put("chat_message_id_exposed_by_original_snapshot", false)
    }

    private fun restoreSavedServer(step: JSONObject): JSONObject {
        val started = SystemClock.elapsedRealtime()
        awaitPersonalWorker(minOf(30000L, step.optLong("timeout_ms", 30000L)))
        check(personal().isNull("receive_peer_id")) { "normal_personal_disconnect_required_before_server_restore" }
        val expected = recipe.getJSONObject("expected_identity")
        val matches: (JSONObject) -> Boolean = { state ->
            val source = state.optJSONObject("source")
            state.optBoolean("connected") && source != null && source.optString("serverId") == step.getString("server_id") &&
                source.optString("workspaceId") == step.getString("workspace_id") &&
                source.optString("personId") == expected.getString("person_id") && source.optString("deviceId") == expected.getString("device_id")
        }
        var existing = false
        val before = admitMemberOnce(step, started) { state ->
            check(personal().isNull("receive_peer_id")) { "normal_personal_disconnect_required_before_server_restore" }
            if (state.getBoolean("connected")) {
                check(matches(state)) { "different_live_server_source_no_restore" }
                existing = true
            } else {
                val saved = state.getJSONArray("saved_sources")
                check((0 until saved.length()).count { index -> saved.getJSONObject(index).let {
                    it.getString("serverId") == step.getString("server_id") && it.getString("workspaceId") == step.getString("workspace_id")
                } } == 1) { "unique_original_saved_server_required" }
                fixed(member, "restore", step.getString("server_id"), step.getString("workspace_id"))
            }
        }
        if (existing) return before.put("existing_stage_not_replayed", true).put("server_password_used", false)
        return awaitMember(stepRemainder(step, started)).also {
            check(matches(it)) { "saved_server_restore_not_authenticated_no_password_fallback" }
            it.put("existing_stage_not_replayed", false).put("server_password_used", false)
        }
    }

    private fun registerRefusal(step: JSONObject): JSONObject {
        check(recipe.getString("mode") == "human_no_model") { "fixed_registration_refusal_mode_required" }
        val case = step.getString("case")
        check(case in setOf("required_missing", "account_rejected", "account_rejected_edited")) { "fixed_registration_refusal_case_required" }
        val baseline = results[step.getString("prepared_step")] ?: error("original_registration_prepare_required")
        val expectedScope = baseline.getJSONObject("prepared_scope")
        val started = SystemClock.elapsedRealtime()
        val secret = credentials(step)
        val registration = secret.optJSONObject("server_registration") ?: error("sealed_registration_input_required")
        val account = registration.opt("account_name") as? String ?: error("sealed_registration_account_required")
        val password = (registration.opt("account_password") as? String
            ?: error("sealed_registration_synthetic_password_required")).toByteArray(Charsets.UTF_8)
        try {
            val cases = registration.optJSONObject("cases") ?: error("sealed_registration_cases_required")
            fun answers(name: String): Map<String, String> {
                val value = cases.optJSONObject(name) ?: error("sealed_registration_answers_required")
                check(value.length() in 1..32) { "bounded_registration_answers_required" }
                return value.keys().asSequence().associateWith { key ->
                    (value.opt(key) as? String)?.takeIf { it.startsWith("R2-SYNTHETIC-") && it.length <= 2000 }
                        ?: error("synthetic_registration_answer_required")
                }
            }
            val values = answers(case)
            if (case == "account_rejected_edited") check(values != answers("account_rejected")) { "changed_registration_answers_required" }
            admitMemberOnce(step, started) { before ->
                check(before.getBoolean("prepared") && !before.getBoolean("connected") && !before.getBoolean("registration_submitted")
                    && equalJson(before.getJSONObject("prepared_scope"), expectedScope)
                    && equalJson(before.getJSONArray("saved_sources"), baseline.getJSONArray("saved_sources"))) { "same_original_registration_owner_required" }
                val saved = before.getJSONArray("saved_sources")
                check((0 until saved.length()).count { index -> saved.getJSONObject(index).let {
                    it.getString("serverId") == expectedScope.getString("serverId") && it.getString("workspaceId") == expectedScope.getString("workspaceId")
                } } == 1) { "original_saved_registration_source_required" }
                val prepared = property(fixed(member, "snapshot")!!, "prepared")!!
                val policy = property(prepared, "policy")!!
                check(property(policy, "passwordRequired") == false) { "registration_join_password_must_remain_disabled" }
                val fields = (property(policy, "fields") as List<*>).map { it!! }
                check(values.keys.all { id -> fields.any { property(it, "id") == id } }
                    && values["user_nickname"]?.isNotBlank() == true) { "original_registration_fields_required" }
                val missing = fields.filter { property(it, "required") == true && values[property(it, "id") as String].isNullOrBlank() }
                check(if (case == "required_missing") missing.size == 1 && property(missing.single(), "id") != "user_nickname"
                    else missing.isEmpty()) { "fixed_registration_required_case_mismatch" }
                fixed(member, "register", account, values, password.copyOf(), byteArrayOf())
            }
            return awaitMember(stepRemainder(step, started)).also { after ->
                val expected = if (case == "required_missing") setOf("server_member.registration_field_required")
                    else setOf("server.account.credentials_rejected", "server.account.name_unavailable")
                check(after.optString("error") in expected && !after.getBoolean("registration_submitted")
                    && !after.getBoolean("connected") && after.isNull("registration")
                    && equalJson(after.getJSONObject("prepared_scope"), expectedScope)
                    && equalJson(after.getJSONArray("saved_sources"), baseline.getJSONArray("saved_sources"))) { "registration_refusal_not_proven_no_retry" }
                after.put("registration_case", case).put("same_prepared_owner", true).put("saved_sources_unchanged", true)
                    .put("registration_refusal_observed", true).put("answers_changed", case == "account_rejected_edited")
            }
        } finally {
            password.fill(0); registration.remove("account_password"); secret.remove("identity_password")
        }
    }

    private fun invalidInvitation(step: JSONObject): JSONObject {
        val started = SystemClock.elapsedRealtime()
        awaitPersonalWorker(minOf(30000L, step.optLong("timeout_ms", 30000L)))
        val original = step.getString("invitation")
        check(original.length in 2..8192 && !original.startsWith("!"))
        // Invalid format is rejected before license verification or TLS; this is not a TLS bad-pin proof.
        val invalid = "!" + original.substring(1)
        val before = admitMemberOnce(step, started) { state ->
            check(!state.getBoolean("connected") && !state.getBoolean("prepared") && personal().isNull("receive_peer_id"))
            fixed(member, "prepare", invalid, null)
        }
        val after = awaitMember(stepRemainder(step, started))
        check(!after.getBoolean("connected") && !after.getBoolean("prepared") && after.optString("error") == "server.invitation_invalid")
        check(equalJson(before.getJSONArray("saved_sources"), after.getJSONArray("saved_sources"))) { "saved_source_changed_after_invalid_invitation" }
        return JSONObject().put("rejected", true).put("error_code", "server.invitation_invalid")
            .put("original_invitation_sha256", sha(original.toByteArray(Charsets.UTF_8)))
            .put("fixed_invalid_format_not_tls_pin_probe", true).put("phone_tls_bad_pin_proven", false)
            .put("saved_sources_unchanged", true).put("server_password_used", false).put("server", after)
    }

    private fun intentBinding(value: JSONObject): List<String?> = SOURCE_FIELDS.map { value.getJSONObject("source").getString(it) } +
        listOf(value.getString("mutation_id"), value.getString("body_sha256"), value.getJSONObject("target").getString("kind"),
            value.getJSONObject("target").let { it.optString("member_id").ifEmpty { it.optString("thread_id") }.ifEmpty { null } },
            if (value.isNull("reply_to_message_id")) null else value.getString("reply_to_message_id"))

    private fun resolvePersistedOriginal(step: JSONObject): JSONObject {
        val started = SystemClock.elapsedRealtime()
        val id = step.getString("mutation_id")
        lateinit var original: JSONObject
        var dispatched = false
        val before = admitMemberOnce(step, started) { state ->
            check(state.getBoolean("connected"))
            val expectedIdentity = recipe.getJSONObject("expected_identity")
            val source = state.getJSONObject("source")
            check(source.getString("personId") == expectedIdentity.getString("person_id") && source.getString("deviceId") == expectedIdentity.getString("device_id"))
            val rows = state.getJSONArray("intents")
            val matching = (0 until rows.length()).map { rows.getJSONObject(it) }.filter { it.getString("mutation_id") == id }
            check(matching.size == 1) { "exact_persisted_original_intent_required" }
            original = matching.single()
            check(persistedReceiptBindingMatches(intentBinding(step), intentBinding(original), SOURCE_FIELDS.map { source.getString(it) },
                original.getString("state"))) { "persisted_original_binding_mismatch_no_receipt" }
            check(receiptLookups.add(id)) { "original_receipt_lookup_already_issued_no_replay" }
            if (original.getString("state") == "UNKNOWN") {
                fixed(member, "resolve", id)
                dispatched = true
            }
        }
        val after = if (dispatched) awaitMember(stepRemainder(step, started)) else before
        check(equalJson(after.getJSONObject("source"), before.getJSONObject("source"))) { "receipt_source_changed_no_replay" }
        val afterRows = after.getJSONArray("intents")
        val rows = (0 until afterRows.length()).map { afterRows.getJSONObject(it) }
        val current = rows.singleOrNull { it.getString("mutation_id") == id } ?: error("original_intent_missing_after_receipt")
        check(intentBinding(current) == intentBinding(original)) { "original_intent_binding_changed_after_receipt" }
        val oldRows = before.getJSONArray("intents")
        check(rows.map { it.getString("mutation_id") }.toSet() ==
            (0 until oldRows.length()).map { oldRows.getJSONObject(it).getString("mutation_id") }.toSet()) { "receipt_created_another_intent" }
        if (current.getString("state") == "CONFIRMED") check(!current.isNull("message_id") && !current.isNull("thread_id"))
        return JSONObject().put("mutation_id", id).put("body_sha256", step.getString("body_sha256"))
            .put("intent_state", current.getString("state")).put("source", after.getJSONObject("source"))
            .put("persisted_original_before", original).put("original_intent", current)
            .put("exact_persisted_tuple_verified", true).put("receipt_query_dispatched_once", dispatched)
            .put("already_terminal_no_receipt_replay", !dispatched).put("send_dispatched", false)
            .put("original_unknown_preserved_if_unresolved", current.getString("state") == "UNKNOWN")
    }

    private fun draftFence(raw: Any): List<String?> {
        val session = property(raw, "session") ?: error("original_connected_server_required")
        val selected = property(raw, "selected") ?: error("original_selected_conversation_required")
        val source = property(session, "source")!!
        val target = fixed(property(selected, "target")!!, "json") as JSONObject
        return SOURCE_FIELDS.map { property(source, it) as String } + listOf(property(raw, "scopeEpoch").toString(),
            property(session, "epoch").toString(), property(session, "nativeGeneration").toString(), target.getString("kind"),
            target.optString("member_id").ifEmpty { target.optString("thread_id") }.ifEmpty { null }, property(selected, "threadId") as String?)
    }

    private fun typingObserve(step: JSONObject): JSONObject {
        val duration = step.getLong("duration_ms"); check(duration in 1000L..70000L)
        lateinit var originalFence: List<String?>
        var originalDraft = ""
        main {
            val raw = fixed(member, "snapshot")!!
            originalFence = draftFence(raw); originalDraft = property(raw, "draft") as String
        }
        val started = SystemClock.elapsedRealtime()
        var lastDraft = originalDraft
        var updates = 0
        var observations = 0
        var nextObservation = started
        var restored = false
        try {
            while (SystemClock.elapsedRealtime() - started < duration) {
                check(remainingMs() > 60000L)
                main {
                    val raw = fixed(member, "snapshot")!!
                    check(draftRestoreAllowed(originalFence, draftFence(raw), property(raw, "draft") as String, lastDraft)) { "typing_scope_or_draft_changed_no_write" }
                    lastDraft = "R2-SYNTHETIC-TYPING-${recipe.getString("nonce")}-${updates + 1}"
                    fixed(member, "setDraft", lastDraft)
                    updates++
                }
                if (SystemClock.elapsedRealtime() >= nextObservation) {
                    emit("typing_server_snapshot_observed", JSONObject().put("id", step.getString("id"))
                        .put("elapsed_ms", SystemClock.elapsedRealtime() - started).put("server", server()))
                    observations++; nextObservation = SystemClock.elapsedRealtime() + 10000L
                }
                SystemClock.sleep(maxOf(1L, minOf(1000L, duration - (SystemClock.elapsedRealtime() - started))))
            }
        } finally {
            main {
                val raw = fixed(member, "snapshot")!!
                val currentFence = runCatching { draftFence(raw) }.getOrNull()
                if (currentFence != null && draftRestoreAllowed(originalFence, currentFence, property(raw, "draft") as String, lastDraft)) {
                    fixed(member, "setDraft", originalDraft); restored = true
                }
            }
        }
        check(restored) { "typing_original_draft_not_restored_scope_changed_hold" }
        return JSONObject().put("actual_elapsed_ms", SystemClock.elapsedRealtime() - started).put("draft_updates", updates)
            .put("pure_snapshot_observations", observations).put("original_draft_restored", true)
            .put("draft_body_exported", false).put("submit_dispatched", false).put("refresh_dispatched", false).put("server", server())
    }

    private fun observeServer(step: JSONObject): JSONObject {
        val duration = step.getLong("duration_ms"); check(duration in 1000L..180000L)
        val before = server(); check(before.getBoolean("connected"))
        val started = SystemClock.elapsedRealtime(); var observations = 0
        do {
            check(remainingMs() > 60000L)
            val snapshot = server()
            check(equalJson(before.getJSONObject("source"), snapshot.optJSONObject("source")) &&
                before.getLong("scope_epoch") == snapshot.getLong("scope_epoch")) { "observation_source_changed" }
            emit("passive_server_snapshot_observed", JSONObject().put("id", step.getString("id"))
                .put("elapsed_ms", SystemClock.elapsedRealtime() - started).put("server", snapshot))
            observations++
            SystemClock.sleep(maxOf(1L, minOf(10000L, duration - (SystemClock.elapsedRealtime() - started))))
        } while (SystemClock.elapsedRealtime() - started < duration)
        return JSONObject().put("actual_elapsed_ms", SystemClock.elapsedRealtime() - started).put("pure_snapshot_observations", observations)
            .put("refresh_dispatched", false).put("workspace_disconnected_for_twenty_minutes_proven", false).put("server", server())
    }

    private fun installation(): JSONObject = main {
        val packageName = "com.yichen.android"
        check(targetContext.packageName == packageName && validatedReleaseSha256 == recipe.getString("release_apk_sha256"))
        val info = targetContext.packageManager.getPackageInfo(packageName, PackageManager.GET_SIGNING_CERTIFICATES)
        val app = info.applicationInfo ?: error("installed_application_info_required")
        val release = File(app.sourceDir).canonicalFile
        check(release.absolutePath == validatedReleasePath && release.length() == validatedReleaseLength && release.lastModified() == validatedReleaseModified)
        val signatures = info.signingInfo?.apkContentsSigners ?: error("installed_signer_observation_required")
        check(signatures.size == 1 && app.uid == Process.myUid())
        JSONObject().put("application_id", packageName).put("uid", app.uid).put("first_install_time_ms", info.firstInstallTime)
            .put("last_update_time_ms", info.lastUpdateTime).put("signing_certificate_sha256", sha(signatures.single().toByteArray()))
            .put("validated_release_apk_sha256", validatedReleaseSha256).put("release_validated_before_activity", true)
            .put("same_uid_as_target_process", true).put("private_store_exported", false)
    }

    private fun installReturnDrop(body: String): () -> Unit {
        val clientField = member.javaClass.getDeclaredField("client").apply { isAccessible = true }
        val client = clientField.get(member)
        val nativeField = client.javaClass.getDeclaredField("native").apply { isAccessible = true }
        val original = nativeField.get(client)
        val api = Class.forName("com.yichen.android.workspace.server.ServerMemberNativePort")
        val session = property(fixed(member, "snapshot")!!, "session")!!
        val handle = property(session, "ownerHandle")
        val epoch = property(session, "epoch")
        val consumed = AtomicBoolean(false)
        val proxy = Proxy.newProxyInstance(api.classLoader, arrayOf(api)) { _, method, arguments ->
            check(method.name == "call" && arguments != null && arguments.size == 4) { "fixed_native_port_call_only" }
            val payload = arguments[1] as JSONObject
            val call = payload.optJSONObject("call")
            val data = call?.optJSONObject("arguments")
            val matching = arguments[0].toString() == "INVOKE" && call?.optString("action") == "conversation.message_send"
            if (matching) check(payload.getString("owner_handle") == handle && payload.getLong("epoch") == (epoch as Number).toLong()
                && data != null && data.getString("body_text") == body && data.getString("mutation_id").matches(Regex("[a-f0-9]{32}")))
            val result = try { method.invoke(original, *arguments) } catch (failure: InvocationTargetException) { throw failure.targetException }
            if (matching && (result as JSONObject).optBoolean("ok") && consumed.compareAndSet(false, true)) {
                nativeField.set(client, original)
                val proof = JSONObject().put("boundary", "real_native_success_to_kotlin_return")
                    .put("mutation_id", data!!.getString("mutation_id")).put("body_sha256", sha(body.toByteArray(Charsets.UTF_8)))
                    .put("real_native_ok", true).put("native_wire_packet_dropped", false).put("native_delegate_restored", true)
                    .put("actual_native_context", returnDropContext(result, data.getString("mutation_id"), (epoch as Number).toLong()))
                runCatching { createJson("return-drop-proof.json", proof); emit("one_successful_native_return_dropped", proof) }
                val type = Class.forName("com.yichen.android.workspace.server.ServerMemberException")
                throw type.getDeclaredConstructor(String::class.java, Boolean::class.javaPrimitiveType, Throwable::class.java)
                    .newInstance("server_member.send_unknown", true, null) as Throwable
            }
            result
        }
        // ART may refuse a final-field replacement. That is a preflight HOLD, before owner.submit.
        nativeField.set(client, proxy)
        check(nativeField.get(client) === proxy) { "native_test_port_not_replaceable_no_send" }
        return { nativeField.set(client, original); check(nativeField.get(client) === original) }
    }

    private fun returnDropContext(raw: JSONObject, mutationId: String, epoch: Long): JSONObject {
        val unavailable = JSONObject().put("available", false).put("provenance", "native_return_drop_observation")
            .put("reason", "missing_ambiguous_or_invalid_native_send_context")
        return runCatching {
            val diagnostics = raw.optJSONArray("diagnostics") ?: return unavailable
            if (diagnostics.length() !in 1..16) return unavailable
            val rows = (0 until diagnostics.length()).mapNotNull { diagnostics.optJSONObject(it) }.filter {
                it.optString("stage") == "native_wire" && it.optString("action") == "conversation.message_send" &&
                    it.optString("mutation_id") == mutationId
            }
            if (rows.size != 1) return unavailable
            val row = rows.single()
            val observedEpoch = row.opt("owner_epoch").let { value -> when (value) { is Long -> value; is Int -> value.toLong(); else -> null } }
            check(returnDropNativeContextMatches(mutationId, epoch, observedEpoch, row.opt("ok") == true, row.optString("code"),
                row.optString("effect"), row.optString("recovery"), row.opt("dispatch_started") == true,
                listOf("source_digest", "session_digest", "request_id", "correlation_id").map { row.opt(it) as? String }))
            JSONObject().put("available", true).put("provenance", "native_return_drop_observation")
                .put("action", "conversation.message_send").put("effect", "mutation").put("mutation_id", mutationId)
                .put("owner_epoch", epoch).put("dispatch_started", true).also { safe ->
                    for (key in listOf("source_digest", "session_digest", "request_id", "correlation_id")) safe.put(key, row.getString(key))
                }
        }.getOrDefault(unavailable)
    }

    private fun restoreAppearanceForeground(until: Long): JSONObject {
        val originalTask = main { activity.taskId }
        val originalView = main { activity.window.decorView }
        val access = main {
            check(!activity.isFinishing && !activity.isDestroyed)
            val task = checkNotNull(activity.getSystemService(ActivityManager::class.java).appTasks
                .singleOrNull { it.taskInfo.taskId == originalTask })
            task.moveToFront()
            MainActivity::class.java.getDeclaredField("deviceAccess").apply { isAccessible = true }.get(activity)
        }
        val guideField = access.javaClass.getDeclaredField("guideDialog").apply { isAccessible = true }
        var skippedPermissionGuide = false
        var restored = false
        while (SystemClock.elapsedRealtime() < until) {
            restored = main {
                val guide = guideField.get(access) as? AlertDialog
                // Close only this foreground explanation once, then let its queued dismissal finish.
                if (!skippedPermissionGuide && guide?.isShowing == true && guide.window?.decorView?.hasWindowFocus() == true) {
                    val close = checkNotNull(guide.getButton(AlertDialog.BUTTON_NEGATIVE))
                    check(close.isEnabled && close.performClick()) { "optional_permission_guide_close_not_dispatched" }
                    skippedPermissionGuide = true
                }
                // Main-window focus can be transient while its modal is returning.
                guide?.isShowing != true && !activity.isFinishing && !activity.isDestroyed &&
                    activity.taskId == originalTask && activity.hasWindowFocus() &&
                    activity.window.decorView === originalView && originalView.isAttachedToWindow
            }
            if (restored) break
            SystemClock.sleep(50)
        }
        restored = restored && SystemClock.elapsedRealtime() < until
        if (!restored) emit("appearance_foreground_not_restored", main {
            val guide = guideField.get(access) as? AlertDialog
            JSONObject().put("interactive", activity.getSystemService(PowerManager::class.java).isInteractive)
                .put("keyguard_locked", activity.getSystemService(KeyguardManager::class.java).isKeyguardLocked)
                .put("guide_showing", guide?.isShowing == true)
                .put("guide_focused", guide?.window?.decorView?.hasWindowFocus() == true)
                .put("original_view_attached", originalView.isAttachedToWindow)
        })
        check(restored) { "original_appearance_activity_not_restored" }
        return JSONObject().put("same_activity_and_task", true).put("normal_task_move_to_front_calls", 1)
            .put("foreground_observed", true).put("owner_foreground_or_pulse_invoked", false)
            .put("optional_permission_guide_skipped", skippedPermissionGuide)
    }

    private fun observeAppearance(step: JSONObject): JSONObject {
        check(recipe.getString("mode") == "human_no_model" && recipe.has("appearance_assets"))
        val duration = step.getLong("duration_ms"); check(duration == 70000L)
        val originalIdentity = identity()
        val originalSource = personal()
        val started = SystemClock.elapsedRealtime(); var observations = 0
        do {
            check(remainingMs() > 60000L && main { activity.hasWindowFocus() && !activity.isFinishing && !activity.isDestroyed })
            val source = personal()
            check(equalJson(identity(), originalIdentity) && source.opt("scope_epoch") == originalSource.opt("scope_epoch") &&
                source.opt("receive_peer_id") == originalSource.opt("receive_peer_id") &&
                source.opt("selected_peer_id") == originalSource.opt("selected_peer_id") &&
                equalJson(source.getJSONArray("peers"), originalSource.getJSONArray("peers"))) { "appearance_observation_source_changed" }
            emit("passive_foreground_appearance_observation", JSONObject().put("id", step.getString("id"))
                .put("elapsed_ms", SystemClock.elapsedRealtime() - started).put("personal", source))
            observations++
            SystemClock.sleep(maxOf(1L, minOf(10000L, duration - (SystemClock.elapsedRealtime() - started))))
        } while (SystemClock.elapsedRealtime() - started < duration)
        return JSONObject().put("actual_elapsed_ms", SystemClock.elapsedRealtime() - started).put("view_hidden", false)
            .put("foreground_observed", true).put("pure_snapshot_observations", observations)
            .put("restore_or_publication_or_maintenance_dispatched", false)
    }

    private fun appearance(step: JSONObject): JSONObject {
        val started = SystemClock.elapsedRealtime()
        val operation = step.getString("operation")
        val owner = main { fixed(hub, "pixelAppearance")!! }
        val scope = fixed(owner, "binding") ?: error("original_pixel_scope_required")
        val current = property(scope, "current") as Function0<*>
        val valid: () -> Boolean = { current.invoke() == true && fixed(owner, "binding") === scope }
        check(valid())
        val foregroundProof = if (operation == "appearance_snapshot") null else {
            val originalIdentity = identity()
            check(step.getLong("timeout_ms") - (SystemClock.elapsedRealtime() - started) >= 45000L && remainingMs() > 105000L)
            restoreAppearanceForeground(minOf(started + 6000L, started + step.getLong("timeout_ms") - 45000L)).also {
                check(valid() && equalJson(identity(), originalIdentity)) { "appearance_restore_changed_original_scope" }
            }
        }
        var selection = fixed(owner, "load", scope)!!
        var snapshot = property(selection, "snapshot")!!
        val library = property(property(selection, "store")!!, "library")!!
        when (operation) {
            "appearance_reset" -> fixed(library, "reset", snapshot, valid)
            "appearance_import_custom", "appearance_import_metadata" -> {
                val name = if (operation == "appearance_import_custom") "joint-appearance-custom.zip" else "joint-appearance-metadata.zip"
                val bytes = asset(name, 12 * 1024 * 1024)
                check(sha(bytes) == recipe.getJSONObject("appearance_assets").getString(name))
                val prepared = bytes.inputStream().use { fixed(library, "prepare", it, name, valid)!! }
                try {
                    val character = property(property(prepared, "material")!!, "character")!!
                    val id = property(character, "id") as String
                    fixed(library, "publish", snapshot, prepared, operation == "appearance_import_metadata", valid)
                    selection = fixed(owner, "load", scope)!!
                    snapshot = property(selection, "snapshot")!!
                    fixed(library, "select", snapshot, id, valid)
                } finally { fixed(library, "discard", prepared) }
            }
        }
        selection = fixed(owner, "load", scope)!!
        snapshot = property(selection, "snapshot")!!
        val source = property(selection, "source")!!
        val manifest = fixed(source, "manifestForNative") as String
        val assets = rows(source, "assets") { ids(it, listOf("id", "sha256", "byteLength", "width", "height")) }
        if (operation != "appearance_snapshot") main { fixed(personalOwner, "appearanceChanged") }
        val result = JSONObject().put("selected", property(snapshot, "selected")).put("library_revision", property(snapshot, "revision"))
            .put("manifest_sha256", sha(manifest.toByteArray(Charsets.UTF_8))).put("assets", assets)
            .put("scope_generation", property(scope, "generation")).put("publication_h2_network_bytes", JSONObject.NULL)
            .put("evidence_class", "NORMAL_LOCAL_APPEARANCE_LIBRARY_NOT_REMOTE_H2_PASS")
        if (foregroundProof != null) result.put("foreground_restore", foregroundProof)
        if (operation != "appearance_snapshot") result.put("native_projection",
            appearanceProjection(step, started, owner, scope, snapshot, manifest, assets))
        return result
    }

    private fun appearanceProjection(step: JSONObject, started: Long, owner: Any, scope: Any,
        snapshot: Any, manifest: String, assets: JSONArray): JSONObject {
        val current = property(scope, "current") as Function0<*>
        fun valid() = current.invoke() == true && fixed(owner, "binding") === scope
        check(valid()) { "original_pixel_scope_changed" }
        val field = personalOwner.javaClass.getDeclaredField("identityPort").apply { isAccessible = true }
        val port = field.get(personalOwner) ?: error("original_workspace_identity_port_required")
        val contract = Class.forName("com.yichen.android.workspace.WorkspaceIdentityPort")
        check(field.type == contract && contract.isInstance(port))
        val invoke = port.javaClass.getMethod("invoke", String::class.java, JSONObject::class.java)
        check(invoke.returnType == JSONObject::class.java)
        check(manifest.toByteArray(Charsets.UTF_8).size in 1..128 * 1024)
        // The existing native-only port may wait 45s; neither this step nor the recipe gets a fresh clock.
        check(step.getLong("timeout_ms") - (SystemClock.elapsedRealtime() - started) >= 45000L && remainingMs() > 105000L) {
            "original_appearance_budget_cannot_cover_native_projection"
        }
        val projected = invoke.apply { isAccessible = true }.invoke(port, "pixel_appearance_version", JSONObject().put("manifest_json", manifest)) as JSONObject
        check(SystemClock.elapsedRealtime() - started < step.getLong("timeout_ms") && remainingMs() > 60000L) {
            "native_appearance_projection_returned_after_original_deadline"
        }
        check(valid() && field.get(personalOwner) === port) { "original_pixel_scope_or_port_changed" }
        check(projected.keys().asSequence().toSet() == setOf("native_generation", "source_ref", "content_version", "manifest_json"))
        val generation = projected.getLong("native_generation")
        check(generation >= 0L && generation == (property(scope, "generation") as Number).toLong())
        val source = projected.getJSONObject("source_ref")
        check(source.keys().asSequence().toSet() == setOf("person_id", "device_id", "source_workspace_id", "software_id"))
        val expected = recipe.getJSONObject("expected_identity")
        check(source.getString("person_id") == expected.getString("person_id") && source.getString("device_id") == expected.getString("device_id")
            && source.getString("software_id") == "beichen" && source.getString("source_workspace_id").toByteArray(Charsets.UTF_8).size in 1..512
            && source.getString("source_workspace_id").none { it.isWhitespace() || it.isISOControl() })
        val version = projected.getString("content_version")
        check(version.matches(Regex("[a-f0-9]{64}")))
        val wire = projected.getString("manifest_json")
        check(wire.toByteArray(Charsets.UTF_8).size in 1..512 * 1024)
        val parsed = JSONObject(wire)
        check(parsed.keys().asSequence().toSet() == setOf("character", "assets")
            && parsed.getJSONObject("character").getString("ownerId") == source.getString("person_id"))
        val nativeAssets = parsed.getJSONArray("assets")
        check(assets.length() <= 512 && nativeAssets.length() == assets.length())
        val originals = (0 until assets.length()).associate { index -> assets.getJSONObject(index).let { it.getString("id") to it } }
        check(originals.size == assets.length())
        val seen = HashSet<String>()
        for (index in 0 until nativeAssets.length()) {
            val asset = nativeAssets.getJSONObject(index)
            check(asset.keys().asSequence().toSet() == setOf("asset_id", "sha256", "byte_length", "mime_type"))
            val id = asset.getString("asset_id"); val original = originals[id] ?: error("native_projection_asset_not_local")
            check(seen.add(id) && asset.getString("sha256") == original.getString("sha256")
                && asset.getLong("byte_length") == original.getLong("byteLength") && asset.getString("mime_type") == "image/png")
        }
        val reloaded = fixed(owner, "load", scope)!!
        val after = property(reloaded, "snapshot")!!
        val afterSource = property(reloaded, "source")!!
        check(valid() && field.get(personalOwner) === port && property(after, "selected") == property(snapshot, "selected")
            && property(after, "revision") == property(snapshot, "revision") && fixed(afterSource, "manifestForNative") == manifest
            && rows(afterSource, "assets") { ids(it, listOf("id", "sha256", "byteLength", "width", "height")) }.toString() == assets.toString()) {
            "local_appearance_changed_during_native_projection"
        }
        val result = JSONObject().put("native_generation", generation).put("source_ref", source).put("content_version", version)
            .put("manifest_sha256", sha(wire.toByteArray(Charsets.UTF_8))).put("asset_count", nativeAssets.length())
            .put("evidence_class", "NORMAL_NATIVE_LOCAL_RENDERING_PROJECTION_NOT_PUBLICATION")
        check(SystemClock.elapsedRealtime() - started < step.getLong("timeout_ms") && remainingMs() > 60000L)
        return result
    }

    private fun idleOriginalIdentity(): JSONObject? {
        check(Looper.myLooper() == Looper.getMainLooper())
        val state = fixed(hub, "snapshot")!!
        val raw = property(state, "identity") as JSONObject
        if (raw.opt("authenticated") == true) authenticatedIdentityObserved = true
        return raw.takeIf { property(state, "identityBusy") == false && it.optString("state") != "initializing" &&
            !it.optBoolean("native_identity_unknown") }
    }
    private fun originalWorkspaceIdentityReady(raw: JSONObject): Boolean {
        val companion = Class.forName("com.yichen.android.workspace.WorkspaceAuth").getField("Companion").get(null)
        return fixed(companion, "from", raw) != null
    }
    private fun identity(): JSONObject = main {
        val raw = fixed(hub, "currentIdentity") as JSONObject
        if (raw.opt("authenticated") == true) authenticatedIdentityObserved = true
        if (raw.optBoolean("authenticated")) {
            val expected = recipe.getJSONObject("expected_identity")
            check(raw.getString("formal_person_id") == expected.getString("person_id") && raw.getString("device_id") == expected.getString("device_id"))
        }
        JSONObject().also { safe -> for (key in listOf("authenticated", "generation", "formal_person_id", "device_id", "source_workspace_id"))
            if (raw.has(key)) safe.put(key, raw.get(key)) }
    }
    private fun publicContent(message: Any): JSONObject {
        val content = property(message, "content")
        if (content == null) return JSONObject().put("content", JSONObject.NULL).put("content_sha256", JSONObject.NULL)
        val value = fixed(content, "value") as JSONObject
        val canonical = property(content, "json") as String
        return JSONObject().put("content", value).put("content_sha256",
            sha(("[\"yichen.conversation.content.v1\"," + canonical + "]").toByteArray(Charsets.UTF_8)))
    }

    private fun observeMedia(step: JSONObject, serverOrigin: Boolean): JSONObject {
        val started = SystemClock.elapsedRealtime()
        val expected = step.getJSONObject("media_expectation")
        val conversation = expected.getString("conversation_id")
        val source = expected.getJSONObject("source")
        val author = expected.getJSONObject("author")
        val parts = expected.getJSONArray("parts")
        check(conversation.matches(Regex("[a-f0-9]{32}")) && parts.length() in 1..40)
        if (expected.has("nonce")) {
            val nonce = expected.getString("nonce")
            val stickerNonce = nonce.matches(Regex("[a-f0-9]{32}"))
            check(stickerNonce || nonce.matches(Regex("R16-ANDROID-SIMULATED-[A-Z0-9_-]{32,180}")) ||
                nonce.matches(Regex("PDI-SIMULATED-U[A-F0-9]{16}-[A-Z0-9-]{1,128}")))
            val noncePattern = Regex("(?<![A-Za-z0-9_-])" + Regex.escape(nonce) + "(?![A-Za-z0-9_-])")
            check((0 until parts.length()).any { parts.getJSONObject(it).let { part ->
                part.optString("kind") == "text" && noncePattern.containsMatchIn(part.getString("text")) ||
                    stickerNonce && part.optJSONObject("sticker")?.optJSONArray("tags")?.let { tags ->
                        (0 until tags.length()).any { tags.getString(it) == nonce }
                    } == true
            } })
        } else {
            val steps = recipe.getJSONArray("steps")
            val coldOperations = setOf("identity_snapshot", "unlock_original", "installation_snapshot", "server_snapshot", "server_restore",
                "server_password", "server_visible", "select_public", "select_member", "select_thread", "more_directory", "more_guests",
                "more_threads", "server_disconnect", "personal_snapshot", "personal_select_saved", "personal_select_conversation",
                "personal_receive", "personal_disconnect", "guard_snapshot", "diagnostics", "local_framework_sticker_snapshot")
            check(serverOrigin && recipe.getString("mode") == "human_no_model" &&
                listOf("meme_assets", "sticker_assets", "appearance_assets").none(recipe::has) &&
                (0 until steps.length()).all { steps.getJSONObject(it).getString("operation") in coldOperations } &&
                expected.keys().asSequence().toSet() == setOf("conversation_id", "source", "author", "parts", "message_id", "content_sha256") &&
                expected.getString("message_id").matches(Regex("[a-f0-9]{32}")) &&
                expected.getString("content_sha256").matches(Regex("[a-f0-9]{64}")) && parts.length() == 1) {
                "original_cold_media_anchor_required"
            }
            val original = parts.getJSONObject(0)
            check(original.getString("kind") == "attachment" && original.getString("mime_type") == "image/gif" && original.getBoolean("animated") &&
                original.getJSONObject("meme").getString("id").matches(Regex("m_[a-f0-9]{32}")) &&
                original.getJSONObject("meme").getString("variant") == "original") { "single_original_gif_cold_media_required" }
        }
        fun read() = if (serverOrigin) server() else personal()
        fun inScope(state: JSONObject) = equalJson(state.optJSONObject("source"), source) &&
            state.optString(if (serverOrigin) "selected_thread_id" else "selected_conversation_id") == conversation
        fun matches(message: JSONObject): Boolean {
            if (expected.has("message_id") && message.getString("message_id") != expected.getString("message_id")) return false
            if (expected.has("content_sha256") && message.optString("content_sha256") != expected.getString("content_sha256")) return false
            val actualAuthor = if (serverOrigin) JSONObject().put("member_id", message.getString("author_member_id")) else message.getJSONObject("author")
            if (!equalJson(actualAuthor, author)) return false
            val actual = message.optJSONObject("content")?.optJSONArray("parts") ?: return false
            if (actual.length() != parts.length()) return false
            return (0 until parts.length()).all { index ->
                val wanted = parts.getJSONObject(index); val found = actual.getJSONObject(index)
                if (wanted.getString("kind") != found.getString("kind")) false
                else if (wanted.getString("kind") == "text") wanted.getString("text") == found.getString("text")
                else {
                    val attachment = found.getJSONObject("attachment"); val ref = attachment.getJSONObject("media_ref")
                    listOf("sha256", "byte_length", "mime_type", "width", "height", "animated").all { equalJson(wanted.get(it), ref.get(it)) } &&
                        attachment.getJSONObject("metadata").let { metadata ->
                            val kind = if (wanted.has("sticker")) "sticker" else "meme"
                            metadata.keys().asSequence().toSet() == setOf(kind) && equalJson(wanted.getJSONObject(kind), metadata.optJSONObject(kind))
                        }
                }
            }
        }
        val observed = waitFor(step) {
            identity().also { check(it.getBoolean("authenticated")) }
            read().also { check(inScope(it)) { "original_media_source_or_conversation_changed" } }.takeIf { state ->
                val messages = state.getJSONArray("messages")
                val matching = (0 until messages.length()).map { messages.getJSONObject(it) }.filter(::matches)
                check(matching.size <= 1) { "media_message_match_not_unique" }
                matching.size == 1
            }
        }
        val messages = observed.getJSONArray("messages")
        val message = (0 until messages.length()).map { messages.getJSONObject(it) }.single(::matches)
        val content = message.getJSONObject("content")
        val actualParts = content.getJSONArray("parts")
        val downloads = JSONArray()
        for (index in 0 until actualParts.length()) {
            val part = actualParts.getJSONObject(index)
            if (part.getString("kind") != "attachment") continue
            val ref = part.getJSONObject("attachment").getJSONObject("media_ref")
            val completed = CountDownLatch(1)
            val loaded = AtomicReference<Result<File>?>(null)
            val receive: (Result<File>) -> Unit = { result -> loaded.set(result); completed.countDown() }
            main { fixed(if (serverOrigin) member else personalOwner, "loadMedia", message.getString("message_id"), part.getString("part_id"), receive) }
            val left = minOf(step.optLong("timeout_ms", 30000L) - (SystemClock.elapsedRealtime() - started), remainingMs() - 60000L)
            check(left > 0L && completed.await(left, TimeUnit.MILLISECONDS)) { "original_media_download_timeout_no_retry" }
            val file = loaded.get()!!.getOrThrow()
            val size = ref.getLong("byte_length")
            check(file.isFile && !Files.isSymbolicLink(file.toPath()) && size in 1..32L * 1024 * 1024 && file.length() == size)
            val bytes = file.inputStream().use { stream -> stream.readNBytes((size + 1L).toInt()) }
            val digest = sha(bytes)
            check(bytes.size.toLong() == size && digest == ref.getString("sha256")) { "received_media_bytes_differ_from_source" }
            var mime = ""
            val drawable = ImageDecoder.decodeDrawable(ImageDecoder.createSource(ByteBuffer.wrap(bytes))) { _, info, _ -> mime = info.mimeType }
            val animated = drawable is AnimatedImageDrawable
            check(drawable.intrinsicWidth == ref.getInt("width") && drawable.intrinsicHeight == ref.getInt("height") &&
                mime == ref.getString("mime_type") && animated == ref.getBoolean("animated")) { "received_media_decode_metadata_differs" }
            if (drawable is AnimatedImageDrawable) drawable.stop()
            downloads.put(JSONObject().put("part_id", part.getString("part_id")).put("media_ref", ref)
                .put("observed_sha256", digest).put("observed_byte_length", bytes.size)
                .put("decoded_mime_type", mime).put("decoded_width", drawable.intrinsicWidth).put("decoded_height", drawable.intrinsicHeight)
                .put("decoded_animated", animated).put("normal_owner_load_media", true))
            check(inScope(read())) { "original_media_source_changed_during_download" }
        }
        check(downloads.length() in 1..4)
        return observed.put("media_observation", JSONObject().put("message_id", message.getString("message_id"))
            .put("conversation_id", conversation).put("source", source).put("author", author)
            .put("content", content).put("content_sha256", message.getString("content_sha256"))
            .put("downloads", downloads).put("business_message_submit_called", false))
    }

    private fun server(): JSONObject = main {
        val raw = fixed(member, "snapshot")!!; val session = property(raw, "session")
        val prepared = property(raw, "prepared"); val registration = property(raw, "registration")
        JSONObject().put("revision", property(raw, "revision")).put("scope_epoch", property(raw, "scopeEpoch"))
            .put("draft_sha256", sha((property(raw, "draft") as String).toByteArray(Charsets.UTF_8)))
            .put("busy", property(raw, "busy")).put("error", property(raw, "error") ?: JSONObject.NULL)
            .put("appearance_busy", property(raw, "appearanceBusy")).put("appearance_error", property(raw, "appearanceError") ?: JSONObject.NULL)
            .put("appearance_content_version", property(raw, "appearanceContentVersion") ?: JSONObject.NULL)
            .put("appearance_published", property(raw, "appearancePublished"))
            .put("prepared", property(raw, "prepared") != null).put("connected", session != null)
            .put("prepared_scope", prepared?.let { ids(it, listOf("serverId", "workspaceId", "nativeGeneration", "epoch")) } ?: JSONObject.NULL)
            .put("registration_submitted", property(raw, "registrationSubmitted"))
            .put("registration", registration?.let { ids(it, listOf("state", "applicationId", "retryAfterUnixMillis")) } ?: JSONObject.NULL)
            .put("source", session?.let { source -> property(source, "source")?.let { ids(it, SOURCE_FIELDS) } } ?: JSONObject.NULL)
            .put("native_generation", session?.let { property(it, "nativeGeneration") } ?: JSONObject.NULL)
            .put("session_epoch", session?.let { property(it, "epoch") } ?: JSONObject.NULL)
            .put("saved_sources", rows(raw, "savedSources") { ids(it, listOf("serverId", "workspaceId")) })
            .put("selected", property(raw, "selected") != null)
            .put("selected_thread_id", property(raw, "selected")?.let { property(it, "threadId") } ?: JSONObject.NULL)
            .put("selected_target", property(raw, "selected")?.let { fixed(property(it, "target")!!, "json") } ?: JSONObject.NULL)
            .put("members", rows(raw, "members") { value -> ids(value, listOf("memberId", "isSelf", "roleId"))
                .put("actor_kind", fixed(member, "actorKind", property(value, "memberId")).toString())
                .put("presence", property(value, "presence")?.let { ids(it, listOf("state", "updatedAtUnixMillis", "expiresAtUnixMillis")) } ?: JSONObject.NULL) })
            .put("guests", rows(raw, "guests") { value -> ids(value, listOf("actorId", "enabled"))
                .put("actor_kind", fixed(member, "actorKind", property(value, "actorId")).toString()) })
            .put("threads", rows(raw, "threads") { ids(it, listOf("threadId", "kind", "peerMemberId", "latestThreadSequence",
                "latestWorkspaceEventSequence", "lastReadThreadSequence", "unreadCount")) })
            .put("messages", rows(raw, "messages") { value -> JSONObject().put("message_id", property(value, "messageId"))
                .put("thread_id", property(value, "threadId"))
                .put("author_member_id", property(value, "authorMemberId")).put("thread_sequence", property(value, "threadSequence"))
                .put("body_sha256", sha((property(value, "bodyText") as String).toByteArray(Charsets.UTF_8)))
                .also { publicContent(value).let { content -> it.put("content", content.get("content")).put("content_sha256", content.get("content_sha256")) } } })
            .put("intents", rows(raw, "intents") { value -> JSONObject().put("mutation_id", property(value, "mutationId"))
                .put("state", property(value, "state").toString()).put("source", ids(property(value, "source")!!, SOURCE_FIELDS))
                .put("target", fixed(property(value, "target")!!, "json"))
                .put("body_sha256", sha((property(value, "body") as String).toByteArray(Charsets.UTF_8)))
                .put("reply_to_message_id", property(value, "replyToMessageId") ?: JSONObject.NULL)
                .put("message_id", property(value, "messageId") ?: JSONObject.NULL).put("thread_id", property(value, "threadId") ?: JSONObject.NULL)
                .put("error", property(value, "error") ?: JSONObject.NULL) })
            .put("directory_next", property(raw, "directoryNext") ?: JSONObject.NULL)
            .put("guests_next", property(raw, "guestsNext") ?: JSONObject.NULL)
            .put("threads_next", property(raw, "threadsNext")?.let { ids(it, listOf("snapshotWorkspaceEventSequence", "beforeWorkspaceEventSequence", "beforeThreadId")) } ?: JSONObject.NULL)
            .put("messages_next", property(raw, "messagesNext") ?: JSONObject.NULL)
    }
    private fun personal(): JSONObject = main {
        val raw = fixed(personalOwner, "snapshot")!!
        val selected = property(raw, "selectedPeerId")
        val peers = property(raw, "peers") as List<*>
        val peer = peers.filterNotNull().singleOrNull { property(it, "id") == selected }
        JSONObject().put("online", property(raw, "online")).put("busy", property(raw, "busy"))
            .put("draft_sha256", sha((property(raw, "draft") as String).toByteArray(Charsets.UTF_8)))
            .put("scope_epoch", property(raw, "scopeEpoch")).put("receive_peer_id", property(raw, "receivePeerId") ?: JSONObject.NULL)
            .put("selected_peer_id", property(raw, "selectedPeerId") ?: JSONObject.NULL)
            .put("selected_conversation_id", property(raw, "selectedConversationId") ?: JSONObject.NULL)
            .put("source", peer?.let { JSONObject().put("peer_id", property(it, "id")).put("device_id", property(it, "deviceId"))
                .put("workspace_id", property(it, "workspaceId")) } ?: JSONObject.NULL)
            .put("messages", rows(raw, "messages") { value -> JSONObject().put("message_id", property(value, "id"))
                .put("conversation_id", property(value, "conversationId")).put("mutation_id", property(value, "mutationId") ?: JSONObject.NULL)
                .put("author", (fixed(property(value, "author")!!, "json") as JSONObject).also { it.remove("display_name"); it.remove("avatar_data_url") })
                .put("body_sha256", sha((property(value, "body") as String).toByteArray(Charsets.UTF_8)))
                .also { publicContent(value).let { content -> it.put("content", content.get("content")).put("content_sha256", content.get("content_sha256")) } } })
            .put("error", property(raw, "error") ?: JSONObject.NULL).put("peers", rows(raw, "peers") {
                JSONObject().put("id", property(it, "id")).put("device_id", property(it, "deviceId"))
                    .put("workspace_id", property(it, "workspaceId"))
            })
    }
    private fun receiving(enabled: Boolean, step: JSONObject): JSONObject {
        val read = callback { complete -> main { fixed(personalOwner, "readReceivingSettings", complete) } }
        val revision = read.getLong("revision")
        val result = callback { complete -> main { fixed(personalOwner, "setReceivingEnabled", enabled, revision, complete) } }
        check(result.getBoolean("join_connected_servers") == enabled)
        return result
    }
    private fun acceptedResponseOffRelease(step: JSONObject): JSONObject {
        check(recipe.getString("mode") == "guarded_model" && step.getString("case") == "public")
        val held = waitFor(step) {
            python("response_gate_snapshot_json", "public").also {
                check(it.getString("state") in setOf("armed", "held")) { "accepted_response_gate_already_terminal_no_replay" }
            }.takeIf { it.getString("state") == "held" }
        }
        check(held.getInt("maximum_wait_ms") == 10000 && held.getLong("remaining_ms") > 0L &&
            held.getString("accepted_run_id").matches(Regex("run_[a-f0-9]{32}")) && held.getString("accepted_event_id").isNotEmpty())
        emit("accepted_response_gate_held", held)
        val maximumAt = SystemClock.elapsedRealtime() + held.getLong("remaining_ms")
        fun left(): Long = minOf(maximumAt - SystemClock.elapsedRealtime(), remainingMs()).also {
            check(it > 0L) { "accepted_response_gate_deadline_no_release_or_retry" }
        }
        val before = callback(left()) { complete -> main { fixed(personalOwner, "readReceivingSettings", complete) } }
        check(before.getBoolean("join_connected_servers")) { "receiving_off_before_test_cas_no_replay" }
        val off = callback(left()) { complete -> main {
            fixed(personalOwner, "setReceivingEnabled", false, before.getLong("revision"), complete)
        } }
        check(!off.getBoolean("join_connected_servers") && off.getLong("revision") == before.getLong("revision") + 1)
        emit("accepted_response_gate_normal_settings_off_confirmed", off)
        left()
        val released = python("release_response_gate_json", "public", recipeSha256)
        check(released.getString("state") == "released" && released.getBoolean("normal_receiving_off_observed"))
        return JSONObject().put("accepted_gate", released).put("normal_settings_off", off)
            .put("new_inbound_off_rejection_tested", false).put("receiving_on_cleanup_not_yet_dispatched", true)
    }
    private fun callback(timeoutMs: Long = 30000L, start: (((JSONObject?, String?) -> Unit)) -> Unit): JSONObject {
        val latch = CountDownLatch(1); val value = AtomicReference<JSONObject>(); val failure = AtomicReference<String>()
        start { result, error -> value.set(result); failure.set(error); latch.countDown() }
        check(latch.await(timeoutMs, TimeUnit.MILLISECONDS) && failure.get() == null && value.get() != null) { "normal_owner_callback_unknown_no_replay" }
        return value.get()
    }
    private fun credentials(step: JSONObject): JSONObject {
        val timeout = step.optLong("timeout_ms", 30000L)
        check(timeout in 1000L..300000L)
        val budget = credentialWaitBudgetMs(timeout, remainingMs())
        check(budget >= 1000L) { "original_credential_wait_budget_exhausted_no_auth_dispatch" }
        val end = SystemClock.elapsedRealtime() + budget
        val file = owned("credentials-${sequence + 1}.json")
        emit("awaiting_test_owned_credentials", JSONObject().put("path", file.absolutePath))
        while (!file.isFile && SystemClock.elapsedRealtime() < end && remainingMs() > 60000L) SystemClock.sleep(250)
        check(SystemClock.elapsedRealtime() < end && remainingMs() > 60000L &&
            file.isFile && file.length() in 1..16384 && !Files.isSymbolicLink(file.toPath())) { "original_credential_wait_unknown_no_auth_dispatch" }
        val value = JSONObject(file.readText(Charsets.UTF_8))
        check(file.delete()) { "test_owned_credential_cleanup_failed" }
        return value
    }
    private fun admitMemberOnce(step: JSONObject, started: Long, action: (JSONObject) -> Unit): JSONObject {
        lateinit var before: JSONObject
        waitFor(stepRemainder(step, started)) {
            main {
                val state = server()
                if (state.getBoolean("busy")) null else {
                    stepRemainder(step, started)
                    check(remainingMs() > 60000L) { "original_observation_deadline_reached" }
                    before = state
                    action(state)
                    // Only busy observations repeat, never an action's nullable reflection result.
                    JSONObject()
                }
            }
        }
        return before
    }
    private fun memberActionOnce(step: JSONObject, method: String, vararg arguments: Any?): JSONObject {
        val started = SystemClock.elapsedRealtime()
        admitMemberOnce(step, started) { fixed(member, method, *arguments) }
        return awaitMember(stepRemainder(step, started))
    }

    private fun installNativeCloseObserver() {
        val client = member.javaClass.getDeclaredField("client").apply { isAccessible = true }.get(member)
        val field = client.javaClass.getDeclaredField("native").apply { isAccessible = true }
        val delegate = field.get(client)
        val contract = Class.forName("com.yichen.android.workspace.server.ServerMemberNativePort")
        val observer = Proxy.newProxyInstance(contract.classLoader, arrayOf(contract)) { _, method, arguments ->
            if (method.name != "call") method.invoke(delegate, *(arguments ?: emptyArray()))
            else {
                activeNativeCalls.incrementAndGet()
                try {
                    val args = arguments ?: error("fixed_native_call_arguments_required")
                    val result = try { method.invoke(delegate, *args) as JSONObject }
                    catch (failure: InvocationTargetException) { throw failure.targetException }
                    if (result.opt("ok") == true && result.optJSONObject("result") != null) {
                        val payload = args[1] as JSONObject
                        synchronized(nativeObservationLock) {
                            if ((args[0] as Enum<*>).name == "CLOSE") {
                                observedNativeOwners.remove(payload.getString("owner_handle") + ":" + payload.getLong("epoch"))
                                successfulNativeCloses++
                            } else {
                                val value = result.getJSONObject("result")
                                if (value.has("owner_handle") && value.has("epoch"))
                                    observedNativeOwners.add(value.getString("owner_handle") + ":" + value.getLong("epoch"))
                            }
                        }
                    }
                    result
                } finally { activeNativeCalls.decrementAndGet() }
            }
        }
        field.set(client, observer)
        check(field.get(client) === observer) { "test_close_observer_not_installable_no_business" }
    }

    private fun awaitPersonalWorker(maximumMs: Long = 30000L) {
        val worker = personalOwner.javaClass.getDeclaredField("worker").apply { isAccessible = true }.get(personalOwner) as ExecutorService
        val barrier = CountDownLatch(1)
        worker.execute { barrier.countDown() }
        check(maximumMs > 0L && barrier.await(maximumMs, TimeUnit.MILLISECONDS)) { "personal_normal_worker_not_drained_hold" }
    }

    private fun cleanupFacts(value: JSONObject?): Map<String, Any?>? = value?.let { objectValue ->
        objectValue.keys().asSequence().associateWith { key ->
            when (val fact = objectValue.opt(key)) {
                is JSONObject -> cleanupFacts(fact)
                JSONObject.NULL -> null
                else -> fact
            }
        }
    }

    private fun awaitNormalOwnerDrain(failedCleanup: Boolean = false): JSONObject {
        lastDrainSample = null
        failedCleanupStage = FailedCleanupStage.WORKER_BARRIER
        val workerBarrierCompleted = run { awaitPersonalWorker(); true }
        failedCleanupStage = FailedCleanupStage.DRAIN_OBSERVATION
        val end = if (failedCleanup) SystemClock.elapsedRealtime() + 30000L else
            SystemClock.elapsedRealtime() + minOf(30000L, remainingMs() - 5000L)
        var stable = 0
        var previousProvenance: String? = null
        do {
            val sample = JSONObject().put("cleanup_stage", "drain_observation")
                .put("personal_existing_worker_barrier_completed", workerBarrierCompleted)
            for (field in listOf("hub_outstanding_calls", "bridge_active_and_queued", "observed_native_calls_active",
                    "observed_native_owners_open", "successful_native_close_receipts", "identity_authenticated_for_cleanup",
                    "owner_health_provenance", "owner_health", "cleanup_lifecycle", "lifecycle_observation_stage",
                    "lifecycle_observation_error", "no_runtime_hosts", "runtime_quiet",
                    "server_connected", "personal_receive_peer_present", "sample_clean", "stable_samples")) sample.put(field, JSONObject.NULL)
            lastDrainSample = sample
            val value = main {
                val outstanding = hub.javaClass.getDeclaredField("outstandingCalls").apply { isAccessible = true }.getInt(hub)
                val queues = hub.javaClass.getDeclaredField("requestQueues").apply { isAccessible = true }.get(hub)
                val counts = synchronized(queues) {
                    val map = queues.javaClass.getDeclaredField("executors").apply { isAccessible = true }.get(queues) as Map<*, *>
                    check(queues.javaClass.name == "com.yichen.android.MobileBridgeRequestQueues" && map.keys.all {
                        it is Enum<*> && it.javaClass.name == "com.yichen.android.MobileBridgeLane" && it.name in QUEUE_LANES
                    }) { "fixed_original_queue_lane_required" }
                    map.values.map { executor -> (executor as ThreadPoolExecutor).let { it.activeCount + it.queue.size } }.sum()
                }
                JSONObject().put("hub_outstanding_calls", outstanding).put("bridge_active_and_queued", counts)
            }
            sample.put("hub_outstanding_calls", value.getInt("hub_outstanding_calls"))
                .put("bridge_active_and_queued", value.getInt("bridge_active_and_queued"))
            val cleanup = python("cleanup_lifecycle_snapshot_json")
            val health = cleanup.optJSONObject("owner_health") ?: JSONObject()
            sample.put("owner_health", cleanup.optJSONObject("owner_health") ?: JSONObject.NULL)
                .put("cleanup_lifecycle", cleanup.optJSONObject("lifecycle") ?: JSONObject.NULL)
                .put("lifecycle_observation_stage", cleanup.opt("observation_stage") ?: JSONObject.NULL)
                .put("lifecycle_observation_error", cleanup.opt("observation_error") ?: JSONObject.NULL)
                .put("identity_authenticated_for_cleanup", cleanup.opt("identity_authenticated") ?: JSONObject.NULL)
            val runs = health.optJSONObject("run_counts") ?: JSONObject()
            val outbox = health.optJSONObject("outbox_counts") ?: JSONObject()
            val ownerQuiet = cleanupWorkQuiet(health.optBoolean("available"), health.optBoolean("execution_activity_available"),
                health.optLong("execution_activity_count", -1),
                listOf("queued", "running", "waiting_for_input", "waiting_for_confirmation").map { runs.optLong(it, -1) } +
                    listOf("pending", "leased", "publication_uncertain").map { outbox.optLong(it, -1) })
            val noRuntimeHosts = cleanup.optJSONObject("no_runtime_hosts")
            val noRuntimeQuiet = cleanupPreauthNoRuntimeHosts(preauthIdentitySnapshotObserved,
                authenticatedIdentityObserved, unlockAttempted, cleanup.opt("identity_authenticated") as? Boolean, cleanupFacts(noRuntimeHosts))
            val lifecycle = cleanup.optJSONObject("lifecycle")
            val provenance = cleanup.optString("provenance")
            val runtimeQuiet = cleanup.opt("schema_version") == 1 && cleanup.opt("provenance") == lifecycle?.opt("provenance") &&
                cleanupLifecycleQuiet(cleanupFacts(lifecycle), ownerQuiet, noRuntimeQuiet, cleanup.opt("identity_authenticated") as? Boolean)
            val sampleProvenance = provenance + ":" + (lifecycle?.optString("reference_token") ?: "")
            sample.put("runtime_quiet", runtimeQuiet).put("owner_health_provenance", provenance)
                .put("no_runtime_hosts", if (noRuntimeQuiet) noRuntimeHosts else JSONObject.NULL)
            val (open, closes) = synchronized(nativeObservationLock) { observedNativeOwners.size to successfulNativeCloses }
            val nativeActive = activeNativeCalls.get()
            sample.put("observed_native_calls_active", nativeActive).put("observed_native_owners_open", open)
                .put("successful_native_close_receipts", closes)
            val serverConnected = server().getBoolean("connected")
            sample.put("server_connected", serverConnected)
            val hasReceivePeer = !personal().isNull("receive_peer_id")
            sample.put("personal_receive_peer_present", hasReceivePeer)
            val clean = cleanupDrainSampleClean(workerBarrierCompleted, listOf(value.getInt("hub_outstanding_calls"),
                value.getInt("bridge_active_and_queued"), nativeActive, open), runtimeQuiet, serverConnected, hasReceivePeer)
            stable = cleanupStableSamples(stable, clean, previousProvenance, sampleProvenance)
            previousProvenance = if (clean) sampleProvenance else null
            sample.put("sample_clean", clean).put("stable_samples", stable)
            if (stable >= 2) return sample.put("original_owner_quiet", true)
                .put("evidence_class", "NORMAL_CLOSE_RETURNS_AND_QUEUES_NOT_TLS_WIRE_CAPTURE")
            SystemClock.sleep(1000)
        } while (SystemClock.elapsedRealtime() < end)
        error("normal_owner_native_close_or_queue_drain_unproven_hold")
    }

    private fun awaitMember(step: JSONObject): JSONObject = waitFor(step) { server().takeIf { !it.getBoolean("busy") } }
    private fun stepRemainder(step: JSONObject, started: Long): JSONObject {
        val remaining = step.optLong("timeout_ms", 30000L) - (SystemClock.elapsedRealtime() - started)
        check(remaining >= 1000L) { "original_step_observation_deadline_reached_no_replay" }
        return JSONObject(step.toString()).put("timeout_ms", remaining)
    }
    private fun waitFor(step: JSONObject, read: () -> JSONObject?): JSONObject {
        val maximum = when (step.optString("operation")) {
            "await_model_case", "await_host_window" -> 1_800_000L
            "await_model_complete" -> 900_000L
            "await_framework_sticker_ingress" -> 720_000L
            else -> 300_000L
        }
        val duration = step.optLong("timeout_ms", 30000L); check(duration in 1000L..maximum)
        val end = SystemClock.elapsedRealtime() + minOf(remainingMs() - 60000L, duration)
        check(end > SystemClock.elapsedRealtime()) { "original_observation_deadline_reached" }
        do { read()?.let { return it }; SystemClock.sleep(250) } while (SystemClock.elapsedRealtime() < end && remainingMs() > 60000L)
        error("observation_unknown_no_replay")
    }
    private fun remainingMs() = minOf(deadline - System.currentTimeMillis(), monotonicDeadline - SystemClock.elapsedRealtime())
    private fun preserveAppearanceDiagnosticLog() {
        // Instrumentation.onCreate precedes Application.onCreate, where the real logger is installed.
        val logger = Class.forName("com.yichen.android.MobileDiagnosticLog")
        check(logger.getDeclaredField("directory").apply { isAccessible = true }.get(null) == null) { "diagnostic_log_already_installed" }
        val files = targetContext.filesDir.canonicalFile
        val directory = File(files, "diagnostic-logs")
        check(directory.canonicalFile.parentFile == files && !Files.isSymbolicLink(directory.toPath()) &&
            (!directory.exists() || directory.isDirectory))
        val source = File(directory, "${LocalDate.now()}.log")
        check(source.canonicalFile.parentFile == directory.canonicalFile && !Files.isSymbolicLink(source.toPath()))
        val present = source.exists()
        val bytes = if (present) source.length() else 0L
        var preserved: File? = null
        if (present) {
            check(source.isFile)
            val archiveRoot = File(directory, "pdi-archive")
            check(archiveRoot.canonicalFile.parentFile == directory.canonicalFile && !Files.isSymbolicLink(archiveRoot.toPath()))
            if (!archiveRoot.exists()) Files.createDirectory(archiveRoot.toPath())
            check(archiveRoot.isDirectory && archiveRoot.canonicalFile.parentFile == directory.canonicalFile &&
                !Files.isSymbolicLink(archiveRoot.toPath()))
            val archive = File(archiveRoot, recipe.getString("nonce"))
            check(archive.canonicalFile.parentFile == archiveRoot.canonicalFile && !Files.isSymbolicLink(archive.toPath()))
            Files.createDirectory(archive.toPath())
            check(archive.canonicalFile.parentFile == archiveRoot.canonicalFile && !Files.isSymbolicLink(archive.toPath()))
            preserved = File(archive, source.name)
            check(preserved.canonicalFile.parentFile == archive.canonicalFile && !Files.isSymbolicLink(preserved.toPath()) && !preserved.exists())
            Files.move(source.toPath(), preserved.toPath())
            check(!source.exists() && preserved.isFile && preserved.length() == bytes)
        }
        createJson("appearance-diagnostic-log-preserved.json", JSONObject().put("schema_version", 1).put("test_only", true)
            .put("nonce", recipe.getString("nonce")).put("recipe_sha256", recipeSha256)
            .put("original_file_name", source.name).put("original_bytes", bytes).put("source_present", present)
            .put("preserved_path", preserved?.absolutePath ?: JSONObject.NULL).put("per_test_fresh_log", true)
            .put("natural_daily_capacity_proven", false).put("logger_installed_before_preservation", false))
    }
    private fun exportDiagnostics(): JSONObject {
        val file = owned("diagnostic-${sequence + 1}.zip"); check(file.createNewFile())
        val type = Class.forName("com.yichen.android.MobileDiagnosticLog")
        val instance = type.getDeclaredField("INSTANCE").get(null)
        file.outputStream().use { stream -> fixed(instance, "writeArchive", stream) }
        val result = JSONObject().put("path", file.absolutePath).put("sha256", sha(file.readBytes())).put("bytes", file.length())
            .put("exporter", "MobileDiagnosticLog.writeArchive").put("private_database_or_credentials_exported", false)
        emit("diagnostic_archive_exported", result)
        return result
    }
    private fun python(name: String, vararg arguments: Any): JSONObject =
        JSONObject(guard!!.callAttr("get", name)!!.callAttr("__call__", *arguments).toString()).also { result ->
            result.optJSONObject("observation_failure")?.let { failure ->
                stickerObservationFailure = failure
                error("framework_sticker_observation_failed")
            }
        }
    private fun guardSnapshot(): JSONObject = python(if (recipe.getString("mode") == "guarded_model") "snapshot_json" else "preparation_snapshot_json")
    private fun asset(name: String, limit: Int): ByteArray = context.assets.open(name).use { stream ->
        val bytes = stream.readBytes(); check(bytes.size <= limit); bytes
    }
    private fun owned(name: String): File = File(output, name).also {
        check(it.canonicalFile.parentFile == output && !Files.isSymbolicLink(it.toPath()))
    }
    private fun createJson(name: String, value: JSONObject) { val file = owned(name); check(file.createNewFile()); file.writeText(value.toString(), Charsets.UTF_8) }
    @Synchronized private fun emit(stage: String, value: JSONObject) {
        sequence++
        val record = JSONObject().put("schema_version", 1).put("stage", stage).put("sequence", sequence)
            .put("nonce", recipe.optString("nonce")).put("process_id", Process.myPid())
            .put("at_unix_ms", System.currentTimeMillis()).put("elapsed_realtime_ms", SystemClock.elapsedRealtime())
            .put("evidence_class", "FINITE_NORMAL_OWNER_ACTION_NOT_AUTOMATIC_ACCEPTANCE").put("observation", value)
        sendStatus(1, Bundle().apply { putString("stream", record.toString() + "\n") })
    }
    private fun reportFailure(failure: Throwable, stage: String) {
        val original = if (failure is InvocationTargetException) failure.targetException else failure
        val type = original.javaClass.name
        failureDiagnostic = runCatching { safeFailureDiagnostic(original) }.getOrNull()
        if (finishRejectedBeforeOwner(type, stage)) return
        if (guard != null) newAdmissionsClosed = runCatching { python("freeze_json").getBoolean("frozen") }.getOrDefault(false)
        if (::output.isInitialized) runCatching { exportDiagnostics() }
        val safe = JSONObject().put("error_type", type).put("business_replayed", false).put("application_process_killed", false)
            .put("failure_diagnostic", failureDiagnostic ?: JSONObject.NULL)
            .put("cleanup_stage", if (lastDrainSample != null || failedCleanupStage == FailedCleanupStage.WORKER_BARRIER)
                failedCleanupStage.name.lowercase() else JSONObject.NULL)
            .put("last_drain_sample", lastDrainSample ?: JSONObject.NULL)
        if (guard != null && ::recipe.isInitialized && recipe.has("server_grant_return_fault"))
            runCatching { guardSnapshot().optJSONObject("server_grant_return_fault") }.getOrNull()?.let {
                safe.put("server_grant_return_fault", it)
            }
        if (::recipe.isInitialized) emit(stage, safe)
        else sendStatus(2, Bundle().apply { putString("stream", safe.put("stage", stage).toString() + "\n") })
        if (::recipe.isInitialized && ::output.isInitialized) awaitFailedCleanup()
    }
    private fun safeFailureDiagnostic(failure: Throwable): JSONObject = JSONObject().also { value ->
        val frame = failure.stackTrace.firstNotNullOfOrNull {
            safeFailureFrame(it.className, it.fileName, it.methodName, it.lineNumber)
        }
        value.put("project_site", frame?.let { JSONObject().put("file", it[0]).put("method", it[1]).put("line", it[2].toInt()) } ?: JSONObject.NULL)
            .put("fixture_import", fixtureImportFailure ?: JSONObject.NULL)
            .put("sticker_observation", stickerObservationFailure ?: JSONObject.NULL)
            .put("installed_release_hash_observed", validatedReleaseSha256.matches(Regex("[a-f0-9]{64}")))
            .put("release_verified_before_directory", validatedReleasePath.isNotEmpty())
            .put("output_initialized", ::output.isInitialized).put("process_uid", Process.myUid())
            .put("instrumentation_context_uid", runCatching { context.applicationInfo.uid }.getOrNull() ?: JSONObject.NULL)
            .put("target_context_uid", runCatching { targetContext.applicationInfo.uid }.getOrNull() ?: JSONObject.NULL)
            .put("instrumentation_package", runCatching { context.packageName.takeIf { it == "com.yichen.android.test" } }.getOrNull() ?: JSONObject.NULL)
            .put("target_package", runCatching { targetContext.packageName.takeIf { it == "com.yichen.android" } }.getOrNull() ?: JSONObject.NULL)
    }
    private fun finishRejectedBeforeOwner(type: String, originalStage: String): Boolean = runCatching {
        main {
            val pythonAbsent = runCatching { !Python.isStarted() }.getOrNull()
            val singletonAbsent = runCatching {
                Class.forName("com.yichen.android.HubOwner").getDeclaredField("instance").apply { isAccessible = true }.get(null) == null
            }.getOrNull()
            val localOwnersAbsent = !::activity.isInitialized && !::hub.isInitialized && !::member.isInitialized && !::personalOwner.isInitialized
            val nativeOwners = synchronized(nativeObservationLock) { observedNativeOwners.size }
            if (!preOwnerFailureNoEffect(pythonAbsent, pythonStartAttempted, activityStartAttempted, guard == null,
                    localOwnersAbsent, singletonAbsent, activeNativeCalls.get(), nativeOwners, successfulNativeCloses)) return@main false
            val proof = JSONObject().put("error_type", type).put("original_failure_stage", originalStage)
                .put("failure_diagnostic", failureDiagnostic ?: JSONObject.NULL)
                .put("business_acceptance", false).put("python_absent_observed", true).put("python_start_attempted", false)
                .put("activity_start_attempted", false).put("original_hub_singleton_absent_observed", true)
                .put("local_owner_references_absent", true).put("observed_native_calls_active", 0)
                .put("observed_native_owners_open", 0).put("native_close_calls_dispatched", 0)
                .put("no_owner_or_native_work_started", true).put("application_process_killed", false)
            if (::output.isInitialized) createJson("pre-owner-rejection-no-effect.json", proof)
            if (::recipe.isInitialized) emit("failed_pre_owner_no_effect_not_business_pass", proof)
            else sendStatus(2, Bundle().apply { putString("stream", proof.put("stage", "failed_pre_owner_no_effect_not_business_pass").toString() + "\n") })
            finish(2, Bundle().apply { putString("stream", "FAILED_PREFLIGHT_NO_OWNER_OR_NATIVE_WORK_NOT_ACCEPTANCE\n") })
            true
        }
    }.getOrDefault(false)
    private fun awaitFailedCleanup() {
        val end = SystemClock.elapsedRealtime() + 1_800_000L
        repeat(3) {
            val expected = sequence + 1
            val file = owned("abort-$expected.json")
            emit("awaiting_explicit_failed_test_cleanup", JSONObject().put("path", file.absolutePath)
                .put("recipe_sha256", recipeSha256).put("business_acceptance", false)
                .put("new_model_admissions_frozen", newAdmissionsClosed).put("maximum_consent_wait_ms", 1_800_000L))
            while (!file.isFile && SystemClock.elapsedRealtime() < end) SystemClock.sleep(250)
            if (!file.isFile) {
                emit("failed_cleanup_consent_deadline_hold_original_process_retained", JSONObject().put("business_acceptance", false)); return
            }
            try {
                check(file.length() in 1..4096 && !Files.isSymbolicLink(file.toPath()))
                val request = JSONObject(file.readText(Charsets.UTF_8))
                check(request.keys().asSequence().toSet() == setOf("nonce", "recipe_sha256", "expected_sequence",
                    "acknowledge_failed_test_cleanup", "business_acceptance"))
                check(request.getString("nonce") == recipe.getString("nonce") && request.getString("recipe_sha256") == recipeSha256 &&
                    request.getInt("expected_sequence") == expected && request.getBoolean("acknowledge_failed_test_cleanup") &&
                    !request.getBoolean("business_acceptance"))
                createJson("abort-$expected-claim.json", request)
            } catch (_: Throwable) {
                emit("failed_cleanup_draft_rejected_no_effect", JSONObject().put("business_acceptance", false)
                    .put("normal_close_dispatched", false).put("consumed_sequence", expected))
                return@repeat
            }
            try {
                lastDrainSample = null
                failedCleanupStage = FailedCleanupStage.ADMISSION_FREEZE
                newAdmissionsClosed = python("freeze_json").optBoolean("frozen")
                check(newAdmissionsClosed) { "model_admission_freeze_unproven_hold" }
                check(::member.isInitialized && ::personalOwner.isInitialized && ::hub.isInitialized) { "original_owner_interface_unavailable_hold" }
                failedCleanupStage = FailedCleanupStage.NORMAL_CLOSE
                main { fixed(member, "retire"); fixed(personalOwner, "disconnect") }
                val proof = awaitNormalOwnerDrain(failedCleanup = true)
                    .put("business_acceptance", false).put("accepted_outputs_and_unknown_intents_preserved", true)
                    .put("normal_owner_close_only_no_message_or_receipt_replay", true)
                failedCleanupStage = FailedCleanupStage.DRAIN_RECEIPT
                createJson("abort-$expected-drain-result.json", proof)
                emit("failed_test_normal_owner_drain_completed_not_business_pass", proof)
                failedCleanupStage = FailedCleanupStage.TERMINAL_FINISH
                finish(2, Bundle().apply { putString("stream", "FAILED_TEST_NORMAL_OWNER_DRAIN_NOT_ACCEPTANCE\n") })
            } catch (_: Throwable) {
                emit("failed_test_normal_close_or_active_work_hold_original_process_retained", JSONObject().put("business_acceptance", false)
                    .put("normal_close_outcome", "unknown_no_replay").put("cleanup_stage", failedCleanupStage.name.lowercase())
                    .put("last_drain_sample", lastDrainSample ?: JSONObject.NULL))
            }
            return
        }
        emit("failed_cleanup_draft_bound_hold_original_process_retained", JSONObject().put("business_acceptance", false))
    }
    private fun <T> main(block: () -> T): T {
        if (Looper.myLooper() == Looper.getMainLooper()) return block()
        val result = AtomicReference<Result<T>>()
        runOnMainSync { result.set(runCatching(block)) }
        return result.get().getOrThrow()
    }
    private fun fixed(target: Any, name: String, vararg arguments: Any?): Any? {
        val candidates = target.javaClass.methods.filter { (it.name == name || it.name.startsWith(name + "$")) && it.parameterCount == arguments.size }
        check(candidates.size == 1) { "fixed_existing_owner_interface_missing" }
        return candidates.single().invoke(target, *arguments)
    }
    private fun property(value: Any, name: String): Any? = fixed(value,
        if (name.startsWith("is") && name.getOrNull(2)?.isUpperCase() == true) name else "get" + name.replaceFirstChar { it.uppercase() })
    private fun ids(value: Any, names: List<String>): JSONObject = JSONObject().also { result -> names.forEach { name ->
        val current = property(value, name); result.put(name, if (current is Enum<*>) current.name else current ?: JSONObject.NULL)
    } }
    private fun rows(value: Any, name: String, project: (Any) -> JSONObject): JSONArray = JSONArray().also { result ->
        val values = property(value, name) as List<*>; check(values.size <= 1024); values.forEach { result.put(project(it!!)) }
    }
    private fun sha(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it.toInt() and 255) }
    private fun installedApkSha256(file: File): String {
        val maximum = 512L * 1024L * 1024L
        val length = file.length(); val modified = file.lastModified()
        check(file.isFile && !Files.isSymbolicLink(file.toPath()) && length in 1L..maximum)
        val digest = MessageDigest.getInstance("SHA-256"); val buffer = ByteArray(64 * 1024); var total = 0L
        file.inputStream().use { input ->
            while (true) {
                val count = input.read(buffer); if (count == -1) break
                total += count; check(total <= maximum); digest.update(buffer, 0, count)
            }
        }
        check(total == length && file.length() == length && file.lastModified() == modified)
        return digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
    }

    companion object {
        private val SOURCE_FIELDS = listOf("serverId", "workspaceId", "memberId", "personId", "deviceId")
        // PDI_SAFE_FAILURE_SITE_BEGIN
        private fun safeFailureFrame(className: String, fileName: String?, method: String, line: Int): List<String>? =
            if (className == "com.yichen.android.PdiJointRecipeInstrumentation" && fileName == "PdiJointRecipeInstrumentation.kt" &&
                method in setOf("onCreate", "onStart", "asset", "installedApkSha256", "execute",
                    "appearance", "appearanceProjection", "restoreAppearanceForeground", "observeAppearance") && line in 1..20000)
                listOf(fileName, method, line.toString()) else null
        // PDI_SAFE_FAILURE_SITE_END
        // PDI_TYPED_PREDICATES_BEGIN
        private fun persistedReceiptBindingMatches(expected: List<String?>, stored: List<String?>,
            currentSource: List<String>, state: String): Boolean = expected.size == 10 && stored.size == 10 &&
            currentSource.size == 5 && expected == stored && expected.take(5) == currentSource && state in setOf("UNKNOWN", "CONFIRMED")
        private fun draftRestoreAllowed(originalFence: List<String?>, currentFence: List<String?>,
            currentDraft: String, lastOwnedDraft: String): Boolean = originalFence.size == 11 && originalFence == currentFence && currentDraft == lastOwnedDraft
        // PDI_TYPED_PREDICATES_END
        // PDI_APPEARANCE_CHECKPOINT_PREDICATES_BEGIN
        private fun appearanceCheckpointId(origin: String, appearanceCase: String, phase: String): String? {
            if (origin !in setOf("personal", "server") || appearanceCase !in setOf("default", "custom", "metadata_only", "restore_default") ||
                phase !in setOf("before_first_publication", "after_cold_restore", "case_captured")) return null
            if (phase != "case_captured" && !(phase == "before_first_publication" && appearanceCase == "default") &&
                !(phase == "after_cold_restore" && appearanceCase == "metadata_only")) return null
            return "g4-$origin-${appearanceCase.replace('_', '-')}-${phase.replace('_', '-')}"
        }
        private fun appearanceCheckpointAckMatches(expected: List<String>, actual: List<String?>, expectedSequence: Int,
            actualSequence: Int?, schema: Int?, testOnly: Boolean, noNewSourceAuthority: Boolean, evidenceSha256: String?): Boolean =
            expected.size == 7 && actual == expected && expectedSequence > 0 && actualSequence == expectedSequence && schema == 1 &&
                testOnly && noNewSourceAuthority && evidenceSha256 != null && evidenceSha256.matches(Regex("[a-f0-9]{64}")) && evidenceSha256 != "0".repeat(64)
        private fun returnDropNativeContextMatches(mutationId: String, epoch: Long, observedEpoch: Long?, ok: Boolean,
            code: String, effect: String, recovery: String, dispatchStarted: Boolean, ids: List<String?>): Boolean =
            mutationId.matches(Regex("[a-f0-9]{32}")) && mutationId != "0".repeat(32) && epoch == observedEpoch && ok && code == "ok" &&
                effect == "mutation" && recovery == "never_replay" && dispatchStarted && ids.size == 4 && ids.withIndex().all { (index, value) ->
                    val size = if (index < 2) 64 else 32
                    value != null && value.matches(Regex("[a-f0-9]{$size}")) && value != "0".repeat(size)
                }
        // PDI_APPEARANCE_CHECKPOINT_PREDICATES_END
        // This exact pure predicate is compiled separately by the test-only JVM negative gate.
        // PDI_PRE_OWNER_PREDICATE_BEGIN
        private fun credentialWaitBudgetMs(timeoutMs: Long, remainingMs: Long): Long = minOf(timeoutMs, remainingMs - 60000L)
        private fun cleanupWorkQuiet(available: Boolean, executionAvailable: Boolean, executionCount: Long, counts: List<Long>): Boolean =
            available && executionAvailable && executionCount == 0L && counts.size == 7 && counts.all { it == 0L }
        private fun cleanupPreauthNoRuntimeHosts(preauthObserved: Boolean, authenticatedObserved: Boolean,
            unlockAttempted: Boolean, authenticated: Boolean?, facts: Map<String, Any?>?): Boolean =
            preauthObserved && !authenticatedObserved && !unlockAttempted && authenticated == false && facts != null &&
                facts.keys == setOf("available", "authenticated", "model_owner_absent", "formal_host_absent", "component_host_absent",
                    "workbench_owner_absent", "formal_close_failed", "formal_initialization_failure_absent", "observed_under_bridge_lock", "provenance") &&
                listOf("available", "model_owner_absent", "formal_host_absent", "component_host_absent", "workbench_owner_absent",
                    "formal_initialization_failure_absent", "observed_under_bridge_lock").all { facts[it] == true } &&
                facts["authenticated"] == false && facts["formal_close_failed"] == false &&
                facts["provenance"] == "original_android_bridge_locked_preauth_no_runtime_hosts"
        private fun cleanupLifecycleQuiet(facts: Map<String, Any?>?, ownerQuiet: Boolean, preauthQuiet: Boolean, authenticated: Boolean? = null): Boolean {
            if (facts == null || facts.keys != setOf("available", "provenance", "observed_under_bridge_lock", "bindings_consistent",
                    "formal_close_failed", "formal_initialization_failure_absent", "reference_token", "model", "formal", "component",
                    "workbench", "component_workbench") || facts["available"] != true || facts["observed_under_bridge_lock"] != true ||
                facts["bindings_consistent"] != true || facts["formal_close_failed"] != false || facts["formal_initialization_failure_absent"] != true ||
                facts["provenance"] != "original_android_bridge_locked_cleanup_lifecycle" ||
                (facts["reference_token"] as? String)?.matches(Regex("[a-f0-9]{64}")) != true) return false
            fun absent(value: Map<*, *>?): Boolean = value != null && value.keys == setOf("presence") && value["presence"] == "absent"
            fun zero(value: Any?): Boolean = value is Int && value == 0 || value is Long && value == 0L
            fun driverQuiet(value: Any?): Boolean {
                val driver = value as? Map<*, *> ?: return false
                return absent(driver) || driver.keys == setOf("presence", "active_count") &&
                    driver["presence"] == "present" && zero(driver["active_count"])
            }
            fun formalQuiet(value: Map<*, *>?): Boolean = absent(value) || value != null &&
                value.keys == setOf("presence", "formal_execution_active_count", "business_cleanup_failed", "business_error_absent",
                    "closed", "app_bound", "manual_driver", "automatic_driver") && value["presence"] == "present" &&
                zero(value["formal_execution_active_count"]) && value["business_cleanup_failed"] == false && value["business_error_absent"] == true &&
                value["closed"] == false && value["app_bound"] is Boolean && driverQuiet(value["manual_driver"]) && driverQuiet(value["automatic_driver"])
            val model = facts["model"] as? Map<*, *> ?: return false
            val formal = facts["formal"] as? Map<*, *> ?: return false
            val component = facts["component"] as? Map<*, *> ?: return false
            val workbench = facts["workbench"] as? Map<*, *> ?: return false
            val componentWorkbench = facts["component_workbench"] as? Map<*, *> ?: return false
            val modelAbsent = absent(model)
            val modelQuiet = modelAbsent || model.keys == setOf("presence") && model["presence"] == "present" && ownerQuiet &&
                formal["presence"] == "present" && formal["app_bound"] == true
            val workbenchQuiet = absent(workbench) || workbench.keys == setOf("presence", "identity_change_allowed") &&
                workbench["presence"] == "present" && workbench["identity_change_allowed"] == true && component["presence"] == "present"
            val componentWorkbenchQuiet = absent(componentWorkbench) ||
                componentWorkbench.keys == setOf("presence", "pending_count", "admission_unknown") && componentWorkbench["presence"] == "present" &&
                    zero(componentWorkbench["pending_count"]) && componentWorkbench["admission_unknown"] == false && component["presence"] == "present"
            val allAbsent = listOf(model, formal, component, workbench, componentWorkbench).all { absent(it) }
            return modelQuiet && formalQuiet(formal) && formalQuiet(component) && workbenchQuiet && componentWorkbenchQuiet &&
                (!modelAbsent || absent(formal) || formal["app_bound"] == false) && (absent(component) || component["app_bound"] == false) &&
                (!allAbsent || preauthQuiet || authenticated == true)
        }
        private fun cleanupDrainSampleClean(barrierCompleted: Boolean, nativeCounts: List<Int>, workQuiet: Boolean,
            serverConnected: Boolean, hasReceivePeer: Boolean): Boolean =
            barrierCompleted && nativeCounts.size == 4 && nativeCounts.all { it == 0 } && workQuiet && !serverConnected && !hasReceivePeer
        private fun cleanupStableSamples(previous: Int, clean: Boolean, previousProvenance: String?, provenance: String): Int =
            if (!clean) 0 else if (previousProvenance == provenance) previous + 1 else 1
        private fun targetOutputRootMatches(packageName: String, processUid: Int, targetUid: Int, path: String): Boolean =
            packageName == "com.yichen.android" && processUid >= 10000 && processUid == targetUid && path in setOf(
                "/sdcard/Android/data/com.yichen.android/files", "/storage/emulated/0/Android/data/com.yichen.android/files")
        private fun preOwnerFailureNoEffect(pythonAbsent: Boolean?, pythonAttempted: Boolean, activityAttempted: Boolean,
            guardAbsent: Boolean, localOwnersAbsent: Boolean, singletonAbsent: Boolean?, nativeCalls: Int,
            nativeOwners: Int, nativeCloses: Int): Boolean = pythonAbsent == true && !pythonAttempted && !activityAttempted &&
            guardAbsent && localOwnersAbsent && singletonAbsent == true && nativeCalls == 0 && nativeOwners == 0 && nativeCloses == 0
        // PDI_PRE_OWNER_PREDICATE_END
        private val QUEUE_LANES = setOf("BEICHEN", "SPEECH_INPUT", "USER_ATTACHMENT_IMPORT", "LOCAL_METADATA", "BEICHEN_CHANNELS",
            "WORKBENCH_CHANNELS", "WORKBENCH_CONTROL", "WORKBENCH_EXECUTION", "WORKBENCH_MAINTENANCE", "RESPONSE_ATTACHMENT_EXPORT",
            "IDENTITY", "SERVER_MEMBER_CONTROL", "SERVER_MEMBER_MAINTENANCE", "SERVER_MEMBER_APPEARANCE")
        private val PREPARATION = setOf("identity_snapshot", "unlock_original", "installation_snapshot", "server_snapshot", "server_restore", "server_prepare", "server_password",
            "personal_snapshot", "personal_select_saved", "guard_snapshot", "diagnostics", "server_disconnect", "personal_disconnect", "await_host_window")
    }
}
