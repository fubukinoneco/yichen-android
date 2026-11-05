package com.yichen.android

import java.security.MessageDigest
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.util.Locale
import org.json.JSONArray
import org.json.JSONObject

internal class AuthorizedDocumentFailure(val code: String, val uncertain: Boolean = false,
    val recoveryNames: List<String> = emptyList()) : RuntimeException(code)

/** SAF objects only. Implementations must recheck the original tree and live scope at every I/O. */
internal interface AuthorizedDocumentProvider {
    data class Node(val key: String, val name: String, val directory: Boolean, val mime: String,
        val size: Long?, val modified: Long?, val write: Boolean = false, val rename: Boolean = false,
        val delete: Boolean = false, val create: Boolean = false, val move: Boolean = false)
    fun checkCurrent()
    fun describe(node: Node): Node
    fun children(directory: Node): List<Node>
    fun read(node: Node, maximum: Int): ByteArray
    fun digest(node: Node, maximum: Long): Pair<Long, String>
    fun create(parent: Node, name: String, mime: String, directory: Boolean): Node
    fun writeNew(node: Node, bytes: ByteArray)
    fun rename(node: Node, name: String): Node
    fun move(node: Node, parent: Node, destination: Node): Node
    fun delete(node: Node): Boolean
}

/** Bounded owner-serialized operations; generic SAF cannot provide cross-app atomic CAS/no-replace. */
internal class MobileAuthorizedDocuments(private val provider: AuthorizedDocumentProvider,
    private val scopeKey: String) {
    data class Target(val node: AuthorizedDocumentProvider.Node,
        val parent: AuthorizedDocumentProvider.Node?, val path: List<String>)
    data class Result(val data: JSONObject, val node: AuthorizedDocumentProvider.Node? = null,
        val parent: AuthorizedDocumentProvider.Node? = null, val path: List<String>? = null)
    companion object {
        const val MAX_ENTRIES = 1000
        const val MAX_DEPTH = 8
        const val MAX_HASH_BYTES = 100L * 1024 * 1024
        private val REVISION = Regex("[0-9a-f]{64}")
        private val DATABASE = Regex("\\.(db|sqlite|sqlite3)(-(wal|shm|journal))?$", RegexOption.IGNORE_CASE)
        private val SECRET = Regex("\\.(key|pem|p12|pfx|jks|keystore|yid)$", RegexOption.IGNORE_CASE)
        private val TEXT = setOf("txt", "md", "markdown", "json", "csv", "xml", "log", "yaml", "yml",
            "toml", "ini", "cfg", "html", "htm", "css", "js", "ts", "py", "sh", "bat", "ps1", "sql", "properties")
        private val TEXT_MIME = mapOf("md" to "text/markdown", "markdown" to "text/markdown", "json" to "application/json",
            "csv" to "text/csv", "xml" to "application/xml", "html" to "text/html", "htm" to "text/html", "css" to "text/css",
            "js" to "text/javascript", "yaml" to "application/yaml", "yml" to "application/yaml", "py" to "text/x-python",
            "sh" to "application/x-sh", "sql" to "application/sql")
        private val RESERVED = setOf("workspace_storage_binding.json", "channel_settings.json", "credentials.json")
        fun validName(name: String, recoveryRead: Boolean = false) {
            if (name.isBlank() || name in setOf(".", "..") || name.startsWith('.') ||
                !recoveryRead && name.startsWith("yichen-edit-") ||
                name.toByteArray(Charsets.UTF_8).size > 120 ||
                name.any { it.isISOControl() || it == '/' || it == '\\' || it == ':' } ||
                DATABASE.containsMatchIn(name) || SECRET.containsMatchIn(name) || name.lowercase(Locale.ROOT) in RESERVED)
                throw AuthorizedDocumentFailure("protected_or_invalid_name")
        }
        fun validPath(path: List<String>, recoveryRead: Boolean = false) {
            if (path.size > MAX_DEPTH) throw AuthorizedDocumentFailure("path_budget_exhausted")
            path.forEach { validName(it, recoveryRead) }
            val lower = path.map { it.lowercase(Locale.ROOT) }
            if (lower.firstOrNull() == "beichendata" && lower.getOrNull(1) in setOf("memes", "framework", "日志"))
                throw AuthorizedDocumentFailure("module_owner_required")
        }
        fun requireOutsideManaged(key: String, roots: List<String>, includeAncestors: Boolean = false,
            isChild: (String, String) -> Boolean) {
            for (root in roots) if (key == root || isChild(root, key) || includeAncestors && isChild(key, root))
                throw AuthorizedDocumentFailure("module_owner_required")
        }
        private fun hash(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes)
            .joinToString("") { "%02x".format(it.toInt() and 255) }
    }

    private data class Snapshot(val node: AuthorizedDocumentProvider.Node, val revision: String,
        val sha256: String?, val size: Long?, val descendants: Int)
    private class Budget(var entries: Int = 0, var bytes: Long = 0)
    private fun check() = provider.checkCurrent()
    private fun rows(parent: AuthorizedDocumentProvider.Node): List<AuthorizedDocumentProvider.Node> {
        check()
        val values = provider.children(parent)
        check()
        if (values.size > MAX_ENTRIES || values.map { it.key }.distinct().size != values.size)
            throw AuthorizedDocumentFailure("directory_budget_exhausted")
        return values
    }
    private fun named(parent: AuthorizedDocumentProvider.Node, name: String): AuthorizedDocumentProvider.Node? {
        val matches = rows(parent).filter { it.name.equals(name, true) }
        if (matches.size > 1 || matches.any { it.name != name }) throw AuthorizedDocumentFailure("name_conflict")
        return matches.singleOrNull()
    }
    private fun current(target: Target, mutation: Boolean = false): AuthorizedDocumentProvider.Node {
        validPath(target.path, recoveryRead = !mutation)
        if (mutation && target.path.isEmpty()) throw AuthorizedDocumentFailure("authorized_root_protected")
        check()
        val node = provider.describe(target.node)
        if (node.key != target.node.key || node.name != target.node.name || node.directory != target.node.directory ||
            target.parent != null && named(target.parent, node.name)?.key != node.key)
            throw AuthorizedDocumentFailure("document_source_changed")
        check()
        return node
    }
    private fun key(parent: AuthorizedDocumentProvider.Node?) = scopeKey + "\u0000" + (parent?.key ?: "ROOT")
    private fun snapshot(target: Target): Snapshot {
        val before = current(target)
        val budget = Budget()
        val revision = digestTree(before, target.path, key(target.parent), budget)
        val after = current(target)
        if (before != after) throw AuthorizedDocumentFailure("document_source_changed")
        return Snapshot(after, revision.first, revision.second, revision.third, budget.entries)
    }
    private fun digestTree(node: AuthorizedDocumentProvider.Node, path: List<String>, parentKey: String,
        budget: Budget): Triple<String, String?, Long?> {
        validPath(path, recoveryRead = true)
        check()
        if (!node.directory) {
            val (size, digest) = provider.digest(node, MAX_HASH_BYTES - budget.bytes)
            if (size < 0 || size > MAX_HASH_BYTES - budget.bytes || !REVISION.matches(digest))
                throw AuthorizedDocumentFailure("hash_budget_exhausted")
            budget.bytes += size
            return Triple(hash((parentKey + "\u0000" + node.name + "\u0000" + node.key + "\u0000" + digest).toByteArray(Charsets.UTF_8)), digest, size)
        }
        val children = rows(node).sortedWith(compareBy({ it.name }, { it.key }))
        if (children.map { it.name.lowercase(Locale.ROOT) }.distinct().size != children.size)
            throw AuthorizedDocumentFailure("name_conflict")
        val manifest = JSONArray()
        for (child in children) {
            if (++budget.entries > MAX_ENTRIES) throw AuthorizedDocumentFailure("directory_budget_exhausted")
            val childDigest = digestTree(child, path + child.name, scopeKey + "\u0000" + node.key, budget)
            manifest.put(JSONArray().put(child.name).put(child.directory).put(child.mime).put(childDigest.second))
        }
        val again = rows(node).sortedWith(compareBy({ it.name }, { it.key }))
        if (children != again) throw AuthorizedDocumentFailure("document_source_changed")
        val contentHash = hash(manifest.toString().toByteArray(Charsets.UTF_8))
        return Triple(hash((parentKey + "\u0000" + node.name + "\u0000" + node.key + "\u0000" + contentHash).toByteArray(Charsets.UTF_8)), contentHash, null)
    }
    private fun expected(target: Target, revision: String): Snapshot {
        if (!REVISION.matches(revision)) throw AuthorizedDocumentFailure("arguments_invalid")
        current(target, mutation = true)
        return snapshot(target).also { if (it.revision != revision) throw AuthorizedDocumentFailure("revision_conflict") }
    }
    private fun description(snapshot: Snapshot) = JSONObject().put("display_name", snapshot.node.name)
        .put("kind", if (snapshot.node.directory) "directory" else "file").put("mime_type", snapshot.node.mime)
        .put("size_bytes", snapshot.size ?: JSONObject.NULL)
        .put("sha256", if (snapshot.node.directory) JSONObject.NULL else snapshot.sha256 ?: JSONObject.NULL)
        .put("tree_sha256", if (snapshot.node.directory) snapshot.sha256 ?: JSONObject.NULL else JSONObject.NULL)
        .put("revision", snapshot.revision).put("descendants", snapshot.descendants)
        .put("scope", "authorized_saf_tree").put("atomic_against_external_apps", false)

    fun inspect(target: Target): Result = Result(description(snapshot(target)), target.node, target.parent, target.path)

    private fun textProvider(target: Target): JournalDocumentProvider {
        val parent = target.parent ?: throw AuthorizedDocumentFailure("resource_not_file")
        return object : JournalDocumentProvider {
            private fun convert(node: AuthorizedDocumentProvider.Node) = JournalDocumentProvider.Document(node.key, node.name,
                node.directory, node.size, node.write, node.rename, node.delete)
            private fun original(document: JournalDocumentProvider.Document): AuthorizedDocumentProvider.Node =
                named(parent, document.name)?.takeIf { it.key == document.key }
                    ?: throw JournalDocumentFailure("document_source_changed")
            override fun checkCurrent() = check()
            override fun canCreate() = provider.describe(parent).create
            override fun children() = rows(parent).map(::convert)
            override fun read(document: JournalDocumentProvider.Document, headerOnly: Boolean) =
                provider.read(original(document), MobileTextDocuments.MAX_BYTES)
            override fun create(name: String) = convert(provider.create(parent, name, "text/plain", false))
            override fun rename(document: JournalDocumentProvider.Document, name: String) = convert(provider.rename(original(document), name))
            override fun writeNew(document: JournalDocumentProvider.Document, bytes: ByteArray) = provider.writeNew(original(document), bytes)
            override fun delete(document: JournalDocumentProvider.Document) = provider.delete(original(document))
        }
    }
    fun readText(target: Target, offset: Int, maxChars: Int, expectedRevision: String?): Result {
        val node = current(target)
        if (node.directory) throw AuthorizedDocumentFailure("resource_not_file")
        if (node.name.startsWith("yichen-edit-")) {
            if (!Regex("yichen-edit-[0-9a-f]{24}-[0-9a-f]{32}\\.(pending|recovery)\\.txt").matches(node.name) ||
                offset < 0 || maxChars !in 1..32768 || offset > 0 && expectedRevision == null)
                throw AuthorizedDocumentFailure("text_recovery_required")
            val frozen = snapshot(target)
            if (expectedRevision != null && expectedRevision != frozen.revision) throw AuthorizedDocumentFailure("revision_conflict")
            val bytes = provider.read(node, MobileTextDocuments.MAX_BYTES)
            val text = try {
                Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
            } catch (_: Exception) { throw AuthorizedDocumentFailure("text_encoding_unsupported") }
            val count = text.codePointCount(0, text.length)
            if (offset > count || '\u0000' in text) throw AuthorizedDocumentFailure("arguments_invalid")
            val end = minOf(count.toLong(), offset.toLong() + minOf(maxChars, 8192)).toInt()
            if (snapshot(target).revision != frozen.revision) throw AuthorizedDocumentFailure("document_source_changed")
            return Result(JSONObject().put("state", "recovery_required").put("read_only", true)
                .put("revision", frozen.revision).put("size_bytes", bytes.size).put("display_name", node.name)
                .put("text", text.substring(text.offsetByCodePoints(0, offset), text.offsetByCodePoints(0, end)))
                .put("offset", offset).put("offset_unit", "extracted_characters")
                .put("next_offset", if (end < count) end else JSONObject.NULL).put("scope", "authorized_saf_tree")
                .put("atomic_against_external_apps", false), node, target.parent, target.path)
        }
        try {
            val data = MobileTextDocuments(textProvider(target), key(target.parent)).read(node.name, offset, maxChars, expectedRevision)
            return Result(data.put("display_name", node.name).put("scope", "authorized_saf_tree"), node, target.parent, target.path)
        } catch (error: TextDocumentFailure) {
            throw AuthorizedDocumentFailure(error.code, error.uncertain, error.recoveryNames)
        }
    }
    fun saveText(target: Target, text: String, revision: String, append: Boolean): Result {
        val node = current(target, mutation = true)
        if (node.directory) throw AuthorizedDocumentFailure("resource_not_file")
        try {
            val data = MobileTextDocuments(textProvider(target), key(target.parent)).save(node.name, text, revision, append)
            val next = named(requireNotNull(target.parent), node.name) ?: throw AuthorizedDocumentFailure("publication_unknown", true)
            return Result(data.put("display_name", next.name).put("scope", "authorized_saf_tree")
                .put("original_mime_type", node.mime).put("mime_type", next.mime), next, target.parent, target.path)
        } catch (error: TextDocumentFailure) {
            throw AuthorizedDocumentFailure(error.code, error.uncertain, error.recoveryNames)
        }
    }
    fun create(target: Target, name: String, text: String?, directory: Boolean): Result {
        val parent = current(target)
        validPath(target.path + name)
        if (!parent.directory) throw AuthorizedDocumentFailure("resource_not_directory")
        if (!parent.create) throw AuthorizedDocumentFailure("creation_unsupported")
        val original = rows(parent)
        if (original.any { it.name.equals(name, true) }) throw AuthorizedDocumentFailure("name_conflict")
        val bytes = if (directory) ByteArray(0) else {
            if (name.substringAfterLast('.', "").lowercase(Locale.ROOT) !in TEXT || text == null || '\u0000' in text)
                throw AuthorizedDocumentFailure("text_format_unsupported")
            text.toByteArray(Charsets.UTF_8).also {
                if (it.size > MobileTextDocuments.MAX_BYTES || String(it, Charsets.UTF_8) != text)
                    throw AuthorizedDocumentFailure("text_too_large_or_invalid")
            }
        }
        var changed = false
        try {
            check(); changed = true
            val mime = if (directory) "vnd.android.document/directory" else
                TEXT_MIME[name.substringAfterLast('.', "").lowercase(Locale.ROOT)] ?: "text/plain"
            val created = provider.create(parent, name, mime, directory)
            if (created.name != name || created.directory != directory || original.any { it.key == created.key } || named(parent, name)?.key != created.key ||
                !directory && created.size != 0L) throw AuthorizedDocumentFailure("creation_unconfirmed", true)
            if (!directory) {
                if (!created.write) throw AuthorizedDocumentFailure("write_unsupported", true)
                provider.writeNew(created, bytes)
                val confirmed = named(parent, name) ?: throw AuthorizedDocumentFailure("write_unconfirmed", true)
                if (confirmed.key != created.key || !provider.read(confirmed, MobileTextDocuments.MAX_BYTES).contentEquals(bytes))
                    throw AuthorizedDocumentFailure("write_unconfirmed", true)
            }
            check()
            val final = named(parent, name) ?: throw AuthorizedDocumentFailure("creation_unconfirmed", true)
            return Result(JSONObject().put("created", true).put("display_name", name)
                .put("kind", if (directory) "directory" else "file").put("size_bytes", if (directory) JSONObject.NULL else bytes.size)
                .put("mime_type", final.mime).put("scope", "authorized_saf_tree")
                .put("atomic_against_external_apps", false), final, parent, target.path + name)
        } catch (error: AuthorizedDocumentFailure) { throw AuthorizedDocumentFailure(error.code, changed || error.uncertain, error.recoveryNames) }
        catch (_: Exception) { throw AuthorizedDocumentFailure("creation_unconfirmed", changed) }
    }
    private fun protectSubtree(target: Target) {
        if (target.path.isEmpty()) throw AuthorizedDocumentFailure("authorized_root_protected")
        if (target.path == listOf("beichendata")) throw AuthorizedDocumentFailure("module_owner_required")
        fun visit(node: AuthorizedDocumentProvider.Node, path: List<String>, budget: Budget) {
            validPath(path)
            if (node.directory) for (child in rows(node)) {
                if (++budget.entries > MAX_ENTRIES) throw AuthorizedDocumentFailure("directory_budget_exhausted")
                visit(child, path + child.name, budget)
            }
        }
        visit(target.node, target.path, Budget())
    }
    fun rename(target: Target, name: String, revision: String): Result {
        validPath(target.path.dropLast(1) + name)
        protectSubtree(target)
        val before = expected(target, revision)
        val parent = target.parent ?: throw AuthorizedDocumentFailure("authorized_root_protected")
        if (!before.node.rename) throw AuthorizedDocumentFailure("rename_unsupported")
        if (named(parent, name) != null) throw AuthorizedDocumentFailure("name_conflict")
        try {
            check()
            val renamed = provider.rename(before.node, name)
            val current = named(parent, name)
            if (renamed.name != name || current?.key != renamed.key || named(parent, before.node.name) != null)
                throw AuthorizedDocumentFailure("rename_unconfirmed", true)
            val next = Target(renamed, parent, target.path.dropLast(1) + name)
            val after = snapshot(next)
            if (before.sha256 != after.sha256) throw AuthorizedDocumentFailure("document_source_changed", true)
            check()
            return Result(description(after).put("renamed", true), renamed, parent, next.path)
        } catch (error: AuthorizedDocumentFailure) { throw AuthorizedDocumentFailure(error.code, true, error.recoveryNames) }
        catch (_: Exception) { throw AuthorizedDocumentFailure("rename_unconfirmed", true) }
    }
    fun move(target: Target, destination: Target, revision: String): Result {
        val parent = target.parent ?: throw AuthorizedDocumentFailure("authorized_root_protected")
        val folder = current(destination)
        if (!folder.directory || !folder.create) throw AuthorizedDocumentFailure("destination_not_writable_directory")
        if (target.path.isEmpty() || destination.path.take(target.path.size) == target.path)
            throw AuthorizedDocumentFailure("destination_inside_source")
        validPath(destination.path + target.node.name)
        protectSubtree(target)
        val before = expected(target, revision)
        if (!before.node.move) throw AuthorizedDocumentFailure("move_unsupported")
        if (named(folder, before.node.name) != null) throw AuthorizedDocumentFailure("name_conflict")
        try {
            check()
            val moved = provider.move(before.node, parent, folder)
            val current = named(folder, before.node.name)
            if (moved.name != before.node.name || current?.key != moved.key || named(parent, before.node.name) != null)
                throw AuthorizedDocumentFailure("move_unconfirmed", true)
            val next = Target(moved, folder, destination.path + moved.name)
            val after = snapshot(next)
            if (before.sha256 != after.sha256) throw AuthorizedDocumentFailure("document_source_changed", true)
            check()
            return Result(description(after).put("moved", true), moved, folder, next.path)
        } catch (error: AuthorizedDocumentFailure) { throw AuthorizedDocumentFailure(error.code, true, error.recoveryNames) }
        catch (_: Exception) { throw AuthorizedDocumentFailure("move_unconfirmed", true) }
    }
    fun delete(target: Target, revision: String): Result {
        protectSubtree(target)
        val before = expected(target, revision)
        if (!before.node.delete) throw AuthorizedDocumentFailure("delete_unsupported")
        if (before.node.directory && rows(before.node).isNotEmpty()) throw AuthorizedDocumentFailure("directory_not_empty")
        val parent = target.parent ?: throw AuthorizedDocumentFailure("authorized_root_protected")
        try {
            check()
            if (!provider.delete(before.node) || rows(parent).any { it.key == before.node.key || it.name == before.node.name })
                throw AuthorizedDocumentFailure("delete_unconfirmed", true)
            check()
            return Result(JSONObject().put("deleted", true).put("exists", false).put("display_name", before.node.name)
                .put("kind", if (before.node.directory) "directory" else "file").put("revision", before.revision)
                .put("scope", "authorized_saf_tree").put("atomic_against_external_apps", false))
        } catch (error: AuthorizedDocumentFailure) { throw AuthorizedDocumentFailure(error.code, true, error.recoveryNames) }
        catch (_: Exception) { throw AuthorizedDocumentFailure("delete_unconfirmed", true) }
    }
}
