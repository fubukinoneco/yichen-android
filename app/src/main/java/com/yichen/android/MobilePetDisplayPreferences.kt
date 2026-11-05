package com.yichen.android

import android.content.Context
import org.json.JSONObject
import java.io.File

internal enum class MobilePetDisplayMode(val wire: String, val inApp: Boolean, val outside: Boolean) {
    IN_APP("in_app", true, false), OUTSIDE_APP("outside_app", false, true), BOTH("in_and_outside_app", true, true)
}

internal enum class MobilePetPowerMode(val wire: String) {
    PERFORMANCE("performance"), SAVER("saver"), STILL("still")
}

internal object MobilePetVisibilityPolicy {
    fun inApp(enabled: Boolean, mode: MobilePetDisplayMode, appForeground: Boolean, surfaceVisible: Boolean) =
        enabled && mode.inApp && appForeground && surfaceVisible

    fun outside(enabled: Boolean, mode: MobilePetDisplayMode, appForeground: Boolean, unlocked: Boolean,
        interactive: Boolean, overlayGranted: Boolean) =
        enabled && mode.outside && !appForeground && unlocked && interactive && overlayGranted
}

/** Display-only choices have their own head; the existing material catalog and pins never migrate. */
internal class PetDisplayPreferences(workspace: File, private val file: PetCatalogFile) {
    data class Snapshot(val revision: Long = 0, val mode: MobilePetDisplayMode = MobilePetDisplayMode.IN_APP,
        val power: MobilePetPowerMode = MobilePetPowerMode.PERFORMANCE)
    private val root = workspace.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory) { "mobile.pet.root_invalid" }
    }

    fun snapshot(): Snapshot = synchronized(lock) { read() }

    private fun read(): Snapshot {
        val folder = File(root, "native_preferences").absoluteFile
        require(folder == folder.canonicalFile && folder.toPath().startsWith(root.toPath())) { "mobile.pet.path_invalid" }
        val bytes = file.read() ?: return Snapshot()
        try {
            require(bytes.isNotEmpty() && bytes.size <= MAX_BYTES)
            val value = TtsVoicePackage.strictJson(bytes)
            require(value.keys().asSequence().toSet() == setOf("schema_version", "revision", "display_mode", "power_mode") &&
                value.opt("schema_version") == 1 && value.opt("display_mode") is String && value.opt("power_mode") is String)
            val revision = value.opt("revision")
            require((revision is Int || revision is Long) && (revision as Number).toLong() in 1 until Long.MAX_VALUE)
            return Snapshot((revision as Number).toLong(),
                MobilePetDisplayMode.entries.single { it.wire == value.getString("display_mode") },
                MobilePetPowerMode.entries.single { it.wire == value.getString("power_mode") })
        } catch (_: Exception) { error("mobile.pet.display_preferences_invalid") }
    }

    fun save(before: Snapshot, mode: MobilePetDisplayMode, power: MobilePetPowerMode, current: () -> Boolean): Snapshot =
        synchronized(lock) {
            check(read() == before && current()) { "mobile.pet.changed" }
            if (mode == before.mode && power == before.power) return@synchronized before
            require(before.revision < Long.MAX_VALUE - 1) { "mobile.pet.catalog_limit" }
            val next = before.copy(revision = before.revision + 1, mode = mode, power = power)
            val bytes = JSONObject().put("schema_version", 1).put("revision", next.revision)
                .put("display_mode", mode.wire).put("power_mode", power.wire).toString().toByteArray(Charsets.UTF_8)
            require(bytes.size <= MAX_BYTES)
            file.write(bytes)
            check(read() == next) { "mobile.pet.publication_unknown" }
            next
        }

    companion object { const val MAX_BYTES = 4096; private val lock = Any() }
}

internal class MobilePetDisplayPreferences(context: Context, binding: MobilePetBinding) {
    private val root = binding.root.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory && it != context.filesDir.canonicalFile &&
            it.toPath().startsWith(context.filesDir.canonicalFile.toPath())) { "mobile.pet.root_invalid" }
    }
    val preferences = PetDisplayPreferences(root,
        AtomicPetCatalogFile(File(root, "native_preferences/desktop_pet_display.json")))
}
