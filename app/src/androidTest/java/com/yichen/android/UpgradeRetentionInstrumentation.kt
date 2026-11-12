package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.content.Context
import android.os.Build
import android.os.Bundle
import android.os.Process
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** A two-process, test-APK-only probe. Explicit version pairs preserve older recorded runs. */
class UpgradeRetentionInstrumentation : Instrumentation() {
    private val completed = AtomicBoolean(false)
    private val attemptId = UUID.randomUUID().toString()
    private var arguments = Bundle()
    @Volatile private var directory: File? = null
    @Volatile private var phase = "runner_start"

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        this.arguments = arguments ?: Bundle()
        start()
    }

    override fun onStart() {
        val watchdog = Executors.newSingleThreadScheduledExecutor { task ->
            Thread(task, "yichen-upgrade-probe-watchdog").apply { isDaemon = true }
        }
        watchdog.schedule({
            complete(false, JSONObject().put("stage", "runner_timeout")
                .put("phase", phase)
                .put("error", "upgrade_probe.timeout_restart_required"))
        }, if (arguments.getString("mode") == "export_test_channel") 120 else 360, TimeUnit.SECONDS)
        try {
            phase = "validate_arguments"
            val mode = arguments.getString("mode").orEmpty()
            val nonce = arguments.getString("nonce").orEmpty()
            check(mode in setOf("seed", "verify", "export_test_channel")) { "upgrade_probe.mode_invalid" }
            val repeatArgument = arguments.getString("repeat_verify", "false")
            check(repeatArgument in setOf("true", "false") && (repeatArgument != "true" || mode == "verify")) {
                "upgrade_probe.repeat_verify_invalid"
            }
            val repeatVerify = repeatArgument == "true"
            val alignmentArgument = arguments.getString("beichen_alignment_self", "false")
            check(alignmentArgument in setOf("true", "false") && (alignmentArgument != "true" || mode != "export_test_channel")) {
                "upgrade_probe.beichen_alignment_argument_invalid"
            }
            val testChannelManifestSha256 = arguments.getString("test_channel_manifest_sha256").orEmpty()
            check(testChannelManifestSha256.isEmpty() || (mode == "verify"
                && testChannelManifestSha256.matches(Regex("[0-9a-f]{64}")))) {
                "upgrade_probe.test_channel_manifest_digest_invalid"
            }
            check(nonce.matches(Regex("[0-9a-f]{32,64}"))) { "upgrade_probe.nonce_invalid" }
            val target = targetContext.applicationContext
            phase = "inspect_target_package"
            val info = target.packageManager.getPackageInfo(target.packageName,
                android.content.pm.PackageManager.GET_SIGNING_CERTIFICATES)
            val seedCode = arguments.getString("seed_version_code", "66").toLong()
            val targetCode = arguments.getString("target_version_code", "67").toLong()
            check(seedCode > 0 && targetCode > seedCode) { "upgrade_probe.version_pair_invalid" }
            val expectedCode = if (mode == "seed") seedCode else targetCode
            val expectedName = if (mode == "seed") arguments.getString("seed_version_name", "0.1.65")
                else arguments.getString("target_version_name", "0.1.66")
            check(info.longVersionCode == expectedCode && info.versionName == expectedName) {
                "upgrade_probe.wrong_target_version"
            }
            check(Process.is64Bit() && Build.SUPPORTED_ABIS.contains("arm64-v8a")) {
                "upgrade_probe.arm64_required"
            }
            phase = "inspect_synthetic_sandbox"
            val sandbox = File(target.filesDir, "instrumentation-upgrade-retention").canonicalFile
            val run = File(sandbox, nonce).canonicalFile
            check(run.parentFile == sandbox) { "upgrade_probe.path_invalid" }
            val product = File(target.filesDir, "beichen").canonicalFile
            if (mode == "seed") {
                check(!sandbox.exists() && !product.exists() && !File(target.filesDir, "ui").exists()) {
                    "upgrade_probe.fresh_synthetic_install_required"
                }
                for (domain in listOf("identity", "channels")) {
                    check(!File(target.noBackupFilesDir, "$domain-protected-secrets-v1").exists()) {
                        "upgrade_probe.existing_protected_data"
                    }
                }
                check(run.mkdirs()) { "upgrade_probe.directory_create_failed" }
            } else {
                check(run.isDirectory && File(run, "baseline.json").isFile && product.isDirectory) {
                    "upgrade_probe.old_baseline_missing"
                }
                val seedReport = File(run, "report-seed.json")
                check(seedReport.isFile && JSONObject(seedReport.readText()).optBoolean("passed", false)) {
                    "upgrade_probe.successful_seed_required"
                }
            }
            directory = run
            phase = "claim_synthetic_attempt"
            val attemptFile = when (mode) {
                "seed" -> "seed.attempted"
                "verify" -> "verify-$attemptId.attempted"
                else -> "export-test-channel-$attemptId.attempted"
            }
            check(File(run, attemptFile).createNewFile()) { "upgrade_probe.seed_not_repeatable" }
            phase = "inspect_target_signer"
            val signers = info.signingInfo?.apkContentsSigners ?: error("upgrade_probe.target_signer_missing")
            check(signers.size == 1) { "upgrade_probe.target_signer_count_changed" }
            val signer = signers[0].toByteArray()
            val install = JSONObject().put("uid", target.applicationInfo.uid)
                .put("files_dir", target.filesDir.canonicalPath)
                .put("signing_sha256", digest(signer))
                .put("version_code", info.longVersionCode).put("version_name", info.versionName)
                .put("source_dir", target.applicationInfo.sourceDir)
                .put("native_library_dir", target.applicationInfo.nativeLibraryDir)
                .put("process_id", Process.myPid())
            val ui = if (mode == "export_test_channel") JSONObject().put("applicable", false)
                .put("reason", "bounded_catalog_export_only") else conversationProbe(target, mode, run)
            phase = "copy_product_probe_asset"
            val script = File(run, "upgrade_retention_probe.py")
            context.assets.open("upgrade_retention_probe.py").use { source ->
                script.outputStream().use { destination -> source.copyTo(destination) }
            }
            phase = "start_target_python"
            if (!Python.isStarted()) Python.start(AndroidPlatform(target))
            phase = "private_image_libraries_probe"
            val privateImageLibraries = if (mode != "export_test_channel" && seedCode >= 68L) {
                UpgradePrivateImageLibrariesProbe.run(this, target, mode, run, nonce, repeatVerify)
            } else JSONObject().put("passed", true).put("applicable", false)
            phase = "product_retention_probe"
            val namespace = Python.getInstance().getModule("runpy")
                .callAttr("run_path", script.absolutePath)
            val result = if (mode == "export_test_channel") {
                phase = "export_test_channel_snapshot"
                namespace.callAttr("get", "export_test_channel_json").callAttr("__call__",
                    nonce, run.absolutePath, product.absolutePath, install.toString(),
                    MobileIdentitySecretStore(target), MobileIdentitySecretStore(target, "channels"))
            } else namespace.callAttr("get", "run_probe_json").callAttr("__call__",
                mode, nonce, run.absolutePath, product.absolutePath, install.toString(),
                MobileIdentitySecretStore(target), MobileIdentitySecretStore(target, "channels"), testChannelManifestSha256,
                alignmentArgument == "true")
            val report = JSONObject(result.toString()).put("android_api", Build.VERSION.SDK_INT)
                .put("android_abis", JSONArray(Build.SUPPORTED_ABIS.toList()))
                .put("target_package", target.packageName).put("target_install", install)
                .put("instrumentation_package", context.packageName).put("android_conversations", ui)
                .put("private_image_libraries", privateImageLibraries)
            if (mode == "export_test_channel" && report.optBoolean("passed", false)) {
                phase = "write_test_only_channel_export"
                val manifestBytes = report.getJSONObject("test_channel_manifest").toString().toByteArray(Charsets.UTF_8)
                val exported = File(run, "test-channel-export-$attemptId.json")
                val staged = File(run, "test-channels/volcengine/channel.json")
                check(staged.canonicalFile == staged.absoluteFile) { "upgrade_probe.test_channel_stage_path_invalid" }
                val external = target.getExternalFilesDir(null)?.canonicalFile
                    ?: error("upgrade_probe.test_channel_external_files_unavailable")
                val transferDirectory = File(external, "instrumentation-upgrade-retention-test-channel-export/$nonce/$attemptId")
                check(transferDirectory.canonicalFile == transferDirectory.absoluteFile) {
                    "upgrade_probe.test_channel_transfer_path_invalid"
                }
                val pullable = File(transferDirectory, "channel.json")
                check(!staged.exists() && !transferDirectory.exists()) { "upgrade_probe.test_channel_transfer_exists" }
                check(staged.parentFile!!.isDirectory || staged.parentFile!!.mkdirs()) {
                    "upgrade_probe.test_channel_stage_directory_failed"
                }
                check(transferDirectory.mkdirs()) { "upgrade_probe.test_channel_transfer_directory_failed" }
                check(exported.createNewFile()) { "upgrade_probe.test_channel_export_exists" }
                exported.writeBytes(manifestBytes)
                check(staged.createNewFile()) { "upgrade_probe.test_channel_stage_exists" }
                staged.writeBytes(manifestBytes)
                check(pullable.createNewFile()) { "upgrade_probe.test_channel_pull_exists" }
                pullable.writeBytes(manifestBytes)
                report.put("test_channel_manifest_path", exported.absolutePath)
                    .put("test_channel_manifest_staged_path", staged.absolutePath)
                    .put("test_channel_manifest_pull_path", pullable.absolutePath)
                    .put("test_channel_manifest_file_sha256", digest(manifestBytes))
            }
            phase = "complete"
            complete(report.optBoolean("passed", false) && privateImageLibraries.optBoolean("passed", false), report)
        } catch (error: Throwable) {
            // Exception messages and stack locals may contain synthetic body or credential text.
            complete(false, JSONObject().put("stage", "instrumentation_runner")
                .put("phase", phase).put("safe_stack", UpgradeRetentionReflectionContract.safeStack(error))
                .put("error_type", error.javaClass.name)
                .put("error", error.message?.takeIf { it.startsWith("upgrade_probe.") }
                    ?: "upgrade_probe.runner_failed_details_redacted"))
        } finally {
            watchdog.shutdownNow()
        }
    }

    private fun conversationProbe(target: Context, mode: String, run: File): JSONObject {
        phase = "conversation_reflection"
        // Match the target APK's complete known schema, including the code68 user-attachment tail.
        val loader = target.classLoader
        val storeClass = Class.forName("com.yichen.android.ConversationStore", true, loader)
        val roleClass = Class.forName("com.yichen.android.MessageRole", true, loader)
        val messageClass = Class.forName("com.yichen.android.ChatMessage", true, loader)
        phase = "conversation_open_store"
        val store = storeClass.getDeclaredConstructor(Context::class.java).newInstance(target)
        fun call(name: String, vararg values: Any?): Any? {
            val matched = storeClass.methods.filter { it.name == name && it.parameterTypes.size == values.size }
            check(matched.size == 1) { "upgrade_probe.conversation_method_signature_changed" }
            return matched[0].invoke(store, *values)
        }
        fun field(value: Any, name: String): Any? = value.javaClass.getDeclaredField(name)
            .apply { isAccessible = true }.get(value)
        val baselineFile = File(run, "android-conversations.json")
        try {
            val baseline = if (mode == "seed") null else JSONObject(baselineFile.readText())
            val sessions = if (mode == "seed") {
                phase = "conversation_seed_display"
                call("setDisplayPercent", 100)
                val ids = JSONArray()
                phase = "conversation_message_constructor"
                val constructor = UpgradeRetentionReflectionContract.messageConstructor(messageClass, roleClass)
                phase = "conversation_seed_messages"
                for (index in 1..2) {
                    val metadata = call("create", "LABELLED upgrade conversation $index", "")!!
                    val id = field(metadata, "sessionId") as String
                    ids.put(id)
                    val messages = listOf("USER", "HUB").map { role ->
                        val params = constructor.parameterTypes.mapIndexed { position, type ->
                            when (position) {
                                0 -> roleClass.enumConstants.singleOrNull { it.toString() == role }
                                    ?: error("upgrade_probe.conversation_role_changed")
                                1 -> "LABELLED synthetic upgrade $role body $index"
                                else -> when (type) {
                                    java.lang.Boolean.TYPE -> false
                                    java.util.List::class.java -> emptyList<Any>()
                                    else -> null
                                }
                            }
                        }.toTypedArray()
                        constructor.newInstance(*params)
                    }
                    call("append", id, messages)
                    call("saveViewport", id, "LABELLED retained draft $index", 41 * index, false)
                    call("setWorkModeOverride", id, if (index == 1) "2" else null)
                }
                ids
            } else baseline!!.getJSONArray("sessions")
            phase = "conversation_capture_snapshot"
            val rows = JSONArray()
            for (index in 0 until sessions.length()) {
                val projection = call("projection", sessions.getString(index), 200)!!
                val meta = field(projection, "metadata")!!
                val row = JSONObject()
                for (key in listOf("sessionId", "sequence", "label", "hidden")) row.put(key, field(meta, key))
                for (key in listOf("messageOffset", "draft", "scrollY", "followBottom", "workModeOverride"))
                    row.put(key, field(projection, key) ?: JSONObject.NULL)
                val messages = JSONArray()
                for (message in field(projection, "messages") as List<*>) {
                    val item = JSONObject()
                    for (key in listOf("role", "text", "isError", "previewTruncated", "audioPath",
                        "inputModality", "sourceRunId", "sourceInboundEventId")) {
                        val value = field(message!!, key)
                        item.put(key, if (key == "role") value.toString() else value ?: JSONObject.NULL)
                    }
                    messages.put(item)
                }
                check(messages.length() == 2) { "upgrade_probe.ui_messages_missing" }
                rows.put(row.put("messages", messages))
            }
            val current = JSONObject().put("sessions", sessions).put("rows", rows)
                .put("selected_session", field(call("selected")!!, "sessionId"))
                .put("display_percent", call("displayPercent"))
            if (mode == "seed") {
                check(baselineFile.createNewFile()) { "upgrade_probe.ui_baseline_exists" }
                baselineFile.writeText(current.toString(), Charsets.UTF_8)
            } else check(current.toString() == baseline!!.toString()) { "upgrade_probe.ui_retention_mismatch" }
            return JSONObject().put("passed", true).put("session_count", sessions.length())
                .put("message_count", 4).put("drafts_viewports_modes_exact", true)
                .put("snapshot_sha256", digest(current.toString().toByteArray(Charsets.UTF_8)))
        } finally {
            call("close")
        }
    }

    private fun complete(passed: Boolean, report: JSONObject) {
        if (!completed.compareAndSet(false, true)) return
        report.put("passed", passed).put("attempt_id", attemptId)
        var success = passed
        val name = when (arguments.getString("mode")) {
            "seed" -> "report-seed.json"
            "export_test_channel" -> "report-export-test-channel-$attemptId.json"
            else -> "report-verify-$attemptId.json"
        }
        val file = directory?.let { File(it, name) }
        try {
            file?.writeText(report.toString(), Charsets.UTF_8)
        } catch (_: Exception) {
            success = false
            report.put("passed", false).put("report_write_error", "upgrade_probe.report_write_failed")
        }
        finish(if (success) Activity.RESULT_OK else Activity.RESULT_CANCELED, Bundle().apply {
            putBoolean("passed", success)
            putString("report_json", report.toString())
            putString("report_path", file?.absolutePath.orEmpty())
            putString("stream", "Upgrade retention ${if (success) "PASSED" else "FAILED"}\n$report\n")
        })
    }

    private fun digest(value: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(value)
        .joinToString("") { "%02x".format(it.toInt() and 0xff) }
}

