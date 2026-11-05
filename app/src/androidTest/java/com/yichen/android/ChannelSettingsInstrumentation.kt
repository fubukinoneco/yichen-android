package com.yichen.android

import android.app.AlertDialog
import android.app.Instrumentation
import android.content.Intent
import android.os.Bundle
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.Switch
import org.json.JSONObject
import java.io.File
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Test APK only: real pages, registered identity, catalog and Android Keystore. No network. */
class ChannelSettingsInstrumentation : Instrumentation() {
    private lateinit var activity: MainActivity
    private var phase = "save"
    private var password = ""
    private val report = JSONObject().put("passed", false).put("paid_calls", 0)

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        phase = arguments?.getString("phase") ?: "save"
        password = arguments?.getString("loginPassword").orEmpty()
        arguments?.remove("loginPassword")
        start()
    }

    override fun onStart() {
        try {
            check(phase in setOf("save", "reopen"))
            activity = startActivitySync(Intent(Intent.ACTION_MAIN).setClass(targetContext, MainActivity::class.java)
                .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) as MainActivity
            await("identity readiness") { identity().optString("state") !in setOf("", "initializing") }
            if (!main { identity().optBoolean("authenticated") }) {
                main { (tag("identity:password") as EditText).setText(password); click("identity:submit") }
            }
            password = ""
            await("registered login") { identity().optBoolean("authenticated") && identity().optBoolean("formal_ready") }
            for (owner in listOf("beichen", "workbench")) {
                navigate(if (owner == "beichen") "model" else "workbench_model")
                ready()
                val prefix = if (owner == "beichen") "channels" else "workbench_channels"
                val name = "渠道回归 " + owner
                if (phase == "save") {
                    val existing = main { findRow(name)?.getJSONObject("channel")?.getString("channel_id") }
                    main {
                        if (existing == null) click("$prefix:new") else click("$prefix:item:$existing")
                        (tag("$prefix:id") as EditText).setText(name)
                        (tag("$prefix:endpoint") as EditText).setText("https://channel-regression.invalid/v1")
                        (tag("$prefix:secret") as EditText).setText("channel-regression-not-a-real-key")
                        check(descendants(page()).none { it.tag == "$prefix:remember-secret" })
                        click(if (existing == null) "$prefix:model-new" else "$prefix:model:0")
                    }
                    waitForIdleSync()
                    main {
                        val dialog = property(page(), "activeDialog") as AlertDialog
                        val edits = descendants(dialog.window!!.decorView).filterIsInstance<EditText>().toList()
                        edits[0].setText("chat-test"); edits[1].setText("regression-model")
                        check(dialog.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
                    }
                    waitForIdleSync()
                    main {
                        click("$prefix:save")
                    }
                    ready()
                    assertSaved(name)
                    // Empty key on subsequent saves must preserve the encrypted credential.
                    main { (tag("$prefix:endpoint") as EditText).setText("https://channel-regression.invalid/v1/"); click("$prefix:save") }
                    ready(); assertSaved(name)
                    if (owner == "beichen") verifySpeechRevision(name)
                    else verifyStaleRestore(name, prefix)
                    report.put(owner, JSONObject().put("save", true).put("blank_key_preserved", true)
                        .put("chinese_name", true).put("revision_recovery", true))
                } else {
                    assertSaved(name)
                    val id = main { findRow(name)!!.getJSONObject("channel").getString("channel_id") }
                    request(if (owner == "beichen") "beichen_channels" else "workbench_channels", "catalog.apply",
                        JSONObject().put("schema_version", "2.0").put("operation", "llm.management.providers.apply")
                            .put("caller_idempotency_key", "fixture-remove-" + java.util.UUID.randomUUID())
                            .put("expected_revision", main { snapshot().getLong("catalog_revision") })
                            .put("mutation", JSONObject().put("mutation_kind", "remove_channel").put("channel_id", id)))
                    main { page().refresh() }
                    ready()
                    check(main { findRow(name) == null }) { "fixture cleanup failed" }
                    report.put(owner, JSONObject().put("restored_after_process_restart", true).put("fixture_removed", true))
                }
            }
            navigate("chat")
            report.put("passed", true)
        } catch (failure: Throwable) {
            report.put("failure", failure.javaClass.simpleName + ": " + (failure.message ?: "unknown"))
            runCatching { main {
                report.put("form", page().captureDraft())
                report.put("page_error", property(page(), "errorText"))
                report.put("feedback", descendants(page()).filterIsInstance<android.widget.TextView>()
                    .firstOrNull { it.tag?.toString()?.endsWith(":save-feedback") == true }?.text?.toString())
                (property(page(), "activeDialog") as? AlertDialog)?.let { dialog ->
                    report.put("model_errors", org.json.JSONArray(descendants(dialog.window!!.decorView)
                        .filterIsInstance<EditText>().map { it.error?.toString().orEmpty() }.toList()))
                }
            } }
        } finally {
            password = ""
            report.put("phase", phase)
            File(targetContext.filesDir, "channel-settings-$phase-code46.json").writeText(report.toString(2))
            finish(if (report.optBoolean("passed")) 0 else 1, Bundle().apply { putString("report", report.toString()) })
        }
    }

    private fun verifySpeechRevision(name: String) {
        val oldBindings = main { JSONObject(snapshot().getJSONObject("bindings").getJSONObject("beichen").toString()) }
        navigate("voice")
        for (role in listOf("stt", "tts")) {
            await("speech choices") { tagOrNull("speech:role:$role")?.isEnabled == true }
            val state = request("beichen_channels", "catalog.snapshot", JSONObject())
            val model = if (role == "stt") "sensevoice_zh_int8" else "vits_aishell3_zh_int8"
            request("beichen_channels", "model.bind", JSONObject().put("owner", "beichen").put("role", role)
                .put("channel_id", "android_builtin_speech").put("model_id", model)
                .put("expected_revision", state.getLong("catalog_revision")))
        }
        navigate("model"); ready()
        main { click("channels:save") }
        ready(); assertSaved(name)
        // Use the same admitted production port as the speech selector, not a database write.
        main { check(page().goBack()) }
        for (role in listOf("stt", "tts")) {
            val previous = oldBindings.optJSONObject(role)
            val state = request("beichen_channels", "catalog.snapshot", JSONObject())
            request("beichen_channels", "model.bind", JSONObject().put("owner", "beichen").put("role", role)
                .put("channel_id", previous?.getString("channel_id") ?: JSONObject.NULL)
                .put("model_id", previous?.getString("model_id") ?: JSONObject.NULL)
                .put("expected_revision", state.getLong("catalog_revision")))
        }
    }

    private fun verifyStaleRestore(name: String, prefix: String) {
        val stale = main { page().captureDraft()!! }
        main { check(page().goBack()); (tag("$prefix:allow-nonlocal") as Switch).performClick() }
        ready()
        main { (tag("$prefix:allow-nonlocal") as Switch).performClick() }
        ready()
        main { page().restoreDraft(stale); click("$prefix:save") }
        ready(); assertSaved(name)
    }

    private fun assertSaved(name: String) = main {
        check(property(page(), "errorText") == null) { "channel page error: " + property(page(), "errorText") }
        val row = findRow(name) ?: error("saved channel absent: $name")
        check(row.getJSONObject("credential").getBoolean("remembered")) { "key not retained" }
        check(row.getJSONObject("credential").getBoolean("credential_present")) { "retained key not restored" }
    }

    private fun findRow(name: String): JSONObject? {
        val rows = snapshot().getJSONArray("channels")
        return (0 until rows.length()).map(rows::getJSONObject).firstOrNull {
            it.getJSONObject("channel").optJSONObject("options")?.optString("android_display_name") == name
        }
    }
    private fun snapshot() = property(page(), "snapshot") as JSONObject
    private fun page() = descendants(activity.window.decorView).filterIsInstance<SharedChannelsPage>().first { it.isShown }
    private fun identity(): JSONObject {
        val owner = property(activity, "owner")!!
        return owner.javaClass.getDeclaredMethod("currentIdentity").apply { isAccessible = true }.invoke(owner) as JSONObject
    }
    private fun navigate(route: String) = main {
        activity.javaClass.getDeclaredMethod("navigate", String::class.java).apply { isAccessible = true }.invoke(activity, route)
    }
    private fun property(value: Any, key: String): Any? = value.javaClass.getDeclaredField(key).apply { isAccessible = true }.get(value)
    private fun request(module: String, operation: String, payload: JSONObject): JSONObject {
        val result = AtomicReference<JSONObject>(); val failure = AtomicReference<String>()
        val finished = CountDownLatch(1)
        main {
            val owner = property(activity, "owner")!!
            val reply: (JSONObject?, String?) -> Unit = { value, error -> result.set(value); failure.set(error); finished.countDown() }
            owner.javaClass.getDeclaredMethod("requestModule", String::class.java, String::class.java,
                JSONObject::class.java, kotlin.jvm.functions.Function2::class.java).apply { isAccessible = true }
                .invoke(owner, module, operation, payload, reply)
        }
        check(finished.await(30, TimeUnit.SECONDS)) { "port timeout: $operation" }
        check(failure.get() == null && result.get() != null && !result.get().has("_host_error")) {
            "port rejected: $operation: " + (failure.get() ?: result.get()?.optJSONObject("_host_error")?.optString("code"))
        }
        return result.get()
    }
    private fun ready() = await("channel ready") { property(page(), "snapshot") != null && property(page(), "requestPending") == false }
    private fun descendants(view: View): Sequence<View> = sequence {
        yield(view)
        if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(descendants(view.getChildAt(index)))
    }
    private fun tagOrNull(value: String) = descendants(activity.window.decorView).firstOrNull { it.isShown && it.tag == value }
    private fun tag(value: String) = tagOrNull(value) ?: error("missing control: $value")
    private fun click(value: String) { check(tag(value).isEnabled && tag(value).performClick()) { "disabled control: $value" } }
    private fun <T> main(block: () -> T): T {
        val value = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
        runOnMainSync { try { value.set(block()) } catch (error: Throwable) { failure.set(error) } }
        failure.get()?.let { throw it }; return value.get()
    }
    private fun await(label: String, condition: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + 60_000
        while (SystemClock.elapsedRealtime() < deadline) {
            if (main(condition)) return
            SystemClock.sleep(200)
        }
        error("timeout: $label")
    }
}
