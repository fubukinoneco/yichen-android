package com.yichen.android

import android.os.ParcelFileDescriptor
import java.io.Closeable
import java.io.File
import java.io.FileNotFoundException
import java.util.Locale
import org.json.JSONArray
import org.json.JSONObject

/** Only the trusted note tool supplies sent attachment descriptors. No URI is accepted over the bridge. */
internal class MobileChatNoteSources(private val localFiles: MobileLocalFileReferences) {
    sealed interface Original {
        data class Image(val upload: MobileUploadImageDecoder.Source) : Original
        data class Vendor(val filename: String, val open: () -> ParcelFileDescriptor,
            val archive: JournalPageRenderer.ChatArchive) : Original
    }

    data class Page(val id: String, val number: Int, val attachmentId: String, val original: Original,
        val geometry: JournalPageRenderer.Page? = null) {
        fun summary(): JSONObject = JSONObject().put("page_id", id).put("page_number", number)
            .put("attachment_id", attachmentId).put("source_page", geometry?.sourcePage ?: 1)
            .put("source_kind", (original as? Original.Vendor)?.archive?.inspection?.kind ?: "image").also {
                if (original is Original.Vendor && geometry != null) {
                    it.put("filename", original.filename).put("width", geometry.width).put("height", geometry.height)
                    geometry.limitation?.let { code -> it.put("limitation", code) }
                }
            }
    }

    class Selection(val pages: Map<String, Page>, private val archives: List<Original.Vendor>) : Closeable {
        val archiveCount get() = archives.size
        fun manifest() = JSONArray(pages.values.map { it.summary() })
        override fun close() = archives.forEach { runCatching { it.archive.close() } }
    }

    fun prepare(session: String, generation: Long, conversation: String, rows: JSONArray, archiveBudget: Int,
        fence: () -> Unit): Selection {
        if (rows.length() !in 1..MAX_SOURCES) throw JournalDocumentFailure("arguments_invalid")
        val pages = LinkedHashMap<String, Page>()
        val seen = HashSet<String>()
        val archives = ArrayList<Original.Vendor>()
        try {
            for (index in 0 until rows.length()) {
                fence()
                if (pages.size >= MAX_PAGES) throw JournalDocumentFailure("source_page_limit")
                val row = rows.optJSONObject(index) ?: throw JournalDocumentFailure("arguments_invalid")
                val attachment = row.opt("attachment_id") as? String ?: throw JournalDocumentFailure("arguments_invalid")
                val id = attachment.removePrefix("att_")
                if (!attachment.startsWith("att_") || !MobileJournalDocuments.validId(id) || !seen.add(attachment))
                    throw JournalDocumentFailure("arguments_invalid")
                val fields = row.keys().asSequence().toSet()
                if (fields == IMAGE_FIELDS) {
                    val upload = imageSource(id, row)
                    if (pages.containsKey(id)) throw JournalDocumentFailure("page_binding_invalid")
                    pages[id] = Page(id, pages.size + 1, attachment, Original.Image(upload))
                    continue
                }
                if (fields != setOf("attachment_id")) throw JournalDocumentFailure("arguments_invalid")
                if (archives.size >= archiveBudget) throw JournalDocumentFailure("chat_archive_limit")
                val source = readLocal { localFiles.source(id, conversation, session, generation, sentOnly = true) }
                val kind = when (source.name.lowercase(Locale.ROOT).substringAfterLast('.', "")) {
                    "sdocx" -> "samsung"
                    "hinote" -> "huawei"
                    else -> throw JournalDocumentFailure("source_format_unsupported")
                }
                val open = {
                    readLocal { localFiles.open(source, session, generation, sentOnly = true) }
                }
                val archive = try {
                    JournalPageRenderer.openChatArchive(open, kind, MAX_PAGES - pages.size)
                } catch (error: JournalPageRenderer.Failure) {
                    throw JournalDocumentFailure(if (error.code == "unsupported_format") "source_format_unsupported" else error.code)
                }
                val vendor = Original.Vendor(source.name, open, archive)
                archives.add(vendor)
                for (geometry in archive.inspection.pages) {
                    val salt = listOf(attachment, archive.inspection.sourceStamp, geometry.sourcePage).joinToString(":")
                    val pageId = MobileJournalDocuments.digest(salt.toByteArray(Charsets.UTF_8)).take(32)
                    if (pages.containsKey(pageId)) throw JournalDocumentFailure("page_binding_invalid")
                    pages[pageId] = Page(pageId, pages.size + 1, attachment, vendor, geometry)
                }
            }
            fence()
            return Selection(pages, archives)
        } catch (error: Throwable) {
            archives.forEach { runCatching { it.archive.close() } }
            throw error
        }
    }