/** Reflection metadata and failure locations only. No exception message or captured data is exported. */
internal object UpgradeRetentionReflectionContract {
    fun messageConstructor(messageClass: Class<*>, roleClass: Class<*>): java.lang.reflect.Constructor<*> {
        val base = listOf(roleClass.name, "java.lang.String", "boolean", "boolean", "com.yichen.android.ChatProgress",
            "java.lang.String", "java.lang.String", "java.lang.String", "java.lang.String", "java.util.List",
            "com.yichen.android.ResponseAttachmentProjection")
        val supported = setOf(base, base + "com.yichen.android.FrameworkStickerProjection",
            base + listOf("com.yichen.android.FrameworkStickerProjection", "com.yichen.android.UserAttachmentProjection"))
        val matched = messageClass.declaredConstructors.filter { !it.isSynthetic && it.parameterTypes.map { type -> type.name } in supported }
        check(matched.size == 1) { "upgrade_probe.chat_message_constructor_signature_changed" }
        return matched[0]
    }

    fun safeStack(error: Throwable): JSONArray = JSONArray(generateSequence(error) { it.cause }.take(4).map { cause ->
        JSONObject().put("error_type", cause.javaClass.name).put("frames", JSONArray(cause.stackTrace.take(12).map { frame ->
            JSONObject().put("class", frame.className).put("method", frame.methodName).put("line", frame.lineNumber)
        }))
    }.toList())
}
