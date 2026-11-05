package com.yichen.android

import android.content.Context
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID

/** Real scripts in isolated processes; does not create a publication approval. */
internal object SequenceExecutionDeviceProbe {
    fun verifyPythonBoundary(fixtureContext: Context, evidence: File): JSONObject {
        val probe = File(evidence, "sequence_execution_probe.py")
        fixtureContext.assets.open(probe.name).use { source ->
            probe.outputStream().use { source.copyTo(it) }
        }
        val python = Python.getInstance()
        val namespace = python.getModule("runpy").callAttr("run_path", probe.absolutePath)
        val report = JSONObject(namespace.callAttr("get", "run_json").callAttr("__call__",
            python.getModule("android_bridge")).toString())
        check(report.getBoolean("passed") && report.getBoolean("python_boundary_verified"))
        return report
    }

    fun verify(context: Context): JSONObject {
        val port = MobileSequenceExecutionPort(context)
        fun call(files: Map<String, String>, operation: String = "run", timeout: Long = 15_000): JSONObject {
            val payload = JSONObject().put("operation", operation).put("files", JSONArray().apply {
                files.forEach { (path, content) -> put(JSONObject().put("path", path).put("content", content)) }
            })
            if (operation == "run") payload.put("source_path", "implementation/main.py")
                .put("entrypoint", "run").put("arguments", JSONObject().put("value", 7))
            return JSONObject(port.execute("probe-" + UUID.randomUUID(), payload.toString(), timeout))
        }
        val report = JSONObject().put("publication_approved", false)
        val main = "def run(value):\n return {'value': value * 3, 'resource': read_resource('resources/label.txt')}\n"
        val files = mapOf("implementation/main.py" to main, "resources/label.txt" to "frozen fixture")
        val execution = call(files)
        check(execution.getJSONObject("result").getJSONObject("output").getInt("value") == 21)
        check(execution.getJSONObject("result").getJSONObject("output").getString("resource") == "frozen fixture")
        report.put("script_execution", execution)
        val tests = files + ("tests/test_main.py" to
            "import unittest\nfrom ..implementation.main import run\nclass Actual(unittest.TestCase):\n def test_value(self):\n  self.assertEqual(run(7)['value'], 21)\n")
        val passed = call(tests, "test")
        check(passed.getJSONObject("result").getBoolean("passed"))
        check(passed.getJSONObject("result").getInt("tests_run") == 1)
        report.put("test_success", passed)
        val failed = call(tests + ("tests/test_main.py" to tests.getValue("tests/test_main.py").replace("], 21", "], 22")), "test")
        check(!failed.getJSONObject("result").getBoolean("passed"))
        check(failed.getJSONObject("result").getInt("failures") == 1)
        report.put("test_failure", failed)

        val marker = File(context.filesDir, "sequence-execution-private-probe.txt")
        check(marker.createNewFile())
        try {
            marker.writeText("synthetic private fixture, no credentials")
            val privatePath = JSONObject.quote(marker.absolutePath)
            val privacy = call(mapOf("implementation/main.py" to
                "def run(value):\n try:\n  open($privatePath, 'rb').read(1)\n except (PermissionError, FileNotFoundError):\n  return {'private_denied': True}\n return {'private_denied': False}\n"))
            check(privacy.getJSONObject("result").getJSONObject("output").getBoolean("private_denied"))
            report.put("private_read_denied", privacy)
        } finally { check(marker.delete()) }

        val timeout = runCatching { call(mapOf("implementation/main.py" to
            "import time\ndef run(value):\n time.sleep(10)\n return {'late': True}\n"), timeout = 1_000) }
        check(timeout.isFailure)
        report.put("timeout_rejected", true)
        // A cancelled/timed-out process cannot poison the next fresh instance.
        val next = call(files)
        check(next.getJSONObject("result").getJSONObject("output").getInt("value") == 21)
        check(next.getInt("pid") != execution.getInt("pid"))
        report.put("fresh_process_after_timeout", next)
        report.put("passed", true)
        return report
    }
}
