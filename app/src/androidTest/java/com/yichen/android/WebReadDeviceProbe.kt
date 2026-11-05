package com.yichen.android

import android.os.SystemClock
import com.chaquo.python.Kwarg
import com.chaquo.python.Python
import org.json.JSONObject
import java.net.URI

/** One fixed public HTTPS read through the packaged Python reader; no model, Key or business store. */
internal object WebReadDeviceProbe {
    fun verify(report: JSONObject) {
        val evidence = JSONObject().put("passed", false).put("actual_python_reader", false)
            .put("fixed_public_url", "https://example.com").put("model_calls", 0).put("credential_used", false)
            .put("real_network_attempted", false).put("tls_verified", false).put("body_verified", false)
        report.put("web_read_device", evidence)
        val started = SystemClock.elapsedRealtime()
        try {
            val deadline = started + 8000
            while (!Python.isStarted() && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(100)
            check(Python.isStarted()) { "web_read_device.python_not_started" }
            val python = Python.getInstance()
            val reader = python.getModule("mobile_web_reader")
            evidence.put("actual_python_reader", true).put("real_network_attempted", true)
            val answer = reader.callAttr("read_webpage", "https://example.com", Kwarg("max_chars", 2000))
            val result = JSONObject(python.getModule("json").callAttr("dumps", answer).toString())
            evidence.put("reader_result", boundedResult(result))
            if (result.opt("success") != true) {
                val code = result.optString("error_code").takeIf { it.matches(Regex("[A-Za-z0-9_.-]{1,160}")) }
                    ?: "web_read_device.reader_failed"
                evidence.put("error_code", code)
                error(code)
            }
            val text = result.getString("text")
            val characters = text.codePointCount(0, text.length)
            // The reader prefers main/article text; the page heading may live outside it.
            check(text.isNotBlank() && text.contains("documentation examples", ignoreCase = true) && characters in 1..2000 &&
                result.getInt("characters") == characters && result.opt("contents_untrusted") == true) {
                "web_read_device.body_contract_failed"
            }
            val finalUrl = result.getString("final_url")
            val target = URI(finalUrl)
            check(target.scheme == "https" && target.host == "example.com" && target.userInfo == null &&
                result.getInt("http_status") == 200 && result.opt("cookies_used") == false && result.opt("script_execution") == false) {
                "web_read_device.public_https_contract_failed"
            }
            evidence.put("success", true).put("http_status", 200).put("final_url", finalUrl)
                .put("text", text).put("characters", characters).put("contents_untrusted", true)
                .put("example_domain_found", true).put("cookies_used", false).put("script_execution", false)
                .put("tls_verified", true).put("body_verified", true).put("passed", true)
                .put("tls_evidence_scope", "Successful unchanged HTTPS reader path with required certificate and hostname verification; not TLS cipher or peer-certificate telemetry")
        } catch (error: Throwable) {
            if (!evidence.has("error_code")) evidence.put("error_code",
                error.message?.takeIf { it.matches(Regex("web_read_device\\.[a-z_]{1,100}")) }
                    ?: "web_read_device.probe_failed")
            evidence.put("failure_type", error.javaClass.simpleName)
            throw error
        } finally {
            evidence.put("duration_ms", SystemClock.elapsedRealtime() - started)
        }
    }

    /** Fixed public source only. Preserve the failed contract, never a full arbitrary response. */
    private fun boundedResult(result: JSONObject): JSONObject {
        val text = result.opt("text") as? String ?: ""
        val count = text.codePointCount(0, text.length)
        val captured = text.substring(0, text.offsetByCodePoints(0, minOf(count, 2000)))
        fun scalar(key: String): Any = when (val value = result.opt(key)) {
            null, JSONObject.NULL -> JSONObject.NULL
            is Boolean, is Number -> value
            is String -> value.take(160)
            else -> "unexpected_non_scalar"
        }
        return JSONObject().put("success", scalar("success")).put("text", captured)
            .put("text_type", result.opt("text")?.javaClass?.simpleName ?: "missing")
            .put("actual_codepoints", count).put("declared_characters", scalar("characters"))
            .put("captured_text_truncated", count > 2000)
            .put("contains_example_domain", text.contains("Example Domain"))
            .put("contents_untrusted", scalar("contents_untrusted"))
            .put("http_status", scalar("http_status"))
            .put("final_url", result.optString("final_url").take(4096))
            .put("cookies_used", scalar("cookies_used")).put("script_execution", scalar("script_execution"))
            .put("error_code", scalar("error_code")).put("message", result.optString("message").take(512))
    }
}
