package com.yichen.android

import org.json.JSONObject

/** Observation is removed before business DTO parsing, even when it is invalid. */
internal object MobileAppearanceDiagnostics {
    private const val METRIC = "host_checksum_confirmed_h2_business_payload_bytes"
    private val hex = setOf("source_digest", "session_digest", "scope_digest", "content_version", "manifest_sha256", "call_digest")
    private val nullableHex = setOf("task_digest", "operation_digest", "asset_sha256", "receipt_digest")
    private val counts = setOf("native_generation", "owner_epoch", "asset_count", "sequence", "summary_count", "upload_call_count",
        "confirmed_range_count", "confirmed_payload_bytes", "verified_skip_range_count", "verified_skip_payload_bytes")
    private val nullableCounts = setOf("first_missing_asset_count", "remaining_missing_asset_count", "publication_payload_bytes")
    private val bools = setOf("published", "observation_continuous", "native_scope_complete")
    private val fields = hex + nullableHex + counts + nullableCounts + bools + setOf("schema_version", "metric", "path", "call")
    private val sha = Regex("[0-9a-f]{64}")
    private fun number(value: Any?): Long? = when (value) {
        is Int -> value.toLong().takeIf { it >= 0 }
        is Long -> value.takeIf { it >= 0 }
        else -> null
    }
    fun project(value: JSONObject): JSONObject? = try {
        if (value.keys().asSequence().toSet() != fields || value.opt("schema_version") != 1 || value.opt("metric") != METRIC ||
            value.opt("path") !in setOf("personal", "server") ||
            value.opt("call") !in setOf("capture", "prepare", "decode", "asset", "next", "upload", "metadata")) null
        else {
            val safe = JSONObject().put("schema_version", 1).put("metric", METRIC).put("path", value.getString("path")).put("call", value.getString("call"))
            var valid = true
            for (key in hex) {
                val item = value.opt(key) as? String
                if (item == null || !sha.matches(item)) valid = false else safe.put(key, item)
            }
            for (key in nullableHex) {
                val item = value.opt(key)
                if (item == JSONObject.NULL) safe.put(key, JSONObject.NULL)
                else if (item is String && sha.matches(item)) safe.put(key, item) else valid = false
            }
            for (key in counts) {
                val item = number(value.opt(key))
                if (item == null) valid = false else safe.put(key, item)
            }
            for (key in nullableCounts) {
                val item = value.opt(key)
                if (item == JSONObject.NULL) safe.put(key, JSONObject.NULL)
                else number(item)?.let { safe.put(key, it) } ?: run { valid = false }
            }
            for (key in bools) {
                val item = value.opt(key)
                if (item is Boolean) safe.put(key, item) else valid = false
            }
            if (!valid || safe.getLong("sequence") == 0L || safe.getLong("asset_count") > 512 ||
                safe.getLong("confirmed_range_count") > safe.getLong("upload_call_count") ||
                listOf("first_missing_asset_count", "remaining_missing_asset_count").any { !safe.isNull(it) && safe.getLong(it) > safe.getLong("asset_count") } ||
                safe.getLong("summary_count") > 0 && safe.isNull("first_missing_asset_count") ||
                nullableHex.any { !safe.isNull(it) } && listOf("task_digest", "operation_digest", "asset_sha256").any { safe.isNull(it) }) null
            else if (safe.getBoolean("native_scope_complete")) {
                if (!safe.getBoolean("published") || !safe.getBoolean("observation_continuous") || safe.getLong("summary_count") == 0L ||
                    safe.getLong("upload_call_count") != safe.getLong("confirmed_range_count") || safe.isNull("publication_payload_bytes") ||
                    safe.getLong("publication_payload_bytes") != safe.getLong("confirmed_payload_bytes") ||
                    safe.isNull("remaining_missing_asset_count") || safe.getLong("remaining_missing_asset_count") != 0L) null else safe
            } else if (!safe.isNull("publication_payload_bytes")) null else safe
        }
    } catch (_: Exception) { null }

    fun observe(result: JSONObject) {
        val raw = result.remove("appearance_observation")
        try {
            val safe = (raw as? JSONObject)?.let(::project) ?: return
            // A publication keeps its owner epoch across bounded transport batches.
            for ((business, observed) in listOf("native_generation" to "native_generation",
                "content_version" to "content_version", "sha256" to "asset_sha256")) {
                if (result.has(business)) {
                    val matches = if (observed in counts) number(result.opt(business)) == number(safe.opt(observed))
                        else result.opt(business) is String && result.opt(business) == safe.opt(observed)
                    if (!matches) return
                }
            }
            if (safe.toString().length >= 8192) return
            MobileDiagnosticLog.record("appearance.publication", safe.toString(), "appearance", "info")
        } catch (_: Exception) { /* Observation cannot change a business outcome. */ }
    }
}
