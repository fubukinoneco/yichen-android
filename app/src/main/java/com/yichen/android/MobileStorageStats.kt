package com.yichen.android

import android.app.usage.StorageStatsManager
import android.content.Context
import android.os.Process
import android.os.SystemClock
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.Path
import java.nio.file.attribute.BasicFileAttributes

/** Own-package OS totals and metadata for fixed, app-owned storage roots only. */
internal object MobileStorageStats {
    data class Size(val bytes: Long, val complete: Boolean)
    data class Snapshot(val at: Long, val appBytes: Long?, val dataBytes: Long?, val cacheBytes: Long?,
        val categories: Map<String, Size>)
    private const val MAX_ENTRIES = 4096
    private const val SCAN_MILLIS = 1000L
    private const val MAX_DEPTH = 32

    fun read(context: Context, identityDirectory: String?): Snapshot {
        var app: Long? = null; var data: Long? = null; var cache: Long? = null
        try {
            val stats = context.getSystemService(StorageStatsManager::class.java).queryStatsForPackage(
                context.applicationInfo.storageUuid, context.packageName, Process.myUserHandle())
            app = stats.appBytes; data = stats.dataBytes; cache = stats.cacheBytes
        } catch (_: Exception) { }
        val budget = Budget()
        val files = context.filesDir.canonicalFile
        val noBackup = context.noBackupFilesDir.canonicalFile
        val sizes = linkedMapOf("software_copies" to budget.group(listOf(File(files, "chaquopy"),
            File(noBackup, "speech_models"), File(noBackup, "voice_wake"))))
        val identity = try {
            identityDirectory?.let { File(it).canonicalFile }?.takeIf {
                it.path.startsWith(File(files, "beichen/identity/Identities").canonicalPath + File.separator)
            }
        } catch (_: Exception) { null }
        if (identity != null) {
            val runtime = File(identity, "mobile_runtime")
            sizes["cognition"] = budget.group(listOf("xingshi_formal.sqlite3", "xingshi_formal.sqlite3-wal",
                "xingshi_formal.sqlite3-shm", "formal_task_artifacts").map { File(runtime, it) })
            sizes["transfers"] = budget.group(listOf("documents", "artifacts", "component_images", "uploads")
                .map { File(runtime, it) }, setOf(File(runtime, "uploads/microphone").toPath()))
            sizes["microphone_temporary"] = budget.group(listOf(File(runtime, "uploads/microphone")))
            sizes["runtime_and_settings"] = budget.group(listOf("runtime_state", "workbench", "llm_config",
                "sequence_managed_operations.sqlite3", "sequence_managed_operations.sqlite3-wal",
                "sequence_managed_operations.sqlite3-shm", "llm_recovery.json", "speech_preferences.json",
                "voice_wake_preferences.json", "planning.sqlite3", "planning.sqlite3-wal", "planning.sqlite3-shm")
                .map { File(runtime, it) } + File(identity, "ui"))
        }
        return Snapshot(System.currentTimeMillis(), app, data, cache, sizes)
    }

    private class Budget {
        private val deadline = SystemClock.elapsedRealtime() + SCAN_MILLIS
        private var remaining = MAX_ENTRIES
        fun group(roots: List<File>, excluded: Set<Path> = emptySet()): Size {
            var bytes = 0L
            var complete = true
            fun visit(path: Path, depth: Int) {
                if (path in excluded) return
                if (remaining <= 0 || depth > MAX_DEPTH || SystemClock.elapsedRealtime() >= deadline ||
                    Thread.currentThread().isInterrupted) { complete = false; return }
                remaining--
                try {
                    val value = Files.readAttributes(path, BasicFileAttributes::class.java, NOFOLLOW_LINKS)
                    if (value.isSymbolicLink) { complete = false; return }
                    if (value.isRegularFile) { bytes += value.size(); return }
                    if (value.isDirectory) Files.newDirectoryStream(path).use { children ->
                        for (child in children) {
                            visit(child, depth + 1)
                            if (remaining <= 0 || SystemClock.elapsedRealtime() >= deadline || Thread.currentThread().isInterrupted) {
                                complete = false; break
                            }
                        }
                    }
                } catch (_: java.nio.file.NoSuchFileException) {
                    // An absent fixed root is empty. An in-flight owner's race is a snapshot boundary.
                    if (depth > 0) complete = false
                } catch (_: Exception) { complete = false }
            }
            roots.forEach { visit(it.toPath(), 0) }
            return Size(bytes, complete)
        }
    }
}
