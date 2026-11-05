package com.yichen.android

import java.io.File
import java.io.InputStream
import java.io.OutputStream
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.StandardOpenOption

/** Direct shared-volume access under the actual system grant. No caller paths, overwrites or deletes. */
internal class MobileSharedFiles(private val currentRoots: () -> List<Root>, private val checkpoint: () -> Unit) {
    data class Root(val directory: File, val writable: Boolean)
    data class Entry(val file: File, val name: String, val directory: Boolean, val size: Long?, val mime: String)
    data class Page(val entries: List<Entry>, val truncated: Boolean)
    class Failure(val code: String) : RuntimeException(code)

    fun requireWithin(root: Root, file: File, write: Boolean = false): File {
        checkpoint()
        val current = currentRoots().singleOrNull { it.directory.absoluteFile == root.directory.absoluteFile }
            ?: throw Failure("system_permission_denied")
        if (write && (!root.writable || !current.writable)) throw Failure("system_write_permission_denied")
        val base = root.directory.absoluteFile.toPath().normalize()
        val target = file.absoluteFile.toPath().normalize()
        if (!target.startsWith(base) || root.directory.canonicalFile.toPath() != base || file.canonicalFile.toPath() != target)
            throw Failure("resource_outside_tree")
        val relative = base.relativize(target)
        if (relative.nameCount >= 2 && relative.getName(0).toString().equals("Android", true) &&
            relative.getName(1).toString().lowercase(java.util.Locale.ROOT) in setOf("data", "obb"))
            throw Failure("resource_outside_tree")
        var ancestor = base
        if (Files.isSymbolicLink(base)) throw Failure("resource_outside_tree")
        for (part in relative) {
            ancestor = ancestor.resolve(part)
            if (Files.isSymbolicLink(ancestor)) throw Failure("resource_outside_tree")
        }
        checkpoint()
        return target.toFile()
    }

    fun entry(root: Root, file: File): Entry {
        val safe = requireWithin(root, file)
        if (!Files.exists(safe.toPath(), LinkOption.NOFOLLOW_LINKS)) throw Failure("resource_unavailable")
        val directory = Files.isDirectory(safe.toPath(), LinkOption.NOFOLLOW_LINKS)
        if (!directory && !Files.isRegularFile(safe.toPath(), LinkOption.NOFOLLOW_LINKS)) throw Failure("resource_unavailable")
        val name = safe.name.ifEmpty { safe.path }
        val extension = name.substringAfterLast('.', "").lowercase(java.util.Locale.ROOT)
        val mime = if (directory) "vnd.android.document/directory" else when (extension) {
            "txt", "md", "log", "csv", "tsv" -> "text/plain"
            "json" -> "application/json"
            "xml" -> "application/xml"
            "jpg", "jpeg" -> "image/jpeg"
            "png" -> "image/png"
            "webp" -> "image/webp"
            "gif" -> "image/gif"
            "heic", "heif" -> "image/heif"
            else -> "application/octet-stream"
        }
        return Entry(safe, name, directory, if (directory) null else Files.size(safe.toPath()), mime)
    }

    fun children(root: Root, directory: File, limit: Int): Page {
        require(limit in 1..1000)
        val parent = requireWithin(root, directory)
        if (!Files.isDirectory(parent.toPath(), LinkOption.NOFOLLOW_LINKS)) throw Failure("resource_not_directory")
        val rows = ArrayList<Entry>()
        var inspected = 0
        var truncated = false
        Files.newDirectoryStream(parent.toPath()).use { stream ->
            val iterator = stream.iterator()
            while (iterator.hasNext()) {
                checkpoint()
                if (inspected++ >= limit) { truncated = true; break }
                val child = iterator.next().toFile()
                try { rows.add(entry(root, child)) }
                catch (error: Failure) { if (error.code != "resource_outside_tree" && error.code != "resource_unavailable") throw error }
            }
        }
        requireWithin(root, parent)
        return Page(rows, truncated)
    }

    fun openInput(root: Root, file: File): InputStream {
        val safe = requireWithin(root, file)
        if (!Files.isRegularFile(safe.toPath(), LinkOption.NOFOLLOW_LINKS)) throw Failure("resource_unavailable")
        return Files.newInputStream(safe.toPath(), StandardOpenOption.READ, LinkOption.NOFOLLOW_LINKS)
    }

    fun createNew(root: Root, parent: File, name: String): Pair<File, OutputStream> {
        if (name.isBlank() || name.length > 120 || !name.endsWith(".txt", true) || name in setOf(".", "..") ||
            name.any { it.code < 32 || it == '/' || it == '\\' }) throw Failure("arguments_invalid")
        val directory = requireWithin(root, parent, write = true)
        if (!directory.isDirectory) throw Failure("resource_not_directory")
        val target = requireWithin(root, File(directory, name), write = true)
        // CREATE_NEW is the final no-clobber boundary, including another writer creating this name.
        return target to Files.newOutputStream(target.toPath(), StandardOpenOption.CREATE_NEW,
            StandardOpenOption.WRITE, LinkOption.NOFOLLOW_LINKS)
    }
}
