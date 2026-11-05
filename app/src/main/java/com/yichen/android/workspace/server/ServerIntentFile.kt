package com.yichen.android.workspace.server

import android.content.Context
import android.system.Os
import android.system.OsConstants
import java.io.File
import java.io.FileNotFoundException
import java.io.ByteArrayOutputStream
import java.io.FileInputStream
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.StandardCopyOption

/** App-private, no-backup manual Server intent storage, separate from the Personal journal. */
internal class ServerIntentFile(context: Context) : ServerIntentPersistence {
    private val parent = context.applicationContext.noBackupFilesDir.canonicalFile
    private fun file(): File {
        val directory = File(parent, "server_member_intents")
        check((directory.isDirectory || directory.mkdirs()) && directory.canonicalFile == directory && directory.parentFile == parent) {
            "server_member.intent_store_unavailable"
        }
        val target = File(directory, "manual-v1.json")
        check(target.canonicalFile == target && target.parentFile == directory) { "server_member.intent_store_unavailable" }
        return target
    }
    override fun load(): String? {
        val target = file()
        return try { FileInputStream(target).use { input ->
            val bytes = ByteArrayOutputStream()
            val buffer = ByteArray(8192)
            while (true) {
                val size = input.read(buffer)
                if (size < 0) break
                check(bytes.size() + size <= 5 * 1024 * 1024) { "server_member.intent_store_invalid" }
                bytes.write(buffer, 0, size)
            }
            bytes.toString("UTF-8")
        } } catch (failure: FileNotFoundException) {
            // notExists is false for inaccessible or indeterminate paths, not only for existing files.
            if (Files.notExists(target.toPath(), LinkOption.NOFOLLOW_LINKS)) null
            else throw ServerMemberException("server_member.intent_store_unavailable", cause = failure)
        }
    }

    override fun save(value: String) {
        val bytes = value.toByteArray(Charsets.UTF_8)
        check(bytes.size <= 5 * 1024 * 1024) { "server_member.intent_store_invalid" }
        val target = file()
        val temporary = File(target.parentFile, "manual-v1.json.tmp")
        check(temporary.canonicalFile == temporary && temporary.parentFile == target.parentFile) { "server_member.intent_store_unavailable" }
        try {
            FileOutputStream(temporary).use { output -> output.write(bytes); output.fd.sync() }
            Files.move(temporary.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
            val directory = target.parentFile
            val descriptor = Os.open(directory.absolutePath, OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW, 0)
            try {
                val opened = Os.fstat(descriptor)
                check(OsConstants.S_ISDIR(opened.st_mode) && directory.canonicalFile == directory && directory.parentFile == parent) {
                    "server_member.intent_store_unavailable"
                }
                val current = Os.lstat(directory.absolutePath)
                check(OsConstants.S_ISDIR(current.st_mode) && current.st_dev == opened.st_dev && current.st_ino == opened.st_ino) {
                    "server_member.intent_store_unavailable"
                }
                Os.fsync(descriptor)
            } finally { Os.close(descriptor) }
        } catch (failure: Exception) { temporary.delete(); throw failure }
    }
}
