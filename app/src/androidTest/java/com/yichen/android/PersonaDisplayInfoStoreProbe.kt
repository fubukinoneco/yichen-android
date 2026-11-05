package com.yichen.android

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.util.UUID

/** Real atomic storage in a new synthetic workspace, never an identity root. */
internal object PersonaDisplayInfoStoreProbe {
    fun verify(context: Context): JSONObject {
        val root = File(context.filesDir, "component-validation/persona-display-" + UUID.randomUUID()).canonicalFile
        check(!root.exists() && root.mkdirs())
        val store = PersonaDisplayInfoStore(context, root)
        var checks = 0
        fun requireCheck(value: Boolean) { check(value) { "fixture_persona_display_store_contract" }; checks++ }
        fun rejected(action: () -> Unit) = runCatching(action).isFailure
        val first = store.snapshot()
        requireCheck(first.revision == 0L && first.values == PersonaDisplayValues())
        val values = PersonaDisplayValues("2000-01-02", "SYNTHETIC_DISPLAY_ONLY_NOT_A_PROMPT")
        requireCheck(rejected { store.change(0, values) { false } })
        requireCheck(store.snapshot() == first)
        val saved = store.change(0, values) { true }
        requireCheck(saved.revision == 1L && PersonaDisplayInfoStore(context, root).snapshot() == saved)
        requireCheck(rejected { store.change(0, PersonaDisplayValues(remark = "STALE")) { true } })
        requireCheck(store.snapshot() == saved)
        requireCheck(rejected { PersonaDisplayValues.fromJson(values.toJson().put("personality", "DENIED")) })
        requireCheck(rejected { PersonaDisplayValues("2026-02-30").validate() })
        requireCheck(rejected { PersonaDisplayValues(remark = "x".repeat(2001)).validate() })
        requireCheck(rejected { PersonaDisplayValues(remark = "x\u0000y").validate() })
        var calls = 0
        requireCheck(rejected { store.change(1, PersonaDisplayValues(remark = "REVOKED_BEFORE_COMMIT")) { ++calls == 1 } })
        requireCheck(store.snapshot() == saved)
        val head = File(root, "native_preferences/persona_display/head.json")
        val raw = JSONObject(head.readText())
        requireCheck(raw.keys().asSequence().toSet() == setOf("schema_version", "revision", "values") &&
            raw.getJSONObject("values").keys().asSequence().toSet() == setOf("birthday", "remark"))
        val side = File(head.parentFile, "head.json.new")
        side.writeText("SYNTHETIC_PENDING_PUBLICATION")
        requireCheck(rejected { store.snapshot() } && side.isFile)
        return JSONObject().put("passed", true).put("checks", checks)
            .put("storage", "new_synthetic_private_workspace_only")
            .put("registered_identity", false).put("model_calls", 0)
            .put("prompt_or_tool_registration", false)
    }
}