    private fun imageSource(id: String, row: JSONObject): MobileUploadImageDecoder.Source {
        val basename = row.opt("basename") as? String ?: throw JournalDocumentFailure("arguments_invalid")
        val sha = row.opt("sha256") as? String ?: throw JournalDocumentFailure("arguments_invalid")
        val size = when (val bytes = row.opt("size_bytes")) {
            is Int -> bytes.toLong()
            is Long -> bytes
            else -> throw JournalDocumentFailure("arguments_invalid")
        }
        if (!basename.matches(Regex("$id\\.[a-z0-9]{1,10}")) || !MobileJournalDocuments.validRevision(sha) ||
            size !in 0..(256L * 1024 * 1024)) throw JournalDocumentFailure("arguments_invalid")
        return MobileUploadImageDecoder.Source(basename, size, sha)
    }

    private fun <T> readLocal(action: () -> T): T = try {
        action()
    } catch (_: SecurityException) {
        throw JournalDocumentFailure("source_permission_required")
    } catch (_: FileNotFoundException) {
        throw JournalDocumentFailure("source_unavailable")
    } catch (error: IllegalStateException) {
        throw JournalDocumentFailure(when (error.message) {
            "mobile.attachments.reference_permission_expired" -> "source_permission_required"
            "mobile.attachments.reference_changed" -> "source_changed"
            "mobile.attachments.scope_changed" -> "scope_changed"
            else -> "source_unavailable"
        })
    }

    private fun <T> withImage(root: File, image: Original.Image, fence: () -> Unit, action: (java.io.FileDescriptor) -> T): T {
        if (image.upload.size !in 1..MobileUploadImageDecoder.MAX_SOURCE_BYTES)
            throw JournalDocumentFailure("source_unavailable")
        return try {
            MobileUploadImageDecoder.withVerifiedSource(root, image.upload, fence, action)
        } catch (error: MobileUploadImageDecoder.Failure) {
            throw JournalDocumentFailure(if (error.code == "private_upload_source_changed") "source_changed" else "source_unavailable")
        } catch (_: android.system.ErrnoException) {
            throw JournalDocumentFailure("source_unavailable")
        }
    }

    fun verify(root: File, original: Original, fence: () -> Unit) {
        fence()
        when (original) {
            is Original.Image -> withImage(root, original, fence) { Unit }
            is Original.Vendor -> try {
                original.archive.verify(original.open)
            } catch (error: JournalPageRenderer.Failure) {
                throw JournalDocumentFailure(error.code)
            }
        }
        fence()
    }

    fun read(root: File, page: Page, region: JournalPageRenderer.Region?, maxEdge: Int, fence: () -> Unit): JournalPageRead {
        val summary = page.summary().put("kind", "image")
        return try {
            fence()
            val rendered = when (val original = page.original) {
                is Original.Image -> withImage(root, original, fence) { fd ->
                    JournalPageRenderer.readAttachedPhoto({ ParcelFileDescriptor.dup(fd) }, region, maxEdge)
                }
                is Original.Vendor -> original.archive.read(original.open, checkNotNull(page.geometry), region, maxEdge)
            }
            fence()
            JournalPageRead(summary.put("state", "ready").put("warning", rendered.warning), rendered)
        } catch (error: JournalPageRenderer.Failure) {
            val state = when (error.code) {
                "source_changed" -> "source_changed"
                "source_unreadable", "source_unavailable", "source_unseekable" -> "source_unavailable"
                "samsung_renderer_timeout", "samsung_renderer_busy", "renderer_unavailable" -> "page_unavailable"
                else -> "page_unsupported"
            }
            JournalPageRead(summary.put("state", state).put("reason", error.code))
        } catch (error: JournalDocumentFailure) {
            if (error.code !in setOf("source_changed", "source_unavailable", "source_permission_required")) throw error
            JournalPageRead(summary.put("state", error.code))
        }
    }

    companion object {
        const val MAX_ARCHIVES = 8
        private const val MAX_SOURCES = 64
        private const val MAX_PAGES = MobileJournalDocuments.MAX_PAGES
        private val IMAGE_FIELDS = setOf("attachment_id", "basename", "sha256", "size_bytes")
    }
}
