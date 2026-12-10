package com.yichen.android

import android.content.Context
import android.os.CancellationSignal
import android.os.ParcelFileDescriptor
import java.io.File
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import org.json.JSONObject

/** One owner-owned backend; Activity bindings are grant UI only, never read lifetime. */
class MobileDeviceReadPort internal constructor(context: Context,
    private val authenticated: () -> Boolean, private val identitySession: () -> String,
    private val personalWeatherSnapshot: (String) -> String? = { null },
    foreground: () -> Boolean = { false }) {
    private val backend = MobileDeviceReadBackend(context, authenticated, identitySession)
    internal val localFiles: MobileLocalFileReferences get() = backend.localFiles
    private val appContext = context.applicationContext
    private data class PrivateScope(val root: File, val session: String, val generation: Long)
    @Volatile private var privateScope: PrivateScope? = null
    private val controls = MobileDeviceControlPort(authenticated, identitySession)
    private val charts = MobileChartRenderer(context, authenticated, identitySession)
    private val multimedia = MobileMultimediaPort(authenticated, identitySession)
    private val workspaceStorage = MobileWorkspaceStorage(context, authenticated, identitySession, foreground, localFiles)

    init { backend.bindWorkspaceBinding(workspaceStorage::directoryUiBinding) }

    internal fun bind(value: DeviceAccess) { value.bindReadBackend(backend); workspaceStorage.bind(value) }

    internal fun unbind(value: DeviceAccess) { value.unbindReadBackend(backend); workspaceStorage.unbind(value) }

    internal fun invalidate() { backend.invalidate(); localFiles.invalidate(); controls.invalidate(); workspaceStorage.invalidate(); charts.invalidate(); multimedia.close() }

    internal fun close() { privateScope = null; backend.close(); controls.close(); workspaceStorage.close(); charts.close(); multimedia.close() }

    internal fun bindPrivateUploadRoot(root: File?, session: String, generation: Long) {
        backend.bindPrivateUploadRoot(root, session, generation)
        workspaceStorage.bindRoot(root, session, generation)
        privateScope = if (root != null && session.isNotBlank() && generation > 0 && authenticated() && identitySession() == session)
            PrivateScope(root.canonicalFile, session, generation) else null
        charts.bind(privateScope?.session.orEmpty(), privateScope?.generation ?: 0)
        multimedia.bind(root, privateScope?.session.orEmpty(), privateScope?.generation ?: 0)
    }

    fun newMediaCancellation(): CancellationSignal = CancellationSignal()

    @JvmOverloads
    fun mediaCallJson(session: String, generation: Long, run: String, operation: String, arguments: String,
        cancellation: CancellationSignal? = null): String = try {
        check(arguments.toByteArray().size <= 8192)
        val request = JSONObject(arguments)
        val reference = request.optString("source_resource_ref")
        if (reference.isBlank()) multimedia.call(session, generation, run, operation, arguments, cancellation)
        else {
        val scope = privateScope
        check(scope != null && scope.session == session && scope.generation == generation && authenticated() && identitySession() == session)
        backend.openAgentMediaDescriptor(session, run, reference, cancellation).use { descriptor ->
            request.remove("source_resource_ref")
            request.put("source", "authorized_fd").put("source_fd", descriptor.fd)
            multimedia.call(session, generation, run, operation, request.toString(), cancellation)
        }
        }
    } catch (_: Exception) {
        JSONObject().put("ok", false).put("error_code", "authorized_media_unavailable_or_nonseekable").toString()
    }

    /** Filled chart JSON only; no paths, code, network or attachment publication capability. */
    fun newChartCancellation(): CancellationSignal = CancellationSignal()

    @JvmOverloads
    fun chartRenderJson(session: String, generation: Long, registrationJson: String,
        cancellation: CancellationSignal? = null): String = charts.renderJson(session, generation, registrationJson, cancellation)

    /** Platform facts only. The original governance authority must separately approve every AI operation. */
    fun coreStorageGrantJson(session: String, generation: Long): String = try {
        val expected = privateScope
        check(expected != null && expected.session == session && expected.generation == generation &&
            authenticated() && identitySession() == session) { "mobile.core_files.scope_changed" }
        val granted = MobileAllFilesAccess.isGranted()
        val data = JSONObject().put("all_files_access", granted)
        if (granted) data.put("application_data_root", appContext.dataDir.canonicalPath)
            .put("runtime_root", expected.root.path)
        check(privateScope == expected && authenticated() && identitySession() == session) { "mobile.core_files.scope_changed" }
        JSONObject().put("ok", true).put("data", data).toString()
    } catch (_: Exception) {
        JSONObject().put("ok", false).put("error_code", "mobile.core_files.scope_changed").toString()
    }

    /** Human journal capability only; not registered by the model's device-tool adapter. */
    fun journalCallJson(session: String, generation: Long, operation: String, arguments: String): String =
        workspaceStorage.callJson(session, generation, operation, arguments)

    internal fun prepareJournalImport(session: String, generation: Long, bindingId: String, uris: List<android.net.Uri>,
        flags: Int, samsungOrder: String, reply: (String) -> Unit) =
        workspaceStorage.prepareJournalImport(session, generation, bindingId, uris, flags, samsungOrder, reply)

    internal fun readJournalPage(session: String, generation: Long, bindingId: String, id: String, revision: String,
        pageId: String, region: JournalPageRenderer.Region? = null, maxEdge: Int = 1536, copy: String? = null): JournalPageRead =
        workspaceStorage.readJournalPage(session, generation, bindingId, id, revision, pageId, region, maxEdge, copy)

    internal fun readJournalImportPage(session: String, generation: Long, bindingId: String, importToken: String,
        pageId: String, region: JournalPageRenderer.Region? = null, maxEdge: Int = 1536): JournalPageRead =
        workspaceStorage.readJournalImportPage(session, generation, bindingId, importToken, pageId, region, maxEdge)

    /** Fixed meme-library storage only; not an arbitrary file or device-tool capability. */
    fun memeCallJson(session: String, generation: Long, operation: String, arguments: String): String =
        workspaceStorage.memeCallJson(session, generation, operation, arguments)

    /** Human framework stickers are independent of the Beichen meme library. */
    fun frameworkStickerCallJson(session: String, generation: Long, operation: String, arguments: String): String =
        workspaceStorage.frameworkStickerCallJson(session, generation, operation, arguments)

    fun newDocumentCancellation(): CancellationSignal = CancellationSignal()

    @JvmOverloads
    fun documentCallJson(session: String, generation: Long, operation: String, arguments: String,
        cancellation: CancellationSignal? = null): String =
        workspaceStorage.documentCallJson(session, generation, operation, arguments, cancellation)

    internal fun prepareJournalOrganize(session: String, generation: Long, bindingId: String, id: String,
        revision: String, pageIds: List<String>): String =
        workspaceStorage.prepareJournalOrganize(session, generation, bindingId, id, revision, pageIds)

    fun bindJournalOrganize(session: String, generation: Long, sourceRef: String, conversation: String, run: String): Boolean =
        workspaceStorage.bindJournalOrganize(session, generation, sourceRef, conversation, run)

    fun bindChatNoteOrganizeJson(session: String, generation: Long, run: String, conversation: String, sourcesJson: String): String =
        workspaceStorage.bindChatNoteOrganize(session, generation, run, conversation, sourcesJson)

    fun journalOrganizeManifest(session: String, generation: Long, sourceRef: String, run: String): String =
        workspaceStorage.journalOrganizeManifest(session, generation, sourceRef, run)

    fun journalOrganizeStillCurrent(session: String, generation: Long, sourceRef: String, run: String, pageId: String?): Boolean =
        workspaceStorage.journalOrganizeStillCurrent(session, generation, sourceRef, run, pageId)

    @JvmOverloads
    fun releaseJournalOrganize(session: String, generation: Long, sourceRef: String, run: String? = null) {
        workspaceStorage.releaseJournalOrganize(session, generation, sourceRef, run)
    }

    fun readJournalOrganizePageJson(session: String, generation: Long, sourceRef: String, run: String, pageId: String,
        regionJson: String, maxEdge: Int): String = try {
        val region = if (regionJson.isEmpty()) null else JSONObject(regionJson).let {
            JournalPageRenderer.Region(it.getDouble("left"), it.getDouble("top"), it.getDouble("right"), it.getDouble("bottom"))
        }
        val result = if (sourceRef.startsWith("chat-note-"))
            workspaceStorage.readChatNotePage(session, generation, sourceRef, run, pageId, region, maxEdge)
        else workspaceStorage.readJournalRunPage(session, generation, sourceRef, run, pageId, region, maxEdge)
        val reply = JSONObject().put("ok", true).put("data", result.data)
        result.image?.let { image ->
            reply.put("image", JSONObject().put("width", image.width).put("height", image.height).put("mime", image.mime)
                .put("base64", android.util.Base64.encodeToString(image.bytes, android.util.Base64.NO_WRAP)))
        }
        reply.toString()
    } catch (error: JournalDocumentFailure) {
        JSONObject().put("ok", false).put("error_code", error.code).toString()
    } catch (_: Exception) {
        JSONObject().put("ok", false).put("error_code", "journal.page_unavailable").toString()
    }

    fun publishJournalOrganizedDocument(session: String, generation: Long, sourceRef: String, run: String,
        name: String, mime: String, base64Payload: String): String =
        workspaceStorage.publishJournalOrganizedDocument(session, generation, sourceRef, run, name, mime, base64Payload)

    fun publishChatNoteOrganizedDocument(session: String, generation: Long, sourceRef: String, run: String,
        name: String, mime: String, base64Payload: String, review: Boolean): String =
        workspaceStorage.publishJournalOrganizedDocument(session, generation, sourceRef, run, name, mime, base64Payload, review)

    @JvmOverloads
    fun openWorkspaceDocument(session: String, generation: Long, bindingId: String, path: String,
        documentUri: String, cancellation: CancellationSignal? = null): ParcelFileDescriptor =
        workspaceStorage.openWorkspaceDocument(session, generation, bindingId, path, documentUri, cancellation)

    fun cancelRun(session: String, runId: String) {
        backend.cancelRun(session, runId)
        controls.cancelRun(session, runId)
    }

    fun agentControlJson(session: String, runId: String, operation: String, arguments: String): String =
        controls.agentControlJson(session, runId, operation, arguments)

    fun agentReadJson(session: String, runId: String, operation: String, arguments: String): String {
        return backend.agentReadJson(session, runId, operation, arguments)
    }

    fun agentUploadedImagesJson(session: String, runId: String, generation: Long, uploads: String, arguments: String): String =
        backend.agentUploadedImagesJson(session, runId, generation, uploads, arguments)

    /** Native typed attachment admission only. Never registered as a model tool. */
    fun bindLocalFileReferencesJson(session: String, generation: Long, run: String, conversation: String,
        referencesJson: String): String = try {
        check(referencesJson.length <= 1024)
        val values = org.json.JSONArray(referencesJson)
        val references = (0 until values.length()).map { values.getString(it) }
        require(references.all { it.matches(Regex("android-resource-[0-9a-f]{32}")) })
        localFiles.bindRun(session, generation, run, conversation, references)
        JSONObject().put("ok", true).toString()
    } catch (error: Exception) {
        JSONObject().put("ok", false).put("error_code", error.message?.takeIf { it.startsWith("mobile.attachments.") }
            ?: "mobile.attachments.reference_binding_invalid").toString()
    }

    fun personalContextJson(session: String): String = try {
        check(session.isNotBlank() && authenticated() && session == identitySession())
        val weather = personalWeatherSnapshot(session)?.takeIf { it.isNotBlank() && it.length <= 100 && it.none(Char::isISOControl) }
        check(authenticated() && session == identitySession())
        val date = LocalDate.now()
        JSONObject().put("ok", true).put("data", JSONObject().put("date", date.toString())
            .put("time_zone", java.util.TimeZone.getDefault().id)
            .put("weekday", date.format(DateTimeFormatter.ofPattern("EEEE", Locale.CHINA)))
            .put("weather", weather ?: JSONObject.NULL)).toString()
    } catch (_: Exception) {
        JSONObject().put("ok", false).put("error_code", "mobile.personal.scope_changed").toString()
    }
}
