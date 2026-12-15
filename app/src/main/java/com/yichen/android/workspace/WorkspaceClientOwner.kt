package com.yichen.android.workspace

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import com.yichen.android.MobileDiagnosticLog
import com.yichen.android.MobilePixelSource
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors

/** Application-owned read projection and manual human journal; views never own its lifetime. */
internal class WorkspaceClientOwner private constructor(context: Context) {
    private data class Fence(val auth: WorkspaceAuth, val peerId: String, val epoch: Long)
    private data class ViewSelection(val auth: WorkspaceAuth, val peerId: String?)
    private data class History(val messages: List<WorkspaceMessage>, val next: String?, val browsingOlder: Boolean = false)
    private data class ReplyEvidence(val fence: Fence, val transport: WorkspaceTransport, val session: String,
        val conversation: String, val ids: Set<String>)
    private data class ReplySelection(val evidence: ReplyEvidence, val quote: WorkspaceReplyQuote)
    private class MaintenanceLease(val complete: () -> Unit) {
        @Volatile var cancelled = false
        @Volatile var finished = false
    }
    private data class PulseTurn(val startedForeground: Boolean, val backgroundToken: Long, val deadline: Long,
        val lease: MaintenanceLease? = null)
    private data class AppearanceBurst(val ticket: Fence, val source: MobilePixelSource, val turn: PulseTurn,
        var cursor: WorkspaceAppearancePublisher.Cursor? = null)
    private data class AppearanceDirty(val ticket: Fence, val source: MobilePixelSource)
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor { task -> Thread(task, "workspace-client").apply { isDaemon = true } }
    private val store = WorkspaceStore.shared(File(context.applicationContext.noBackupFilesDir.canonicalFile, "workspace_client"))
    private val listeners = CopyOnWriteArrayList<() -> Unit>()
    private val pulses = WorkspacePulseGate<Fence>()
    private val activationAttempts = WorkspaceActivationAttempts()
    private val connectionRetries = WorkspaceConnectionRetries()
    private val gate = Any()
    // View hints are never authorization. Only publish records the worker's committed selection.
    private var lastVerifiedViewAuth: WorkspaceAuth? = null
    @Volatile private var viewSelection: ViewSelection? = null
    @Volatile private var auth: WorkspaceAuth? = null
    @Volatile private var identityPort: WorkspaceIdentityPort? = null
    @Volatile private var runtimePort: WorkspaceRuntimePort? = null
    @Volatile private var appearancePort: WorkspaceAppearancePort? = null
    @Volatile private var intentPeer: String? = null
    @Volatile private var epoch = 0L
    @Volatile private var transport: WorkspaceTransport? = null
    @Volatile private var current = WorkspaceSnapshot()
    @Volatile private var beforeRemoteIntent: () -> Unit = {}
    private var stateAuth: WorkspaceAuth? = null
    @Volatile private var foreground = false
    private var preferences = WorkspaceStore.Preferences()
    private var contacts = emptyList<WorkspaceContact>()
    private var cachedConversations = emptyList<WorkspaceCachedConversation>()
    private var groups = emptyList<WorkspaceGroup>()
    private var groupsNext: String? = null
    private var groupsRevision: String? = null
    private var groupsComplete = false
    private val groupsSeen = mutableSetOf<String>()
    private var localParticipant: WorkspaceParticipantRef? = null
    private var roster: WorkspaceRoster? = null
    private var nextRosterObservation = 0L
    private var selectedConversation: String? = null
    private var selectedSession: OnlineSession? = null
    private var sessionDirectoryScope: Fence? = null
    private var sessionDirectory = OnlineSessionDirectory()
    private var sessionPage: OnlineSessionPage? = null
    private val onlineSelection = java.util.concurrent.atomic.AtomicLong()
    private var directoryNext: String? = null
    private var directoryRevision: String? = null
    private var directoryComplete = false
    private val directorySeen = mutableSetOf<String>()
    private val histories = LinkedHashMap<String, History>(8, .75f, true)
    private val profileAvatars = LinkedHashMap<String, String?>(64, .75f, true)
    private var draft = ""
    private var draftFiles: WorkspaceFiles? = null
    private var draftImages = emptyList<WorkspacePositionedMedia>()
    @Volatile private var imageDraftRevision = 0L
    private var replyEvidence: ReplyEvidence? = null
    private var replySelection: ReplySelection? = null
    private var notice: String? = null
    private var busy = false
    private var activeUntil = 0L
    private var handshakeSerial = 0L
    private val presence = WorkspacePresence()
    private val sourcePresence = WorkspaceSourcePresenceLedger()
    private var receiptScanOffset = 0
    private var groupReceiptScanOffset = 0
    private var publishedLocalProfileRevision: String? = null
    private var acceptanceReceipt = WorkspaceAcceptanceReceipt()
    @Volatile private var relayScopeStatus: JSONObject? = null
    // The next candidate targets v3 through the original bounded v2 bootstrap.
    private val requestedClientVersion = WorkspaceOriginProtocol.CLIENT_VERSION
    private var timer: Runnable? = null
    @Volatile private var timerSerial = 0L
    private var expiryTimer: Runnable? = null
    @Volatile private var backgroundBatch = false
    @Volatile private var backgroundPulseEpoch = 0L
    @Volatile private var maintenanceLease: MaintenanceLease? = null
    private var appearanceBurst: AppearanceBurst? = null
    private var appearanceDirty: AppearanceDirty? = null
    @Volatile private var payloadCache: ((JSONObject) -> JSONObject)? = null
    fun setPayloadCache(cache: ((JSONObject) -> JSONObject)?) { payloadCache = cache }
    private fun payloadPort(identity: WorkspaceAuth): ((JSONObject) -> JSONObject)? = payloadCache?.let { port -> { command ->
        check(auth == identity) { "workspace.scope_changed" }; port(command).also { check(auth == identity) { "workspace.scope_changed" } }
    } }
    private fun recoverPayloadCache(identity: WorkspaceAuth) {
        val port = payloadPort(identity) ?: return
        check(auth == identity) { "workspace.scope_changed" }
        val saved = store.payloadSnapshot(identity.partition)
        val draftIds = saved.draftIds + draftFiles?.attachments.orEmpty().map { it.getJSONObject("file_ref").getString("file_id") }
        RemoteMediaPayloadCache.reconcile(port, "personal:${identity.partition}", saved.rows, draftIds, { auth == identity }) { row ->
            store.payloadAcknowledged(identity.partition, row.mutation, row.fingerprint)
        }
    }
    private fun mediaScope(value: WorkspaceSnapshot = snapshot()): String? {
        val peer = value.peers.singleOrNull { it.id == value.selectedPeerId } ?: return null
        return value.selectedConversationId?.let { RemoteMediaPayloadCache.scope("personal", peer.workspaceId, it) }
    }
    fun mediaAvailable(messageId: String, partId: String, complete: (Result<Boolean>) -> Unit) {
        val identity = auth; val shown = snapshot()
        fun current() = snapshot().let { auth == identity && it.scopeEpoch == shown.scopeEpoch &&
            it.selectedPeerId == shown.selectedPeerId && it.selectedConversationId == shown.selectedConversationId }
        worker.execute {
            val result = runCatching {
                check(current())
                val message = shown.messages.singleOrNull { it.id == messageId } ?: error("workspace.media_source_invalid")
                val ref = if (partId.startsWith("file:")) message.files?.attachments?.singleOrNull {
                    it.getJSONObject("file_ref").optString("file_id") == partId.removePrefix("file:")
                }?.getJSONObject("file_ref") else message.content?.parts?.let { parts -> (0 until parts.length()).map { parts.getJSONObject(it) }
                    .singleOrNull { it.optString("part_id") == partId && it.optString("kind") == "attachment" }?.getJSONObject("attachment")?.getJSONObject("media_ref") }
                checkNotNull(ref) { "workspace.media_source_invalid" }
                val peer = shown.peers.single { it.id == shown.selectedPeerId }
                RemoteMediaPayloadCache.available(payloadPort(requireNotNull(identity)), RemoteMediaPayloadCache.receivedPath("personal", peer.workspaceId, ref))
            }
            main.post { complete(if (current()) result else Result.failure(WorkspaceException("workspace.scope_changed"))) }
        }
    }

    fun snapshot(): WorkspaceSnapshot {
        val value = current
        return if (value.online && SystemClock.elapsedRealtime() >= value.acceptedOnlineUntilElapsedMillis)
            value.copy(online = false) else value
    }
    val hasReceiveIntent get() = snapshot().hasReceiveIntent
    val backgroundIntervalMillis get() = snapshot().backgroundIntervalMillis
    /** Null is unknown (including an older unsupported Host), never disabled or absent. */
    fun scopeStatusSnapshot(): JSONObject? = relayScopeStatus?.let { JSONObject(it.toString()) }

    fun observe(listener: () -> Unit): () -> Unit {
        listeners.add(listener)
        return { listeners.remove(listener) }
    }

    fun loadMedia(messageId: String, partId: String, complete: (Result<File>) -> Unit) {
        val ticket = fence()
        val shown = snapshot()
        val conversation = shown.selectedConversationId
        if (ticket == null || conversation == null || shown.scopeEpoch != ticket.epoch || shown.selectedPeerId != ticket.peerId) {
            main.post { complete(Result.failure(WorkspaceException("workspace.session_required"))) }; return
        }
        fun current() = snapshot().let {
            accepts(ticket) && it.selectedPeerId == ticket.peerId && it.selectedConversationId == conversation
        }
        worker.execute {
            val result = runCatching {
                if (!current()) throw WorkspaceException("workspace.scope_changed")
                val message = histories[conversation]?.messages?.singleOrNull { it.id == messageId && it.conversationId == conversation }
                    ?: throw WorkspaceException("workspace.media_source_invalid")
                val peer = preferences.peers.singleOrNull { it.id == ticket.peerId } ?: throw WorkspaceException("workspace.scope_changed")
                val link = connect(ticket, peer)
                try {
                    val runtime = runtimePort ?: throw WorkspaceException("workspace.runtime_unavailable")
                    if (partId.startsWith("file:")) {
                        if (!link.filesSupported(peer.json())) throw WorkspaceException("workspace.file_publication_unsupported")
                    } else if (!link.contentSupported(peer.json())) throw WorkspaceException("workspace.media_publication_unsupported")
                    WorkspaceMediaTransfer.download(link, peer.json(), runtime, message, partId).also {
                        if (!current()) throw WorkspaceException("workspace.scope_changed")
                    }
                } finally { link.releaseSocket() }
            }
            main.post {
                if (current()) complete(result)
                else complete(Result.failure(WorkspaceException("workspace.scope_changed")))
            }
        }
    }

    /** Hub-owned mutual exclusion of new remote intents, not cancellation of accepted work. */
    fun setBeforeRemoteIntent(listener: () -> Unit) { beforeRemoteIntent = listener }

    fun project(identity: JSONObject?, nativePort: WorkspaceIdentityPort?, runtimePort: WorkspaceRuntimePort? = null,
        appearancePort: WorkspaceAppearancePort? = null) {
        val next = WorkspaceAuth.from(identity).takeIf { nativePort != null }
        this.identityPort = nativePort; this.runtimePort = runtimePort; this.appearancePort = appearancePort
        var restoreView = false
        val changed = synchronized(gate) {
            if (auth == next) false else {
                restoreView = next != null && next == lastVerifiedViewAuth
                if (next != null) lastVerifiedViewAuth = next
                auth = next; epoch++; intentPeer = null; transport?.close(); transport = null; relayScopeStatus = null; true
            }
        }
        if (!changed) return
        val priorView = viewSelection?.takeIf { restoreView && it.auth == next }
        pulses.discardOutput()
        // Clear identity-bound pixels immediately, before disk IO or another Activity render.
        current = WorkspaceSnapshot(revision = current.revision + 1, identity = next?.partition,
            selectedPeerId = priorView?.peerId)
        notifyChanged()
        worker.execute {
            if (auth != next) return@execute
            stateAuth = next
            bindSessionDirectory(null)
            bindSessionDirectory(null)
            activationAttempts.clear()
            connectionRetries.clear()
            preferences = WorkspaceStore.Preferences(); contacts = emptyList(); cachedConversations = emptyList(); selectedConversation = null; selectedSession = null
            resetGroups()
            directoryNext = null; directoryRevision = null; directoryComplete = false; directorySeen.clear()
            histories.clear(); profileAvatars.clear(); sourcePresence.clear(); receiptScanOffset = 0
            publishedLocalProfileRevision = null; relayScopeStatus = null; draft = ""; draftFiles = null; draftImages = emptyList(); notice = null; activeUntil = 0
            replyEvidence = null; replySelection = null
            presence.reset(null, epoch)
            if (next != null) runCatching {
                val saved = store.preferences(next.partition)
                if (auth != next) return@execute
                // New authentication opens local chat; same-tuple recovery uses only the in-memory view hint.
                preferences = saved.copy(selected = priorView?.peerId?.takeIf { id -> saved.peers.any { it.id == id } })
                intentPeer = preferences.receive
                resetPresence()
                restoreDirectory(next)
            }.onFailure { notice = "workspace.storage_unavailable" }
            publish()
            schedule()
        }
    }

    fun foreground(value: Boolean) {
        if (foreground == value) return
        foreground = value
        if (!value) pulses.discardOutput()
        worker.execute { publish(); schedule(immediate = value) }
    }

    fun appearanceChanged() = worker.execute {
        val ticket = fence() ?: return@execute
        val source = runCatching { appearancePort?.selectedSource() }.getOrNull()?.takeIf { it.current() } ?: return@execute
        val burst = appearanceBurst
        if (burst == null || burst.ticket != ticket || burst.source.key != source.key || !burst.source.current())
            appearanceDirty = AppearanceDirty(ticket, source)
        schedule(immediate = true)
    }

    fun selectLocal() {
        worker.execute {
            val identity = auth ?: return@execute
            flushDraft(identity)
            preferences = preferences.copy(selected = null)
            savePreferences(identity); draft = ""; publish(); schedule()
        }
    }

    fun selectPeer(peerId: String) {
        val identity = auth ?: return
        if (snapshot().peers.none { it.id == peerId }) return
        beforeRemoteIntent()
        synchronized(gate) {
            if (intentPeer != peerId) {
                pulses.discardOutput()
                epoch++; intentPeer = peerId; transport?.close(); transport = null
                relayScopeStatus = null
            }
        }
        worker.execute {
            if (auth != identity || intentPeer != peerId) return@execute
            flushDraft(identity)
            val changedPeer = preferences.receive != peerId
            val changedSelection = preferences.selected != peerId
            preferences = preferences.copy(selected = peerId, receive = peerId)
            if (changedPeer) {
                contacts = emptyList(); cachedConversations = emptyList(); selectedConversation = null; selectedSession = null; histories.clear(); profileAvatars.clear(); sourcePresence.clear()
                resetGroups()
                publishedLocalProfileRevision = null; receiptScanOffset = 0; directoryNext = null
                directoryRevision = null; directoryComplete = false; directorySeen.clear()
                resetPresence(); restoreDirectory(identity)
            } else if (changedSelection) {
                if (contacts.isEmpty()) restoreDirectory(identity)
                restoreDraft(identity)
            }
            notice = null; savePreferences(identity); markActive(); publish()
            if (requestedClientVersion == WorkspaceOriginProtocol.CLIENT_VERSION) {
                val ticket = fence() ?: return@execute
                try {
                    // An explicit view selection uses the existing local bootstrap;
                    // audit/pulse paths never create a Core just to prove zero debt.
                    (runtimePort ?: error("workspace.runtime_unavailable")).prepareLocal()
                    check(accepts(ticket)) { "workspace.scope_changed" }
                    val peer = preferences.peers.find { it.id == ticket.peerId } ?: error("workspace.source_mismatch")
                    connectionRetries.rearm(WorkspaceActivationAttempts.Source.from(ticket.auth, peer))
                    activationAttempts.rearm(WorkspaceActivationAttempts.Source.from(ticket.auth, peer))
                } catch (failure: Exception) {
                    recordFailure(ticket, errorCode(failure)); publish(); schedule(); return@execute
                }
            }
            pulse()
        }
    }

    /** Explicitly retires this intent before any queued/new request can acquire a transport. */
    fun disconnect() {
        synchronized(gate) { epoch++; intentPeer = null; pulses.discardOutput(); transport?.close(); transport = null; relayScopeStatus = null }
        worker.execute {
            val identity = auth ?: return@execute
            preferences = preferences.copy(receive = null)
            activationAttempts.clear()
            savePreferences(identity); resetPresence(); notice = "workspace.peer_stop_unconfirmed"; publish(); schedule()
        }
    }

    fun setPowerMode(mode: WorkspacePowerMode) = worker.execute {
        val identity = auth ?: return@execute
        preferences = preferences.copy(mode = mode)
        savePreferences(identity)
        // The accepted deadline deliberately stays unchanged until a real future handshake.
        publish(); schedule()
    }

    fun readReceivingSettings(complete: (JSONObject?, String?) -> Unit) = receivingSettings(null, null, complete)

    fun setReceivingEnabled(enabled: Boolean, expectedRevision: Long, complete: (JSONObject?, String?) -> Unit) =
        receivingSettings(enabled, expectedRevision, complete)

    private fun receivingSettings(enabled: Boolean?, expectedRevision: Long?, complete: (JSONObject?, String?) -> Unit) {
        val identity = auth
        val runtime = runtimePort
        if (identity == null || runtime == null) {
            main.post { complete(null, "workspace.identity_unavailable") }; return
        }
        worker.execute {
            var committed: JSONObject? = null
            val result = runCatching {
                check(auth == identity) { "workspace.scope_changed" }
                val payload = if (enabled == null) JSONObject() else JSONObject()
                    .put("join_connected_servers", enabled).put("expected_revision", expectedRevision)
                val saved = runtime.invoke(if (enabled == null) "receive_settings" else "receive_settings_update", payload)
                check(auth == identity) { "workspace.scope_changed" }
                require(saved.opt("join_connected_servers") is Boolean && workspaceLong(saved, "revision") >= 0)
                committed = saved
                if (enabled == true) {
                    val ticket = fence()
                    val peer = ticket?.let { selected -> preferences.peers.find { it.id == selected.peerId } }
                    if (ticket != null && peer != null) {
                        val link = connect(ticket, peer, allowUpgrade = false)
                        try {
                            if (link.clientVersion == WorkspaceProtocol.CLIENT_VERSION) {
                                val handle = workspaceString(connectedSession ?: error("workspace.session_required"), "session_handle", 512)
                                val resumed = runtime.invoke("resume_v2_admission", JSONObject().put("session_handle", handle)
                                    .put("expected_revision", workspaceLong(saved, "revision")))
                                check(accepts(ticket) && link.holdsSession(handle)) { "workspace.scope_changed" }
                                require(resumed.keys().asSequence().toSet() == setOf("resumed") && resumed.opt("resumed") == true)
                            }
                        } finally { link.releaseSocket() }
                    }
                }
                saved
            }
            main.post { complete(committed, result.exceptionOrNull()?.let(::errorCode)) }
            // A new native user decision schedules one ordinary batch; it neither
            // replays manual messages nor cancels accepted work or its source.
            if (enabled != null && result.isSuccess && auth == identity) pulse()
        }
    }

    fun addPeer(raw: JSONObject, complete: (String?) -> Unit) {
        val identity = auth; val port = identityPort
        if (identity == null || port == null) { main.post { complete("workspace.identity_unavailable") }; return }
        val payload = JSONObject(raw.toString())
        worker.execute {
            val error = runCatching {
                check(auth == identity)
                val verified = port.invoke("verify_peer", payload)
                check(auth == identity)
                val peer = WorkspacePeer.verified(verified)
                WorkspaceProtocol.locator(peer.locator)
                require(preferences.peers.none { it.id != peer.id && it.deviceId == peer.deviceId && it.workspaceId == peer.workspaceId })
                require(preferences.peers.any { it.id == peer.id } || preferences.peers.size < WorkspaceStore.MAX_PEERS)
                if (peer.id == intentPeer) synchronized(gate) {
                    epoch++; transport?.close(); transport = null; relayScopeStatus = null; resetPresence()
                }
                preferences = preferences.copy(peers = preferences.peers.filterNot { it.id == peer.id } + peer)
                store.preferences(identity.partition, preferences); notice = null
            }.exceptionOrNull()?.let(::errorCode)
            if (auth == identity) { if (error != null) notice = error; publish() }
            main.post { complete(error) }
        }
    }

    fun selectContact(conversationId: String) = worker.execute {
        val identity = auth ?: return@execute
        if (contacts.none { it.conversationId == conversationId } && groups.none { it.conversationId == conversationId } &&
            cachedConversations.none { it.conversationId == conversationId }) return@execute
        val cachedOnly = contacts.none { it.conversationId == conversationId } && groups.none { it.conversationId == conversationId }
        flushDraft(identity); selectedSession = null; selectedConversation = conversationId; restoreDraft(identity)
        if (histories[conversationId]?.browsingOlder == true) histories.remove(conversationId)
        restoreHistory(identity, conversationId)
        markActive(); publish(); if (!cachedOnly) pulse()
    }

    private fun bindSessionDirectory(ticket: Fence?) {
        if (ticket != null && ticket == sessionDirectoryScope) return
        sessionDirectoryScope = ticket
        sessionDirectory = OnlineSessionDirectory()
        sessionPage = null
    }

    private fun projectSessions(next: String?, completeListing: Boolean = false) {
        sessionPage = OnlineSessionPage(sessionDirectory.rows, next)
        selectedSession?.let { selected ->
            val latest = sessionDirectory.rows.singleOrNull { it.ref == selected.ref && it.target == selected.target }
            if (latest != null && latest.revision >= selected.revision) selectedSession = latest
            else if (latest == null && completeListing) {
                // A completed list no longer includes this conversation. Preserve the draft, not its grants.
                selectedSession = selected.copy(send = false, rename = false, close = false)
            }
        }
        publish()
    }

    fun onlineSessions(target: OnlineSessionTarget, cursor: String?, complete: (Result<OnlineSessionPage>) -> Unit) {
        val request = OnlineSessionProtocol.list(cursor)
        sessionCall(target, "session_list", request) { result, peer, ticket ->
            val page = OnlineSessionProtocol.page(request, result, "personal", peer.workspaceId)
            bindSessionDirectory(ticket)
            if (cursor != null && cursor != sessionPage?.next) throw WorkspaceException("workspace.source_mismatch")
            sessionDirectory.applyPage(page.sessions, append = cursor != null)
            projectSessions(page.next, completeListing = page.next == null)
            page
        }.invoke(complete)
    }

    fun mutateSession(mutation: OnlineSessionMutation, complete: (Result<OnlineSession>) -> Unit) {
        val request = mutation.request()
        sessionCall(mutation.target, mutation.operation, request) { result, peer, ticket ->
            val session = OnlineSessionProtocol.receipt(mutation.operation, request, result, "personal", peer.workspaceId)
            if (session.target != mutation.target) throw WorkspaceException("workspace.source_mismatch", true)
            bindSessionDirectory(ticket)
            sessionDirectory.applyReceipt(session)
            if (session.state == "closed" && selectedSession?.let { it.ref == session.ref && it.revision <= session.revision } == true) {
                flushDraft(ticket.auth)
                selectedSession = null; selectedConversation = null; draft = ""; draftFiles = null; draftImages = emptyList()
            }
            projectSessions(sessionPage?.next)
            session
        }.invoke(complete)
    }

    private fun <T> sessionCall(target: OnlineSessionTarget, operation: String, request: JSONObject,
        parse: (JSONObject, WorkspacePeer, Fence) -> T): ((Result<T>) -> Unit) -> Unit = { complete ->
        val ticket = fence()
        val peer = snapshot().peers.find { it.id == ticket?.peerId && it.id == snapshot().selectedPeerId }
        if (ticket == null || peer == null) complete(Result.failure(WorkspaceException("workspace.source_mismatch")))
        else worker.execute {
            var dispatched = false
            val result = runCatching {
                if (!accepts(ticket) || preferences.selected != peer.id ||
                    contacts.none { !it.public && target == OnlineSessionTarget("actor", it.actorId.orEmpty()) }) {
                    throw WorkspaceException("workspace.source_mismatch")
                }
                val link = connect(ticket, peer)
                // A new gesture is a new TLS batch, even if the authenticated PDI session is still valid.
                try {
                    check(accepts(ticket))
                    if (activationAttempts.settlementOnly(WorkspaceActivationAttempts.Source.from(ticket.auth, peer),
                            requestedClientVersion, link.clientVersion)) throw WorkspaceException("workspace.activation_pending")
                    if (operation == "session_create" && contacts.singleOrNull {
                            !it.public && it.actorId == target.id
                        }?.let { roster?.find(it.deviceId, it.workspaceId, target.id)?.accepting } == false) {
                        throw WorkspaceException("conversation.target_offline")
                    }
                    dispatched = true
                    val result = link.call(peer.json(), operation, request)
                    if (!accepts(ticket)) throw WorkspaceException("workspace.source_mismatch", operation in OnlineSessionProtocol.mutations)
                    parse(result, peer, ticket)
                } finally { link.releaseSocket() }
            }.recoverCatching { failure ->
                if (failure is WorkspaceException) throw failure
                throw WorkspaceException("workspace.protocol_invalid", dispatched && operation in OnlineSessionProtocol.mutations, failure)
            }
            val code = (result.exceptionOrNull() as? WorkspaceException)?.code
            if (accepts(ticket) && code == "workspace.device_revoked") {
                recordFailure(ticket, code)
                publish()
            } else if (accepts(ticket) && operation == "session_list" && code in setOf(
                    "workspace.access_denied", "workspace.permission_denied", "remote.capability_forbidden",
                    "workspace.incompatible", "workspace.operation_unsupported", "conversation.forbidden",
                    "workspace.source_mismatch", "workspace.protocol_invalid")) {
                bindSessionDirectory(null)
                selectedSession = selectedSession?.copy(send = false, rename = false, close = false)
                publish()
            }
            main.post {
                if (accepts(ticket)) complete(result)
                else complete(Result.failure(WorkspaceException("workspace.source_mismatch",
                    dispatched && operation in OnlineSessionProtocol.mutations)))
            }
        }
    }

    fun selectOnlineSession(session: OnlineSession) {
        val ticket = fence() ?: return
        val selection = onlineSelection.incrementAndGet()
        worker.execute {
            val peer = preferences.peers.find { it.id == ticket.peerId } ?: return@execute
            if (selection != onlineSelection.get() || !accepts(ticket) || preferences.selected != peer.id || session.ref.authority != "personal" ||
                peer.workspaceId != session.ref.workspace || session.state != "open" ||
                ticket != sessionDirectoryScope || session !in sessionDirectory.rows ||
                contacts.none { !it.public && session.target == OnlineSessionTarget("actor", it.actorId.orEmpty()) }) return@execute
            flushDraft(ticket.auth)
            selectedSession = session
            selectedConversation = session.ref.id
            restoreDraft(ticket.auth)
            if (histories[session.ref.id]?.browsingOlder == true) histories.remove(session.ref.id)
            restoreHistory(ticket.auth, session.ref.id)
            markActive(); publish(); pulse()
        }
    }

    fun leaveOnlineSession() {
        val ticket = fence() ?: return
        onlineSelection.incrementAndGet()
        worker.execute {
            if (!accepts(ticket) || selectedSession == null) return@execute
            flushDraft(ticket.auth)
            selectedSession = null; selectedConversation = null; draft = ""; draftFiles = null; draftImages = emptyList()
            publish()
        }
    }

    fun setDraft(body: String, start: Int? = null, removed: Int = 0, inserted: Int = 0) {
        val shown = snapshot()
        val identity = auth ?: return
        val peer = shown.peers.find { it.id == shown.selectedPeerId } ?: return
        val conversation = shown.selectedConversationId ?: return
        worker.execute {
            if (auth != identity || epoch != shown.scopeEpoch || preferences.selected != peer.id || selectedConversation != conversation) return@execute
            if (draft == body) return@execute
            val images = WorkspaceHumanContent.editPositions(draftImages, body, start ?: 0,
                if (start == null) draft.length else removed, if (start == null) body.length else inserted)
            imageDraftRevision++
            draft = body
            // Bounded writes are serialized with enqueue, so navigation cannot overwrite another scope's draft.
            runCatching {
                val scope = WorkspaceStore.draftScope(peer, conversation)
                if (images.isEmpty()) store.draft(identity.partition, scope, body)
                else store.imageDraft(identity.partition, scope, body, images)
            }
                .onFailure { notice = errorCode(it) }
            if (images.isNotEmpty()) { draftImages = images; publish() }
        }
    }

    fun submit(body: String, complete: (Boolean, String?) -> Unit) {
        val shown = snapshot(); val identity = auth
        val peer = shown.peers.find { it.id == shown.selectedPeerId }
        val conversation = shown.selectedConversationId
        if (identity == null || peer == null || conversation == null || !shown.canSend) {
            main.post { complete(false, "workspace.conversation_unavailable") }; return
        }
        worker.execute {
            var accepted = false
            val error = runCatching {
                check(auth == identity && epoch == shown.scopeEpoch && preferences.selected == peer.id && selectedConversation == conversation && selectedSession?.send != false)
                val version = transport?.clientVersion ?: WorkspaceProtocol.CLIENT_VERSION
                val profileRequest = JSONObject()
                if (version != WorkspaceProtocol.CLIENT_VERSION) profileRequest.put("client_version", version)
                val profile = runtimePort?.invoke("human_profile", profileRequest) ?: error("workspace.identity_unavailable")
                check(auth == identity && epoch == shown.scopeEpoch && preferences.selected == peer.id && selectedConversation == conversation && selectedSession?.send != false)
                val author = WorkspaceAuthor.from(profile)
                require(author.kind == "human")
                author.avatar?.let(WorkspaceAvatarCache::rasterBytes)
                val reply = replySelection?.takeIf { it.evidence.fence == Fence(identity, peer.id, shown.scopeEpoch) &&
                    it.evidence.conversation == conversation }
                if (reply?.quote != shown.reply || reply != null && !replySelectionCurrent(reply, conversation))
                    throw WorkspaceException("workspace.reply_changed")
                val selectedFiles = draftFiles
                if (draftImages.isNotEmpty()) {
                    accepted = submitImages(identity, peer, conversation, body, author, reply?.quote?.messageId)
                    if (!accepted) throw WorkspaceException(notice ?: "workspace.media_publication_pending")
                    return@runCatching
                }
                if (reply != null) {
                    accepted = submitQuoted(identity, peer, conversation, body, author, selectedFiles, reply.quote.messageId)
                    if (!accepted) throw WorkspaceException(notice ?: "workspace.reply_publication_pending")
                    return@runCatching
                }
                if (store.pending(identity.partition).any { row -> row.peerId == peer.id && row.deviceId == peer.deviceId &&
                    row.workspaceId == peer.workspaceId && row.conversationId == conversation && row.replyToMessageId != null &&
                    row.state == WorkspacePublication.PUBLICATION_UNCERTAIN && row.content == null &&
                    (selectedFiles != null && row.files == selectedFiles || selectedFiles == null && row.files == null && row.body == body) })
                    throw WorkspaceException("workspace.reply_publication_pending")
                val row = store.enqueue(identity.partition, peer, conversation, body,
                    author, WorkspaceStore.draftScope(peer, conversation), System.currentTimeMillis(), files = selectedFiles,
                    beforePersist = { candidate -> RemoteMediaPayloadCache.sending(payloadPort(identity), candidate.files, candidate.mediaSources, candidate.mutationId,
                        RemoteMediaPayloadCache.scope("personal", peer.workspaceId, conversation), "personal:${identity.partition}", candidate.requestFingerprint) })
                accepted = true; draft = ""; draftFiles = null; notice = null; markActive(); publish()
                // This call originates only in a human tap, never from pulse/reconnect/lifecycle.
                if (!attempt(row) && store.discardOfflineRejection(identity.partition, row.mutationId)) {
                    RemoteMediaPayloadCache.restoreFiles(payloadPort(identity), selectedFiles, row.mutationId, RemoteMediaPayloadCache.scope("personal", peer.workspaceId, conversation))
                    accepted = false; draft = body; draftFiles = selectedFiles; flushDraft(identity)
                    throw WorkspaceException(notice ?: "conversation.target_offline")
                }
            }.exceptionOrNull()?.let(::errorCode)
            if (auth == identity) runCatching { recoverPayloadCache(identity) }
            if (auth == identity) { if (error != null) notice = error; publish() }
            main.post { complete(accepted, error) }
        }
    }

    fun addFiles(files: WorkspaceFiles, expectedScope: String) = worker.execute {
        val identity = auth ?: return@execute
        val shown = snapshot()
        if (expectedScope != fileScope(shown) || draftImages.isNotEmpty()) {
            if (expectedScope.substringBefore('\u0000') == identity.partition) files.attachments.forEach { RemoteMediaPayloadCache.removeDraft(payloadPort(identity), it.getJSONObject("file_ref").getString("file_id")) }
            return@execute
        }
        runCatching {
            val combined = WorkspaceFiles.from(JSONArray(draftFiles?.attachments.orEmpty() + files.attachments))
            RemoteMediaPayloadCache.draft(payloadPort(identity), files, mediaScope(shown) ?: error("workspace.scope_changed"))
            draftFiles = combined
            flushDraft(identity)
        }.onFailure { notice = "workspace.file_count_limit" }
        publish()
    }
    fun removeFile(fileId: String) = worker.execute {
        val identity = auth ?: return@execute
        val removed = draftFiles?.attachments.orEmpty().any { it.getJSONObject("file_ref").opt("file_id") == fileId }
        val remaining = draftFiles?.attachments.orEmpty().filterNot { it.getJSONObject("file_ref").opt("file_id") == fileId }
        draftFiles = remaining.takeIf { it.isNotEmpty() }?.let { WorkspaceFiles.from(JSONArray(it)) }
        flushDraft(identity); publish()
        if (removed) RemoteMediaPayloadCache.removeDraft(payloadPort(identity), fileId)
    }
    fun fileScope(value: WorkspaceSnapshot = snapshot()): String? = value.outgoingFileScope.takeIf { value.draftImages.isEmpty() }

    fun outgoingImageScope(value: WorkspaceSnapshot = snapshot()): String? {
        val identity = auth?.takeIf { it.partition == value.identity } ?: return null
        return value.outgoingFileScope?.takeIf { value.online && value.draftFiles == null }?.let {
            "$it\u0000${identity.generation}\u0000$imageDraftRevision"
        }
    }

    fun prepareImagePicker(complete: (String) -> Unit) {
        val shown = snapshot(); val identity = auth ?: return
        val peer = shown.peers.find { it.id == shown.selectedPeerId } ?: return
        val conversation = shown.selectedConversationId ?: return
        if (!shown.canSend || shown.draftFiles != null) return
        worker.execute {
            val ticket = fence()?.takeIf { it.auth == identity && it.peerId == peer.id && it.epoch == shown.scopeEpoch }
                ?: return@execute
            if (selectedConversation != conversation || draftFiles != null || busy) return@execute
            try {
                val link = connect(ticket, peer)
                if (!accepts(ticket) || !presence.online(SystemClock.elapsedRealtime()) || !link.contentSupported(peer.json()))
                    throw WorkspaceException("workspace.media_publication_unsupported")
                if (accepts(ticket) && selectedConversation == conversation) {
                    publish()
                    val expected = outgoingImageScope() ?: return@execute
                    main.post { if (outgoingImageScope() == expected) complete(expected) }
                }
            } catch (failure: Exception) {
                if (accepts(ticket)) { notice = errorCode(failure); publish() }
            } finally { transport?.releaseSocket() }
        }
    }

    fun addImages(images: List<WorkspacePreparedMedia>, expected: String, offset: Int) = worker.execute {
        val identity = auth ?: return@execute
        val port = payloadPort(identity)
        val shown = snapshot()
        val peer = shown.peers.find { it.id == shown.selectedPeerId }
        val conversation = selectedConversation
        val old = draftImages
        runCatching {
            if (outgoingImageScope(shown) != expected || epoch != shown.scopeEpoch || peer == null || conversation == null ||
                shown.selectedConversationId != conversation || draftFiles != null) throw WorkspaceException("workspace.scope_changed")
            if (images.isEmpty() || images.any { it.isSticker } || old.size + images.size > 4 ||
                (old.map { it.media.mediaId } + images.map { it.mediaId }).distinct().size != old.size + images.size)
                throw WorkspaceException("workspace.image_count_limit")
            val cacheScope = RemoteMediaPayloadCache.scope("personal", peer.workspaceId, conversation)
            val position = WorkspaceHumanContent.safeOffset(draft, offset)
            val updated = (old + images.map { WorkspacePositionedMedia(position, it) }).sortedBy { it.offset }
            images.forEach { RemoteMediaPayloadCache.retainImageDraft(port, it, cacheScope) }
            store.imageDraft(identity.partition, WorkspaceStore.draftScope(peer, conversation), draft, updated)
            draftImages = updated; imageDraftRevision++; notice = null
        }.onFailure {
            if (expected.substringBefore('\u0000') == identity.partition) images.filterNot { image ->
                old.any { it.media.mediaId == image.mediaId }
            }.forEach { image -> runCatching { RemoteMediaPayloadCache.releaseImageDraft(port, image.mediaId) } }
            if (expected.substringBeforeLast('\u0000') == outgoingImageScope()?.substringBeforeLast('\u0000')) notice = errorCode(it)
        }
        publish()
    }

    fun removeImage(id: String) = worker.execute {
        val identity = auth ?: return@execute
        val peer = preferences.peers.find { it.id == preferences.selected } ?: return@execute
        val conversation = selectedConversation ?: return@execute
        if (draftImages.none { it.media.mediaId == id }) return@execute
        val updated = draftImages.filterNot { it.media.mediaId == id }
        runCatching {
            store.imageDraft(identity.partition, WorkspaceStore.draftScope(peer, conversation), draft, updated)
            draftImages = updated; imageDraftRevision++
            RemoteMediaPayloadCache.releaseImageDraft(payloadPort(identity), id)
        }.onFailure { notice = errorCode(it) }
        publish()
    }

    private fun submitImages(identity: WorkspaceAuth, peer: WorkspacePeer, conversation: String, body: String,
        author: WorkspaceAuthor, reply: String?): Boolean {
        check(draft == body && draftFiles == null) { "workspace.scope_changed" }
        val ordered = WorkspaceHumanContent.buildOrdered(body, draftImages)
        val sources = draftImages.map { it.media }
        val pending = store.pending(identity.partition).filter { it.peerId == peer.id && it.deviceId == peer.deviceId &&
            it.workspaceId == peer.workspaceId && it.conversationId == conversation && it.state != WorkspacePublication.CONFIRMED }
        val same = pending.singleOrNull { it.content == ordered && it.replyToMessageId == reply }
        if (pending.any { row -> row != same && row.mediaSources.any { it in sources } })
            throw WorkspaceException("workspace.media_publication_pending")
        val row = same ?: store.enqueue(identity.partition, peer, conversation, body, author, WorkspaceStore.draftScope(peer, conversation),
            System.currentTimeMillis(), media = sources, orderedContent = ordered, replyToMessageId = reply,
            beforePersist = { candidate -> RemoteMediaPayloadCache.sending(payloadPort(identity), null, candidate.mediaSources,
                candidate.mutationId, RemoteMediaPayloadCache.scope("personal", peer.workspaceId, conversation),
                "personal:${identity.partition}", requireNotNull(candidate.requestFingerprint)) })
        markActive(); notice = null
        if (attempt(row)) return true
        if (store.discardUnstartedImage(row)) runCatching { recoverPayloadCache(identity) }
        return false
    }

    private fun currentReplyEvidence(conversation: String, link: WorkspaceTransport? = transport): ReplyEvidence? =
        replyEvidence?.takeIf {
            it.conversation == conversation && link === it.transport && accepts(it.fence) &&
                link?.presentationSession() == it.session && presence.online(SystemClock.elapsedRealtime())
        }

    private fun replyAvailable(id: String, conversation: String, link: WorkspaceTransport? = transport): Boolean =
        id in currentReplyEvidence(conversation, link)?.ids.orEmpty()

    private fun replySelectionCurrent(selection: ReplySelection, conversation: String): Boolean {
        val proof = currentReplyEvidence(conversation) ?: return false
        val selected = selection.evidence
        return proof.fence == selected.fence && proof.transport === selected.transport &&
            proof.session == selected.session && selection.quote.messageId in proof.ids
    }

    fun selectReply(id: String, shown: WorkspaceSnapshot) = worker.execute {
        val conversation = shown.selectedConversationId ?: return@execute
        if (selectedConversation != conversation || shown.scopeEpoch != epoch || shown.selectedPeerId != preferences.selected || !shown.canSend)
            return@execute
        val proof = currentReplyEvidence(conversation)
        val target = if (id in proof?.ids.orEmpty()) histories[conversation]?.messages?.singleOrNull { it.id == id } else null
        if (proof == null || target == null) { notice = "workspace.reply_unsupported"; publish(); return@execute }
        replySelection = ReplySelection(proof, target.replyQuote())
        notice = null; publish()
    }

    fun cancelReply(shown: WorkspaceSnapshot) = worker.execute {
        val selected = replySelection ?: return@execute
        if (shown.selectedConversationId == selected.evidence.conversation && shown.scopeEpoch == epoch && shown.reply == selected.quote) {
            replySelection = null; publish()
        }
    }

    private fun submitQuoted(identity: WorkspaceAuth, peer: WorkspacePeer, conversation: String, body: String,
        author: WorkspaceAuthor, files: WorkspaceFiles?, reply: String): Boolean {
        val projected = files?.legacyBody(body) ?: body
        val pending = store.pending(identity.partition).filter { row ->
            row.peerId == peer.id && row.deviceId == peer.deviceId && row.workspaceId == peer.workspaceId &&
                row.conversationId == conversation && row.content == null && row.state != WorkspacePublication.CONFIRMED
        }
        val same = pending.singleOrNull { it.replyToMessageId == reply && it.files == files && it.body == projected }
        if (pending.any { it != same && it.state == WorkspacePublication.PUBLICATION_UNCERTAIN &&
            (files != null && it.files == files || files == null && it.files == null && it.body == projected) })
            throw WorkspaceException("workspace.reply_publication_pending")
        val row = same ?: store.enqueue(identity.partition, peer, conversation, body, author, WorkspaceStore.draftScope(peer, conversation),
            System.currentTimeMillis(), files = files, replyToMessageId = reply,
            beforePersist = files?.let { { candidate -> RemoteMediaPayloadCache.sending(payloadPort(identity), candidate.files,
                candidate.mediaSources, candidate.mutationId, RemoteMediaPayloadCache.scope("personal", peer.workspaceId, conversation),
                "personal:${identity.partition}", requireNotNull(candidate.requestFingerprint)) } })
        markActive(); notice = null
        if (attempt(row)) return true
        if (files != null && store.discardOfflineRejection(identity.partition, row.mutationId))
            runCatching { recoverPayloadCache(identity) }
        return false
    }

    fun sendSticker(prepared: WorkspacePreparedMedia, complete: (Boolean, String?) -> Unit = { _, _ -> }) {
        val shown = snapshot(); val identity = auth
        val peer = shown.peers.find { it.id == shown.selectedPeerId }
        val conversation = shown.selectedConversationId
        if (identity == null || peer == null || conversation == null || !shown.canSend) {
            main.post { complete(false, "workspace.conversation_unavailable") }; return
        }
        val scopeEpoch = shown.scopeEpoch
        worker.execute {
            var confirmed = false
            val error = runCatching {
                check(auth == identity && epoch == scopeEpoch && preferences.selected == peer.id && selectedConversation == conversation && selectedSession?.send != false)
                val profile = runtimePort?.invoke("human_profile", JSONObject().put("client_version", WorkspaceOriginProtocol.CLIENT_VERSION))
                    ?: error("workspace.identity_unavailable")
                check(auth == identity && epoch == scopeEpoch && preferences.selected == peer.id && selectedConversation == conversation && selectedSession?.send != false)
                val author = WorkspaceAuthor.from(profile)
                val content = WorkspaceHumanContent.build("", listOf(prepared))
                val reply = shown.reply?.messageId
                if (reply != null && replySelection?.let { it.quote == shown.reply &&
                        replySelectionCurrent(it, conversation) } != true)
                    throw WorkspaceException("workspace.reply_changed")
                val row = store.pending(identity.partition).lastOrNull {
                    it.peerId == peer.id && it.deviceId == peer.deviceId && it.workspaceId == peer.workspaceId &&
                        it.conversationId == conversation && it.content == content && it.replyToMessageId == reply && it.state != WorkspacePublication.CONFIRMED
                } ?: store.enqueue(identity.partition, peer, conversation, "", author,
                    WorkspaceStore.draftScope(peer, conversation), System.currentTimeMillis(), listOf(prepared),
                    replyToMessageId = reply,
                    beforePersist = { candidate -> RemoteMediaPayloadCache.sending(payloadPort(identity), candidate.files, candidate.mediaSources, candidate.mutationId,
                        RemoteMediaPayloadCache.scope("personal", peer.workspaceId, conversation), "personal:${identity.partition}", requireNotNull(candidate.requestFingerprint)) })
                notice = null; markActive(); publish()
                confirmed = attempt(row)
                if (!confirmed && store.discardOfflineRejection(identity.partition, row.mutationId)) {
                    row.mediaSources.forEach { RemoteMediaPayloadCache.command(payloadPort(identity), "release", "lease" to "send:${row.mutationId}:${it.mediaId}") }
                    throw WorkspaceException(notice ?: "conversation.target_offline")
                }
            }.exceptionOrNull()?.let(::errorCode)
            if (auth == identity) runCatching { recoverPayloadCache(identity) }
            if (auth == identity) { if (error != null) notice = error; publish() }
            main.post { complete(confirmed, error) }
        }
    }

    fun retry(mutationId: String) = worker.execute {
        val identity = auth ?: return@execute
        val row = runCatching { store.pending(identity.partition).single { it.mutationId == mutationId } }.getOrNull()
            ?: return@execute
        if (row.peerId != preferences.selected || row.peerId != intentPeer ||
            row.state in setOf(WorkspacePublication.CONFIRMED, WorkspacePublication.ATTEMPTING)) return@execute
        markActive()
        if (row.state == WorkspacePublication.PUBLICATION_UNCERTAIN) resolveOriginal(row)
        else attempt(row)
        publish()
    }

    private fun resolveOriginal(row: WorkspacePending) {
        val ticket = fence()?.takeIf { it.auth.partition == row.identity && it.peerId == row.peerId } ?: return
        val peer = preferences.peers.singleOrNull { it.id == row.peerId && it.deviceId == row.deviceId && it.workspaceId == row.workspaceId } ?: return
        busy = true; publish()
        try {
            val link = connect(ticket, peer)
            check(accepts(ticket))
            val receipt = link.call(peer.json(), receiptOperation(row), row.receiptRequest())
            notice = if (receiptStatus(receipt, row, ticket, link, peer)) null else "workspace.receipt_unavailable"
        } catch (failure: Exception) { recordFailure(ticket, errorCode(failure)) }
        finally { transport?.releaseSocket(); busy = false; schedule() }
    }

    fun reconcileGroup(mutationId: String) = worker.execute {
        val identity = auth ?: return@execute
        val row = runCatching { store.groupPending(identity.partition).single { it.mutationId == mutationId } }.getOrNull()
            ?: return@execute
        if (row.peerId != preferences.selected || row.peerId != intentPeer ||
            row.state in setOf(WorkspacePublication.CONFIRMED, WorkspacePublication.ATTEMPTING)) return@execute
        markActive(); reconcileGroupReceipt(row); publish()
    }

    fun readScopeStatus(complete: (JSONObject?, String?) -> Unit) = readGroupPage("scope_status", JSONObject(), complete)

    fun readParticipants(cursor: String?, complete: (JSONObject?, String?) -> Unit) = readGroupPage("participants",
        JSONObject().put("cursor", cursor ?: JSONObject.NULL).put("limit", PAGE_SIZE), complete)

    fun readGroupMembers(conversationId: String, cursor: String?, complete: (JSONObject?, String?) -> Unit) = readGroupPage("group_members",
        JSONObject().put("conversation_id", conversationId).put("cursor", cursor ?: JSONObject.NULL).put("limit", PAGE_SIZE), complete)

    private fun readGroupPage(operation: String, payload: JSONObject, complete: (JSONObject?, String?) -> Unit) {
        val shown = snapshot(); val identity = auth
        val peer = shown.peers.find { it.id == shown.selectedPeerId }
        if (identity == null || peer == null || shown.receivePeerId != peer.id) {
            main.post { complete(null, "workspace.conversation_unavailable") }; return
        }
        worker.execute {
            val ticket = fence()
            busy = true; publish()
            val result = runCatching {
                check(ticket != null && ticket.auth == identity && ticket.peerId == peer.id && preferences.selected == peer.id) { "workspace.scope_changed" }
                val link = connect(ticket, peer)
                link.call(peer.json(), operation, payload).also { check(accepts(ticket)) }
            }
            result.exceptionOrNull()?.let { if (ticket != null) recordFailure(ticket, errorCode(it)) }
            transport?.releaseSocket(); busy = false; publish(); schedule()
            main.post {
                if (ticket != null && accepts(ticket) && preferences.selected == peer.id)
                    complete(result.getOrNull(), result.exceptionOrNull()?.let(::errorCode))
                else complete(null, "workspace.scope_changed")
            }
        }
    }

    fun refresh() {
        val ticket = fence()
        worker.execute {
            if (ticket != null && !accepts(ticket)) return@execute
            nextRosterObservation = 0L
            selectedConversation?.let { conversation -> histories[conversation]?.let { histories[conversation] = it.copy(browsingOlder = false) } }
            ticket?.let { current ->
                preferences.peers.find { it.id == current.peerId }?.let { peer ->
                    connectionRetries.rearm(WorkspaceActivationAttempts.Source.from(current.auth, peer))
                    activationAttempts.rearm(WorkspaceActivationAttempts.Source.from(current.auth, peer))
                }
            }
            markActive()
            pulse()
        }
    }
    fun loadMoreHistory() = worker.execute { readBatch(historyMore = true) }
    fun loadMoreContacts() = worker.execute { readBatch(directoryMore = true) }
    fun loadMoreGroups() = worker.execute { readBatch(groupsMore = true) }

    /** System JobService entry. No automatic human publication exists in this path. */
    fun pulse(complete: (() -> Unit)? = null) {
        val turn = synchronized(gate) {
            if (!pulses.beginBatch()) { complete?.let { main.post(it) }; return }
            val lease = complete?.let(::MaintenanceLease)
            if (lease != null) maintenanceLease = lease
            PulseTurn(foreground, backgroundPulseEpoch, SystemClock.elapsedRealtime() + WorkspaceAppearancePublisher.WORK_BUDGET_MS, lease)
        }
        dispatchPulse(turn)
    }

    fun requestOutboundDrain(sourceWorkspaceId: String, authSession: String, generation: Long) {
        val ticket = fence() ?: return
        if (!foreground || ticket.auth.session != authSession || ticket.auth.generation != generation) return
        val peer = snapshot().peers.find { it.id == ticket.peerId } ?: return
        if (peer.workspaceId != sourceWorkspaceId) return
        val start = synchronized(gate) { pulses.requestOutput(ticket) }
        if (start) dispatchPulse(PulseTurn(true, backgroundPulseEpoch,
            SystemClock.elapsedRealtime() + WorkspaceAppearancePublisher.WORK_BUDGET_MS), outputFence = ticket)
    }

    private fun dispatchPulse(turn: PulseTurn, outputFence: Fence? = null, appearanceOnly: AppearanceBurst? = null) {
        worker.execute {
            try {
                if (!turnCurrent(turn)) return@execute
                if (appearanceOnly != null) continueAppearance(appearanceOnly)
                else if (outputFence != null) {
                    if (foreground && accepts(outputFence)) readBatch(expectedOutput = outputFence, turn = turn)
                } else readBatch(turn = turn)
            } finally {
                finishPulse(turn)
            }
        }
    }

    private fun turnCurrent(turn: PulseTurn): Boolean = turn.lease?.let { !it.cancelled && !it.finished } != false &&
        (turn.startedForeground || turn.backgroundToken == backgroundPulseEpoch)

    private fun finishPulse(turn: PulseTurn) {
        var output: Fence? = null
        var nextTurn: PulseTurn? = null
        var continuation: AppearanceBurst? = null
        var complete: (() -> Unit)? = null
        synchronized(gate) {
            output = pulses.finishBatch()
            if (output != null && (!foreground || !accepts(output!!))) { pulses.finishBatch(); output = null }
            val dirty = appearanceDirty?.takeIf { accepts(it.ticket) && it.source.current() }
            if (dirty == null) appearanceDirty = null
            var burst = appearanceBurst?.takeIf { accepts(it.ticket) && it.source.current() && turnCurrent(it.turn) &&
                SystemClock.elapsedRealtime() + WorkspaceProtocol.IO_TIMEOUT_MS <= it.turn.deadline }
            if (dirty != null && burst != null && (dirty.ticket != burst.ticket || dirty.source.key != burst.source.key)) burst = null
            appearanceBurst = burst
            if (output != null) {
                nextTurn = if (turnCurrent(turn)) turn else PulseTurn(foreground, backgroundPulseEpoch,
                    SystemClock.elapsedRealtime() + WorkspaceAppearancePublisher.WORK_BUDGET_MS)
            } else {
                if (burst != null) { continuation = burst; nextTurn = burst.turn }
                else if (dirty != null && turnCurrent(turn) && (foreground || turn.lease != null)) {
                    appearanceDirty = null
                    nextTurn = turn.copy(deadline = SystemClock.elapsedRealtime() + WorkspaceAppearancePublisher.WORK_BUDGET_MS)
                    appearanceBurst = AppearanceBurst(dirty.ticket, dirty.source, nextTurn!!)
                }
                if (nextTurn != null) check(pulses.beginBatch())
            }
            val lease = turn.lease
            if (lease != null && nextTurn?.lease !== lease && !lease.finished) {
                lease.finished = true
                if (maintenanceLease === lease) maintenanceLease = null
                complete = lease.complete
            }
        }
        val next = nextTurn
        if (next == null) schedule() else dispatchPulse(next, output, continuation)
        complete?.let { main.post(it) }
    }

    /** OS cancellation withdraws only a background batch, never receive intent, a Run or manual queued messages. */
    fun cancelBackgroundBatch() {
        val cancelled = synchronized(gate) {
            val lease = maintenanceLease
            if (lease == null && foreground) return
            lease?.cancelled = true
            pulses.discardOutput()
            backgroundPulseEpoch++
            if (!backgroundBatch) false else {
                epoch++; backgroundBatch = false; transport?.close(); transport = null; true
            }
        }
        if (cancelled) worker.execute {
            val ticket = fence()
            presence.refence(ticket?.let(::scope), epoch)
            if (ticket != null) scheduleExpiry(ticket, handshakeSerial)
            publish(); schedule()
        }
    }

    private fun attempt(original: WorkspacePending): Boolean {
        val identity = auth ?: return false
        val ticket = fence() ?: return false
        if (ticket.peerId != original.peerId || identity.partition != original.identity) return false
        val peer = preferences.peers.find { it.id == ticket.peerId } ?: return false
        if (peer.deviceId != original.deviceId || peer.workspaceId != original.workspaceId) return false
        backgroundBatch = false
        var attemptedPublish = false
        val previous = original.state
        busy = true; publish()
        try {
            if (original.requestFingerprint != null) {
                RemoteMediaPayloadCache.sending(payloadPort(identity), original.files, original.mediaSources, original.mutationId,
                    RemoteMediaPayloadCache.scope("personal", peer.workspaceId, original.conversationId), "personal:${identity.partition}", original.requestFingerprint)
                RemoteMediaPayloadCache.advance(payloadPort(identity), original.files, original.mediaSources, original.mutationId, "durable")
            }
            val link = connect(ticket, peer)
            check(accepts(ticket) && presence.online(SystemClock.elapsedRealtime()))
            if (original.content != null && !link.contentSupported(peer.json())) throw WorkspaceException("workspace.media_publication_unsupported")
            if (original.files != null && !link.filesSupported(peer.json())) throw WorkspaceException("workspace.file_publication_unsupported")
            val receipt = link.call(peer.json(), receiptOperation(original), original.receiptRequest())
            if (receiptStatus(receipt, original, ticket, link, peer)) return true
            if (WorkspaceManualPublication.decision(original, receipt, explicitTap = true,
                    verifiedOnline = accepts(ticket) && presence.online(SystemClock.elapsedRealtime())) != WorkspaceReceiptDecision.PUBLISH_SAME_ID) {
                store.transition(identity.partition, original.mutationId, WorkspacePublication.PUBLICATION_UNCERTAIN)
                return false
            }
            check(accepts(ticket) && presence.online(SystemClock.elapsedRealtime()))
            if (original.replyToMessageId != null && !replyAvailable(original.replyToMessageId, original.conversationId, link))
                throw WorkspaceException("workspace.reply_changed")
            if (original.content != null) {
                store.payloadPhase(identity.partition, original.mutationId, requireNotNull(original.requestFingerprint), RemoteMediaPayloadCache.UPLOADING)
                RemoteMediaPayloadCache.advance(payloadPort(identity), original.files, original.mediaSources, original.mutationId, "effect_started")
                WorkspaceMediaTransfer.uploadHuman(link, peer.json(), runtimePort ?: error("workspace.runtime_unavailable"), original)
                store.payloadPhase(identity.partition, original.mutationId, requireNotNull(original.requestFingerprint), RemoteMediaPayloadCache.UPLOADED)
                RemoteMediaPayloadCache.advance(payloadPort(identity), original.files, original.mediaSources, original.mutationId, "effect_complete")
                check(accepts(ticket) && presence.online(SystemClock.elapsedRealtime()))
            }
            if (original.files != null) {
                link.call(peer.json(), "file_prepare_v1", JSONObject().put("conversation_id", original.conversationId))
                store.payloadPhase(identity.partition, original.mutationId, requireNotNull(original.requestFingerprint), RemoteMediaPayloadCache.UPLOADING)
                RemoteMediaPayloadCache.advance(payloadPort(identity), original.files, original.mediaSources, original.mutationId, "effect_started")
                WorkspaceMediaTransfer.uploadFiles(link, peer.json(), runtimePort ?: error("workspace.runtime_unavailable"), original)
                store.payloadPhase(identity.partition, original.mutationId, requireNotNull(original.requestFingerprint), RemoteMediaPayloadCache.UPLOADED)
                RemoteMediaPayloadCache.advance(payloadPort(identity), original.files, original.mediaSources, original.mutationId, "effect_complete")
                check(accepts(ticket) && presence.online(SystemClock.elapsedRealtime()))
            }
            if (original.replyToMessageId != null && !replyAvailable(original.replyToMessageId, original.conversationId, link))
                throw WorkspaceException("workspace.reply_changed")
            store.transition(identity.partition, original.mutationId, WorkspacePublication.ATTEMPTING)
            attemptedPublish = true; publish()
            val result = link.call(peer.json(), when { original.files != null -> "file_publish_v1"; original.content != null -> "content_publish_v1"; else -> "publish" }, original.publishRequest())
            if (!receiptStatus(result, original, ticket, link, peer))
                store.transition(identity.partition, original.mutationId, WorkspacePublication.PUBLICATION_UNCERTAIN)
            else return true
        } catch (failure: Exception) {
            val code = errorCode(failure)
            val unknown = attemptedPublish && (failure !is WorkspaceException || failure.outcomeUnknown)
            runCatching { store.transition(original.identity, original.mutationId,
                if (unknown || previous == WorkspacePublication.PUBLICATION_UNCERTAIN || !accepts(ticket))
                    WorkspacePublication.PUBLICATION_UNCERTAIN else WorkspacePublication.PENDING_MANUAL, error = code) }
            recordFailure(ticket, code)
        } finally {
            transport?.releaseSocket(); busy = false; publish(); schedule()
        }
        return false
    }

    private fun receiptStatus(result: JSONObject, row: WorkspacePending, ticket: Fence, link: WorkspaceTransport,
        peer: WorkspacePeer): Boolean {
        if (WorkspaceManualPublication.decision(row, result, explicitTap = false, verifiedOnline = false) !=
            WorkspaceReceiptDecision.CONFIRMED) return false
        val message = if (row.files != null) WorkspaceMessage.fromFiles(result)
            else if (row.content == null) WorkspaceMessage.from(result.getJSONObject("message"))
            else WorkspaceMessage.fromContent(result.getJSONObject("message"))
        check(accepts(ticket))
        store.transition(row.identity, row.mutationId, WorkspacePublication.CONFIRMED, message)
        if ((row.mediaSources.any { !it.isSticker } || row.replyToMessageId != null) && selectedConversation == row.conversationId &&
            preferences.selected == row.peerId && preferences.peers.any { it.id == row.peerId && it.deviceId == row.deviceId && it.workspaceId == row.workspaceId }) {
            restoreDraft(ticket.auth); imageDraftRevision++
            if (row.replyToMessageId != null && replySelection?.quote?.messageId == row.replyToMessageId) replySelection = null
        }
        runCatching { recoverPayloadCache(ticket.auth) }
        // Display-cache maintenance cannot undo an exact, already committed publication receipt.
        runCatching {
            if (!addMessages(row.conversationId, listOf(message), ticket.auth, peer)) readHistory(link, peer, ticket, more = false,
                cacheOnly = selectedConversation != row.conversationId || histories[row.conversationId]?.browsingOlder == true,
                conversationId = row.conversationId)
        }.onFailure { notice = errorCode(it) }
        return true
    }
    private fun receiptOperation(row: WorkspacePending) = when {
        row.files != null -> "file_receipt_v1"
        row.content != null -> "content_receipt_v1"
        else -> "receipt"
    }

    /** Historical evidence is reconciled read-only, including after an explicit user query. */
    private fun reconcileGroupReceipt(original: WorkspaceGroupPending) {
        val identity = auth ?: return
        val ticket = fence() ?: return
        if (ticket.peerId != original.peerId || identity.partition != original.identity) return
        val peer = preferences.peers.find { it.id == ticket.peerId } ?: return
        if (peer.deviceId != original.deviceId || peer.workspaceId != original.workspaceId) return
        backgroundBatch = false
        busy = true; publish()
        try {
            val link = connect(ticket, peer)
            check(accepts(ticket) && localParticipant == original.creator && presence.online(SystemClock.elapsedRealtime()))
            val receipt = link.call(peer.json(), "group_receipt", original.receiptRequest())
            if (!groupReceiptStatus(receipt, original, ticket)) {
                store.transitionGroup(identity.partition, original.mutationId, WorkspacePublication.PUBLICATION_UNCERTAIN)
            }
        } catch (failure: Exception) {
            val code = errorCode(failure)
            runCatching { store.transitionGroup(original.identity, original.mutationId,
                original.state, error = code) }
            recordFailure(ticket, code)
        } finally {
            transport?.releaseSocket(); busy = false; publish(); schedule()
        }
    }

    private fun groupReceiptStatus(result: JSONObject, row: WorkspaceGroupPending, ticket: Fence): Boolean {
        val receipt = WorkspaceGroupReceipt.from(result)
        if (WorkspaceManualGroupMutation.decision(row, receipt, explicitTap = false, verifiedOnline = false) !=
            WorkspaceReceiptDecision.CONFIRMED) return false
        check(accepts(ticket) && localParticipant == row.creator)
        store.transitionGroup(row.identity, row.mutationId, WorkspacePublication.CONFIRMED, receipt)
        when (receipt) {
            // A durable create receipt is historical evidence, not proof that the group is still active.
            is WorkspaceGroupReceipt.Created -> Unit
            is WorkspaceGroupReceipt.Dissolved -> {
                groups = groups.filterNot { it.conversationId == receipt.conversationId }
                if (selectedConversation == receipt.conversationId) {
                    flushDraft(ticket.auth); selectedConversation = contacts.find { it.public }?.conversationId; restoreDraft(ticket.auth)
                }
            }
            is WorkspaceGroupReceipt.NotFound -> return false
        }
        preferences.peers.find { it.id == row.peerId }?.let { saveDirectory(ticket.auth, it) }
        return true
    }

    private fun readBatch(historyMore: Boolean = false, directoryMore: Boolean = false, groupsMore: Boolean = false,
                          expectedOutput: Fence? = null, turn: PulseTurn? = null) {
        val ticket = fence() ?: return
        if (expectedOutput != null && ticket != expectedOutput) return
        val peer = preferences.peers.find { it.id == ticket.peerId } ?: return
        runCatching { recoverPayloadCache(ticket.auth) }
        val blocked = connectionRetries.blocked(WorkspaceActivationAttempts.Source.from(ticket.auth, peer), SystemClock.elapsedRealtime())
        if (blocked != null) { notice = blocked; publish(); return }
        backgroundBatch = !foreground || turn?.lease != null
        busy = true; publish()
        try {
            val link = connect(ticket, peer)
            val source = WorkspaceActivationAttempts.Source.from(ticket.auth, peer)
            if (activationAttempts.settlementOnly(source, requestedClientVersion, link.clientVersion)) {
                notice = activationAttempts.pendingError(source) ?: "workspace.activation_pending"
                settleAccepted(link, peer, ticket, workspaceString(connectedSession ?: error("workspace.session_required"),
                    "session_handle", 512))
                return
            }
            notice = null
            if (link.clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION && expectedOutput == null &&
                !historyMore && !directoryMore && !groupsMore) {
                val handle = workspaceString(connectedSession ?: error("workspace.session_required"), "session_handle", 512)
                try { link.call(peer.json(), WorkspaceOriginProtocol.KEEPALIVE_OPERATION, JSONObject()) }
                catch (failure: Exception) { recordFailure(ticket, errorCode(failure)) }
                if (!accepts(ticket) || !link.holdsSession(handle)) return
            }
            if (accepts(ticket) && !drainRuntime(link, peer, ticket)) return
            if (turn != null && expectedOutput == null && !historyMore && !directoryMore && !groupsMore &&
                !publishAppearance(link, peer, ticket, turn)) return
            if (foreground && preferences.selected == peer.id) {
                if (!historyMore && !groupsMore) readDirectory(link, peer, ticket, directoryMore)
                if (!historyMore && !directoryMore) readGroups(link, peer, ticket, groupsMore)
                if (!directoryMore && !groupsMore) readHistory(link, peer, ticket, historyMore)
            }
            // Reconciliation is read-only. not_found is never turned into an automatic publish.
            val uncertain = store.pending(ticket.auth.partition).filter { it.peerId == peer.id &&
                it.state == WorkspacePublication.PUBLICATION_UNCERTAIN }
            val page = if (uncertain.isEmpty()) emptyList() else List(minOf(8, uncertain.size)) { uncertain[(receiptScanOffset + it) % uncertain.size] }
            if (uncertain.isNotEmpty()) receiptScanOffset = (receiptScanOffset + page.size) % uncertain.size
            page.forEach { row ->
                if (!accepts(ticket)) return@forEach
                val receipt = link.call(peer.json(), receiptOperation(row), row.receiptRequest())
                receiptStatus(receipt, row, ticket, link, peer)
            }
            // Unknown group writes share the journal and only query their source-bound receipt here.
            val uncertainGroups = store.groupPending(ticket.auth.partition).filter { it.peerId == peer.id &&
                it.deviceId == peer.deviceId && it.workspaceId == peer.workspaceId && it.state == WorkspacePublication.PUBLICATION_UNCERTAIN }
            val groupPage = if (uncertainGroups.isEmpty()) emptyList() else List(minOf(8, uncertainGroups.size)) {
                uncertainGroups[(groupReceiptScanOffset + it) % uncertainGroups.size]
            }
            if (uncertainGroups.isNotEmpty()) groupReceiptScanOffset = (groupReceiptScanOffset + groupPage.size) % uncertainGroups.size
            groupPage.forEach { row ->
                if (accepts(ticket) && row.deviceId == peer.deviceId && row.workspaceId == peer.workspaceId) {
                    val receipt = link.call(peer.json(), "group_receipt", row.receiptRequest())
                    groupReceiptStatus(receipt, row, ticket)
                }
            }
        } catch (failure: Exception) {
            recordFailure(ticket, errorCode(failure))
        } finally {
            transport?.releaseSocket(); backgroundBatch = false; busy = false; publish()
        }
    }

    /** Appearance is optional chat work, then continues as bounded FIFO-only turns. */
    private fun publishAppearance(link: WorkspaceTransport, peer: WorkspacePeer, ticket: Fence, turn: PulseTurn,
        continuing: AppearanceBurst? = null): Boolean {
        val port = appearancePort ?: return true
        val handle = workspaceString(connectedSession ?: error("workspace.session_required"), "session_handle", 512)
        val failure = runCatching {
            if (!turnCurrent(turn) || !accepts(ticket) || SystemClock.elapsedRealtime() + WorkspaceProtocol.IO_TIMEOUT_MS > turn.deadline) {
                appearanceBurst = null; return@runCatching
            }
            val dirty = appearanceDirty?.takeIf { it.ticket == ticket && it.source.current() }
            val existing = continuing ?: appearanceBurst?.takeIf { it.ticket == ticket && it.source.current() && it.turn == turn }
            val source = existing?.source ?: dirty?.source ?: port.selectedSource() ?: return@runCatching
            if (dirty != null && dirty.source.key == source.key) appearanceDirty = null
            val burst = existing ?: AppearanceBurst(ticket, source, turn)
            appearanceBurst = burst
            val result = WorkspaceAppearancePublisher.publish(link, peer.json(), port, deadline = turn.deadline,
                continuation = burst.cursor, selected = source) { accepts(ticket) && turnCurrent(turn) }
            appearanceBurst = when (result) {
                is WorkspaceAppearancePublisher.Result.Continue -> {
                    check(result.cursor.nativeGeneration == ticket.auth.generation) { "workspace.scope_changed" }
                    burst.also { it.cursor = result.cursor }
                }
                else -> null
            }
        }.exceptionOrNull()
        if (failure == null) return true
        appearanceBurst = null
        val code = errorCode(failure)
        MobileDiagnosticLog.recordWorkspaceFailure(JSONObject().put("phase","appearance.failed").put("error_code",code))
        if (code != "workspace.incompatible" || link.holdsSession(handle)) return true
        if (accepts(ticket)) {
            connectionRetries.failed(WorkspaceActivationAttempts.Source.from(ticket.auth, peer), code, SystemClock.elapsedRealtime())
            notice = code
        }
        return false
    }

    private fun continueAppearance(burst: AppearanceBurst) {
        val cursor = burst.cursor
        val peer = preferences.peers.find { it.id == burst.ticket.peerId }
        if (appearanceBurst !== burst || cursor == null || peer == null || !accepts(burst.ticket) ||
            !turnCurrent(burst.turn) || !burst.source.current() || !presence.online(SystemClock.elapsedRealtime()) ||
            transport?.holdsSession(cursor.sessionHandle) != true ||
            SystemClock.elapsedRealtime() + WorkspaceProtocol.IO_TIMEOUT_MS > burst.turn.deadline) {
            appearanceBurst = null; return
        }
        backgroundBatch = !foreground || burst.turn.lease != null
        busy = true; publish()
        try {
            val link = connect(burst.ticket, peer, allowUpgrade = false)
            if (!link.holdsSession(cursor.sessionHandle)) { appearanceBurst = null; return }
            publishAppearance(link, peer, burst.ticket, burst.turn, burst)
        } catch (failure: Exception) {
            appearanceBurst = null
            recordFailure(burst.ticket, errorCode(failure))
        } finally {
            transport?.releaseSocket(); backgroundBatch = false; busy = false; publish()
        }
    }

    private fun connect(ticket: Fence, peer: WorkspacePeer, allowUpgrade: Boolean = true): WorkspaceTransport {
        check(accepts(ticket))
        presence.refence(scope(ticket), ticket.epoch)
        val port = identityPort ?: error("workspace.identity_unavailable")
        val source = WorkspaceActivationAttempts.Source.from(ticket.auth, peer)
        connectionRetries.blocked(source, SystemClock.elapsedRealtime())?.let { throw WorkspaceException(it) }
        val transportVersion = activationAttempts.transportVersion(source, requestedClientVersion)
        var link = synchronized(gate) {
            check(accepts(ticket)) { "workspace.scope_changed" }
            transport ?: WorkspaceTransport(port, { accepts(ticket) }, ticket.auth.generation, transportVersion,appearancePort=appearancePort).also {
                it.observeFailures(MobileDiagnosticLog::recordWorkspaceFailure)
                transport = it
            }
        }
        var activating = false
        var activationSettlementAttempted = false
        var initialSessionHandle: String? = null
        try {
            // A cached session is not a new presence handshake. Only a planned batch
            // after lost/expired evidence requests a real fresh handshake.
            var connected = link.connect(peer.json(), preferences.mode.desiredTtlMillis,
                freshHandshake = !presence.online(SystemClock.elapsedRealtime()))
            initialSessionHandle = connected.opt("session_handle") as? String
            if (allowUpgrade && requestedClientVersion == WorkspaceOriginProtocol.CLIENT_VERSION &&
                link.clientVersion == WorkspaceProtocol.CLIENT_VERSION && activationAttempts.begin(source)) {
                activating = true
                val previous = link
                val runtime = runtimePort ?: error("workspace.runtime_unavailable")
                val permit = previous.prepareVersion3(peer.json(), runtime) { handle ->
                    activationSettlementAttempted = true
                    settleAccepted(previous, peer, ticket, handle)
                }
                check(accepts(ticket)) { "workspace.scope_changed" }
                previous.close()
                val upgraded = WorkspaceTransport(port, { accepts(ticket) }, ticket.auth.generation,
                    WorkspaceOriginProtocol.CLIENT_VERSION, activationPermit = permit,appearancePort=appearancePort)
                upgraded.observeFailures(MobileDiagnosticLog::recordWorkspaceFailure)
                synchronized(gate) {
                    check(accepts(ticket) && transport === previous) { "workspace.scope_changed" }
                    transport = upgraded
                }
                link = upgraded
                try { connected = upgraded.connect(peer.json(), preferences.mode.desiredTtlMillis) }
                catch (failure: Exception) {
                    upgraded.close()
                    synchronized(gate) { if (transport === upgraded) transport = null }
                    if (accepts(ticket)) resetPresence()
                    throw failure
                }
                publishedLocalProfileRevision = null
            }
            check(accepts(ticket))
            require(workspaceString(connected, "source_device_id", 256) == peer.deviceId &&
                workspaceString(connected, "source_workspace_id", 256) == peer.workspaceId)
            val serverHandshake = workspaceLong(connected, "handshake_sequence").also { require(it > 0) }
            val session = workspaceString(connected, "session_handle", 512)
            if (connectedSession?.optString("session_handle") != session) {
                clearRoster()
                val ttl = workspaceLong(connected, "accepted_online_ttl_ms")
                check(presence.accept(scope(ticket), ticket.epoch, serverHandshake, ttl, SystemClock.elapsedRealtime())) {
                    "workspace.presence_sequence_invalid"
                }
                handshakeSerial = serverHandshake
                scheduleExpiry(ticket, handshakeSerial)
            } else {
                check(serverHandshake == handshakeSerial) { "workspace.presence_sequence_invalid" }
            }
            connectedSession = connected
            localParticipant = nativeParticipant(ticket)
            check(accepts(ticket)) { "workspace.scope_changed" }
            connectionRetries.connected(source)
            activationAttempts.connected(source, link.clientVersion)
            publish()
            return link
        } catch (failure: Exception) {
            if (accepts(ticket)) connectionRetries.failed(source, errorCode(failure), SystemClock.elapsedRealtime())
            if (activating) {
                activationAttempts.failed(source, errorCode(failure))
                val originalHandle = initialSessionHandle
                if (!activationSettlementAttempted && accepts(ticket) && link.clientVersion == WorkspaceProtocol.CLIENT_VERSION &&
                    originalHandle != null && link.holdsSession(originalHandle)) {
                    activationSettlementAttempted = true
                    try { settleAccepted(link, peer, ticket, originalHandle) }
                    catch (settlementFailure: Exception) {
                        MobileDiagnosticLog.recordWorkspaceFailure(JSONObject().put("phase","activation.settlement_failed")
                            .put("error_code",errorCode(settlementFailure)))
                    }
                }
            }
            throw failure
        }
    }

    private var connectedSession: JSONObject? = null
    private fun settleAccepted(link: WorkspaceTransport, peer: WorkspacePeer, ticket: Fence, session: String) {
        val runtime = runtimePort ?: error("workspace.runtime_unavailable")
        WorkspaceRuntimeDrain(runtime, { operation, payload -> link.call(peer.json(), operation, payload) },
            { accepts(ticket) && link.holdsSession(session) }, { failure -> throw failure },
            { avatar -> WorkspaceAvatarCache.rasterBytes(avatar); Unit }, peer.deviceId, peer.workspaceId, link.clientVersion)
            .settleAccepted(session)
    }

    private fun drainRuntime(link: WorkspaceTransport, peer: WorkspacePeer, ticket: Fence): Boolean {
        val runtime = runtimePort ?: return true
        val session = workspaceString(connectedSession ?: return false, "session_handle", 512)
        val active = { accepts(ticket) && link.holdsSession(session) }
        if (!active()) return false
        publishedLocalProfileRevision = WorkspaceRuntimeDrain(runtime,
            { operation, payload -> link.call(peer.json(), operation, payload) },
            active, { failure -> recordFailure(ticket, errorCode(failure)) },
            { avatar -> WorkspaceAvatarCache.rasterBytes(avatar); Unit }, peer.deviceId, peer.workspaceId,
            workspaceString(connectedSession ?: return false, "client_version", 256),
            { issued -> link.captureIssuedSource(peer.json(), issued, withContent = true) },
            { handles -> link.releaseIssuedSources(handles) },
            { delivery -> link.captureAcceptedSource(peer.json(), delivery, withContent = true) },
            { observation -> if (active()) relayScopeStatus = observation },
            { claim -> WorkspaceMediaTransfer.upload(link, peer.json(), runtime, claim) },
            { captured -> WorkspaceMediaTransfer.hydrateIssuedContent(link, peer.json(), runtime, captured) },
            { if (active() && notice == null) notice = "workspace.ai_publication_unconfirmed" },
            acceptance = acceptanceReceipt)
            .run(session, publishedLocalProfileRevision)
        return active()
    }

    private fun readDirectory(link: WorkspaceTransport, peer: WorkspacePeer, ticket: Fence, more: Boolean) {
        if (more && directoryNext == null) return
        val result = link.call(peer.json(), "directory", JSONObject().put("cursor", if (more) directoryNext else JSONObject.NULL)
            .put("limit", PAGE_SIZE))
        check(accepts(ticket))
        val publicId = workspaceString(result, "public_conversation_id", 256)
        val revision = workspaceString(result, "directory_revision", 256)
        val newRevision = revision != directoryRevision
        if (newRevision) { directorySeen.clear(); directoryComplete = false }
        val array = result.getJSONArray("contacts"); require(array.length() <= PAGE_SIZE)
        val now = SystemClock.elapsedRealtime()
        val connectionPerson = if (link.clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION)
            workspaceString(connectedSession?.getJSONObject("session") ?: error("workspace.session_required"),"person_id",64) else null
        // Device presence and accepting new Beichen work are different observations.
        // Do not add a roster round trip to each active chat poll.
        if (connectionPerson != null && (newRevision || now >= nextRosterObservation)) {
            val observed = link.readRoster(peer.json())
            check(accepts(ticket))
            roster = observed
            nextRosterObservation = now + 30_000L
        }
        var profileReads = 0
        val incoming = (0 until array.length()).map { index ->
            val raw = array.getJSONObject(index)
            var contact = WorkspaceContact.from(raw, link.clientVersion)
            if (raw.has("avatar_data_url")) cacheProfile(contact)
            else if (!profileAvatars.containsKey(profileKey(contact)) && profileReads < 4) {
                profileReads++
                contact = readProfile(link, peer, ticket, contact)
            }
            contact
        }.map { contact ->
            val deadline = if (link.clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION) {
                val host = JSONObject().put("person_id",connectionPerson).put("device_id",peer.deviceId).put("source_workspace_id",peer.workspaceId)
                val source = JSONObject().put("person_id",connectionPerson).put("device_id",contact.deviceId)
                    .put("source_workspace_id",contact.workspaceId).put("software_id","beichen")
                val sourceKey = WorkspaceProtocol.canonical(JSONObject().put("host_source_ref",host).put("source_ref",source))
                sourcePresence.acceptConnection(sourceKey,contact.sourceConnection,now)
            } else sourcePresence.accept(contact.key, contact.sourcePresence, now)
            contact.copy(avatar = null, acceptedPresenceUntilElapsedMillis = deadline)
        }
        val publicContact = WorkspaceContact(null, publicId, "公屏", peer.deviceId, peer.workspaceId, revision, null, true)
        incoming.forEach { directorySeen.add(it.key) }
        val nextCursor = workspaceOptionalString(result, "next_cursor", 2048)
        if (nextCursor == null || directorySeen.size >= MAX_CONTACTS - 1) directoryComplete = true
        var rest = (incoming + contacts.filterNot { it.public }).distinctBy { it.key }
        if (directoryComplete) rest = rest.filter { it.key in directorySeen }
        val active = rest.find { it.conversationId == selectedConversation }
        if (active != null && !directoryComplete) rest = listOf(active) + rest.filterNot { it.key == active.key }
        contacts = listOf(publicContact) + rest.take(MAX_CONTACTS - 1)
        directoryRevision = revision
        directoryNext = when {
            directoryComplete -> null
            newRevision || more -> nextCursor
            else -> directoryNext ?: nextCursor
        }
        if (selectedSession == null && selectedConversation !in contacts.map { it.conversationId } && selectedConversation !in groups.map { it.conversationId }) {
            flushDraft(ticket.auth); selectedConversation = publicId
        }
        saveDirectory(ticket.auth, peer)
        restoreDraft(ticket.auth)
        scheduleExpiry(ticket, handshakeSerial)
    }

    private fun resetGroups() {
        groups = emptyList(); groupsNext = null; groupsRevision = null; groupsComplete = false
        groupsSeen.clear(); localParticipant = null; groupReceiptScanOffset = 0
    }

    private fun nativeParticipant(ticket: Fence): WorkspaceParticipantRef {
        check(accepts(ticket)) { "workspace.scope_changed" }
        val credential = identityPort?.invoke("public_credential", JSONObject()) ?: error("workspace.identity_unavailable")
        check(accepts(ticket) && WorkspaceProtocol.integer(credential, "native_generation") == ticket.auth.generation) { "workspace.scope_changed" }
        return WorkspaceParticipantRef.native(credential, transport?.clientVersion ?: WorkspaceProtocol.CLIENT_VERSION)
    }

    private fun saveDirectory(identity: WorkspaceAuth, peer: WorkspacePeer) {
        val public = contacts.find { it.public } ?: return
        store.directory(identity.partition, peer.id, JSONObject().put("public_conversation_id", public.conversationId)
            .put("directory_revision", directoryRevision ?: "0")
            .put("contacts", JSONArray(contacts.filterNot { it.public }.map { it.json() }))
            .put("groups", JSONArray(groups.map { it.json() })))
    }

    private fun readGroups(link: WorkspaceTransport, peer: WorkspacePeer, ticket: Fence, more: Boolean) {
        if (more && groupsNext == null) return
        val cursor = if (more) groupsNext else null
        val result = link.call(peer.json(), "groups", JSONObject().put("cursor", cursor ?: JSONObject.NULL).put("limit", PAGE_SIZE))
        check(accepts(ticket))
        val revision = workspaceString(result, "directory_revision", 256)
        val changed = revision != groupsRevision
        if (changed) {
            groupsSeen.clear(); groupsComplete = false; groupsRevision = revision
            // A changed directory cannot complete a list that started at an old cursor.
            if (more) { groupsNext = null; readGroups(link, peer, ticket, false); return }
        }
        val array = result.getJSONArray("groups")
        val incoming = (0 until array.length()).map { WorkspaceGroup.from(array.getJSONObject(it)) }
        incoming.forEach { groupsSeen.add(it.conversationId) }
        val next = workspaceOptionalString(result, "next_cursor", 32)
        require(next == null || next != cursor) { "workspace.protocol_invalid" }
        if (next == null) groupsComplete = true
        var merged = (incoming + groups).distinctBy { it.conversationId }
        if (groupsComplete) merged = merged.filter { it.conversationId in groupsSeen }
        val selected = merged.find { it.conversationId == selectedConversation }
        if (selected != null) merged = listOf(selected) + merged.filterNot { it.conversationId == selected.conversationId }
        groups = merged.take(MAX_GROUPS)
        groupsNext = when {
            groupsComplete || groupsSeen.size >= MAX_GROUPS -> null
            changed || more -> next
            else -> groupsNext ?: next
        }
        if (selectedSession == null && selectedConversation !in contacts.map { it.conversationId } && selectedConversation !in groups.map { it.conversationId }) {
            flushDraft(ticket.auth); selectedConversation = contacts.find { it.public }?.conversationId; restoreDraft(ticket.auth)
        }
        saveDirectory(ticket.auth, peer)
    }

    private fun profileKey(contact: WorkspaceContact) = "${contact.key}\u0000${contact.revision}"
    private fun cacheProfile(contact: WorkspaceContact) {
        val safe = contact.avatar?.takeIf { runCatching { WorkspaceAvatarCache.rasterBytes(it) }.isSuccess }
        profileAvatars[profileKey(contact)] = safe
        while (profileAvatars.size > 64 || profileAvatars.values.sumOf { it?.toByteArray(Charsets.UTF_8)?.size ?: 0 } > 2 * 1024 * 1024)
            profileAvatars.remove(profileAvatars.keys.first())
    }
    private fun readProfile(link: WorkspaceTransport, peer: WorkspacePeer, ticket: Fence, contact: WorkspaceContact): WorkspaceContact {
        val previous = contacts.find { it.key == contact.key }
        val previousRevision = previous?.revision.takeIf { previous != null && profileAvatars.containsKey(profileKey(previous)) }
        val result = link.call(peer.json(), "profile", JSONObject().put("actor_id", contact.actorId)
            .put("source_device_id", contact.deviceId).put("source_workspace_id", contact.workspaceId)
            .put("revision", previousRevision ?: JSONObject.NULL))
        check(accepts(ticket))
        require(workspaceString(result, "actor_id", 256) == contact.actorId &&
            workspaceString(result, "source_device_id", 256) == contact.deviceId &&
            workspaceString(result, "source_workspace_id", 256) == contact.workspaceId)
        val revision = workspaceString(result, "revision", 256)
        if (result.opt("not_modified") == true) {
            require(previous != null && previousRevision != null && revision == previousRevision)
            val restored = contact.copy(revision = revision, avatar = profileAvatars[profileKey(previous)])
            cacheProfile(restored); return restored
        }
        require(result.has("avatar_data_url"))
        return contact.copy(name = workspaceString(result, "display_name", 256), revision = revision,
            avatar = workspaceAvatarString(result)).also(::cacheProfile)
    }

    private fun readHistory(link: WorkspaceTransport, peer: WorkspacePeer, ticket: Fence, more: Boolean,
        cacheOnly: Boolean = false, conversationId: String? = null) {
        val conversation = conversationId ?: selectedConversation ?: return
        restoreHistory(ticket.auth, conversation)
        val before = if (cacheOnly) storedHistory(ticket.auth, peer, conversation) else histories[conversation]
        if (!cacheOnly && !more && before?.browsingOlder == true) return
        if (more && before?.next == null) return
        val presentation = link.presentationSupported(peer.json())
        val presentationSession = if (presentation) link.presentationSession() else null
        val content = presentation || link.contentSupported(peer.json())
        val filesSupported = runCatching { link.filesSupported(peer.json()) }.onFailure { notice = errorCode(it) }.getOrDefault(false)
        check(accepts(ticket))
        val anchor = before?.messages.orEmpty().map { it.id }.toSet()
        val incoming = mutableListOf<WorkspaceMessage>()
        val pages = mutableListOf<Pair<List<WorkspaceMessage>, String?>>()
        var cursor = if (more) before?.next else null
        var next: String?
        var joined: Boolean
        do {
            val result = link.call(peer.json(), when { presentation -> WorkspacePresentationProtocol.HISTORY
                content -> "content_history_v1"; else -> "history" }, JSONObject().put("conversation_id", conversation)
                .put("cursor", cursor ?: JSONObject.NULL).put("limit", PAGE_SIZE))
            check(accepts(ticket))
            val array = result.getJSONArray("messages"); require(array.length() <= PAGE_SIZE)
            var messages = if (presentation) WorkspacePresentationProtocol.messages(result)
            else (0 until array.length()).map {
                (if (content) WorkspaceMessage.fromContent(array.getJSONObject(it)) else WorkspaceMessage.from(array.getJSONObject(it)))
                    .copy(replyToMessageId = null)
            }
            require(messages.all { it.conversationId == conversation })
            if (filesSupported && messages.isNotEmpty()) {
                val files = runCatching {
                    val metadata = link.call(peer.json(), "file_metadata_v1", JSONObject().put("conversation_id", conversation)
                        .put("message_ids", JSONArray(messages.map { it.id })))
                    WorkspaceFilesProtocol.metadata(metadata, conversation, messages.map { it.id }.toSet())
                }.onFailure { notice = errorCode(it) }.getOrNull()
                check(accepts(ticket))
                messages = messages.map { message -> message.copy(files = files?.get(message.id)
                    ?: if (files == null) before?.messages?.find { it.id == message.id }?.files else null) }
            }
            incoming.addAll(0, messages)
            joined = messages.any { it.id in anchor }
            next = workspaceOptionalString(result, "next_cursor", 2048)
            require(next == null || next != cursor) { "workspace.protocol_invalid" }
            pages.add(0, messages to next)
            cursor = next
        } while (!more && anchor.isNotEmpty() && !joined && next != null && incoming.size < MAX_MESSAGES)
        val previous = if (!more && anchor.isNotEmpty() && !joined) emptyList() else before?.messages.orEmpty()
        val (messages, boundary) = workspacePersonalHistory(previous, before?.next, pages, more)
        val history = History(messages, boundary, more)
        check(accepts(ticket))
        if (!more) persistHistory(conversation, history, ticket.auth, peer)
        if (!cacheOnly) {
            histories[conversation] = history
            if (selectedConversation == conversation) {
                replyEvidence = if (presentationSession != null && presentationSession == link.presentationSession()) {
                    val previousIds = currentReplyEvidence(conversation, link)?.ids.orEmpty()
                    val seen = incoming.asSequence().map { it.id }.filter { it.matches(Regex("[0-9a-f]{32}")) }.toSet()
                    ReplyEvidence(ticket, link, presentationSession, conversation, (previousIds + seen).intersect(messages.map { it.id }.toSet()))
                } else null
            }
        }
        boundHistories(conversation)
    }

    private fun addMessages(conversation: String, incoming: List<WorkspaceMessage>, identity: WorkspaceAuth,
        peer: WorkspacePeer): Boolean {
        if (auth != identity) return true
        val shown = histories[conversation]
        val latest = shown?.takeUnless { it.browsingOlder }
            ?: storedHistory(identity, peer, conversation)
        // A receipt has no history cursor. Do not invent a terminal cache on a cold cache miss.
        if (latest == null) return true
        val combined = workspaceAppendHistory(latest.messages, incoming) { it.id }
        if (!workspaceHistoryFits(combined) { it.cacheJson().toString().toByteArray(Charsets.UTF_8).size }) return false
        val history = History(combined, latest.next)
        persistHistory(conversation, history, identity, peer)
        if (shown?.browsingOlder != true) histories[conversation] = history
        boundHistories(conversation)
        return true
    }

    private fun persistHistory(conversation: String, history: History, identity: WorkspaceAuth, peer: WorkspacePeer) {
        if (auth == identity) {
            val group = groups.find { it.conversationId == conversation }
            val contact = contacts.find { it.conversationId == conversation }
            val title = group?.name ?: contact?.name
            val summary = title?.let { JSONObject().put("title", it).put("kind", if (group != null) "group" else if (contact?.public == true) "public" else "direct") }
            store.history(identity.partition, historySource(peer), conversation, JSONArray(history.messages.map { it.cacheJson() }), history.next, summary)
            restoreHistoryIndex(identity, peer)
        }
    }

    private fun boundHistories(conversation: String) {
        while (histories.size > MAX_HISTORY_SCOPES || histories.values.sumOf { h -> h.messages.sumOf { it.cacheJson().toString().toByteArray(Charsets.UTF_8).size } } > MAX_HISTORY_BYTES) {
            val victim = histories.keys.firstOrNull { it != conversation } ?: break
            histories.remove(victim)
        }
    }

    private fun historySource(peer: WorkspacePeer) = "personal\u0000${peer.id}\u0000${peer.deviceId}\u0000${peer.workspaceId}"
    private fun restoreHistoryIndex(identity: WorkspaceAuth, peer: WorkspacePeer) {
        val source = historySource(peer)
        cachedConversations = store.historyIndex(identity.partition, source).filter { it.opt("source") == source }.mapNotNull { row ->
            runCatching {
                val summary = row.getJSONObject("summary")
                val kind = workspaceString(summary, "kind", 16).also { require(it in setOf("public", "direct", "group")) }
                WorkspaceCachedConversation(workspaceString(row, "conversation", 256), workspaceString(summary, "title", 256), kind)
            }.getOrNull()
        }
        if (selectedConversation == null && contacts.isEmpty() && groups.isEmpty()) selectedConversation = cachedConversations.firstOrNull()?.conversationId
        selectedConversation?.let { restoreHistory(identity, it) }
    }
    private fun restoreHistory(identity: WorkspaceAuth, conversation: String) {
        if (histories.containsKey(conversation)) return
        val peer = preferences.peers.find { it.id == (preferences.selected ?: preferences.receive) } ?: return
        storedHistory(identity, peer, conversation)?.let { histories[conversation] = it }
    }
    private fun storedHistory(identity: WorkspaceAuth, peer: WorkspacePeer, conversation: String): History? {
        val source = historySource(peer)
        val saved = store.history(identity.partition, source, conversation) ?: return null
        return runCatching {
            val rows = saved.getJSONArray("messages")
            val messages = (0 until rows.length()).map { WorkspaceMessage.fromCache(rows.getJSONObject(it)) }
            require(messages.size <= MAX_MESSAGES && messages.all { it.conversationId == conversation } &&
                messages.map { it.id }.distinct().size == messages.size)
            History(messages, workspaceOptionalString(saved, "next", 2048))
        }.getOrElse { store.discardHistory(identity.partition, source, conversation); null }
    }

    private fun restoreDirectory(identity: WorkspaceAuth) {
        val peer = preferences.peers.find { it.id == (preferences.selected ?: preferences.receive) } ?: return
        restoreHistoryIndex(identity, peer)
        val saved = store.directory(identity.partition, peer.id) ?: return
        val publicId = workspaceString(saved, "public_conversation_id", 256)
        val array = saved.getJSONArray("contacts"); require(array.length() < MAX_CONTACTS)
        contacts = listOf(WorkspaceContact(null, publicId, "公屏", peer.deviceId, peer.workspaceId,
            saved.optString("directory_revision"), null, true)) +
            (0 until array.length()).map { WorkspaceContact.from(array.getJSONObject(it)) }
        selectedConversation = publicId; directoryNext = null; restoreDraft(identity); restoreHistory(identity, publicId)
        val savedGroups = saved.optJSONArray("groups") ?: JSONArray()
        require(savedGroups.length() <= MAX_GROUPS)
        groups = (0 until savedGroups.length()).map { WorkspaceGroup.from(savedGroups.getJSONObject(it)) }
    }

    private fun restoreDraft(identity: WorkspaceAuth) {
        val peer = preferences.peers.find { it.id == preferences.selected }
        val conversation = selectedConversation
        if (replySelection?.evidence?.let { it.conversation != conversation || it.fence.auth != identity || it.fence.peerId != peer?.id } == true)
            replySelection = null
        draft = if (peer == null || conversation == null) "" else store.draft(identity.partition, WorkspaceStore.draftScope(peer, conversation))
        draftFiles = if (peer == null || conversation == null) null else store.fileDraft(identity.partition, WorkspaceStore.draftScope(peer, conversation))
        draftImages = if (peer == null || conversation == null) emptyList() else store.imageDraft(identity.partition, WorkspaceStore.draftScope(peer, conversation))
    }
    private fun flushDraft(identity: WorkspaceAuth) {
        val peer = preferences.peers.find { it.id == preferences.selected } ?: return
        val conversation = selectedConversation ?: return
        runCatching {
            val scope = WorkspaceStore.draftScope(peer, conversation)
            if (draftImages.isEmpty()) store.draft(identity.partition, scope, draft)
            else store.imageDraft(identity.partition, scope, draft, draftImages)
            store.fileDraft(identity.partition, scope, draftFiles)
        }
            .onFailure { notice = errorCode(it) }
    }
    private fun savePreferences(identity: WorkspaceAuth) {
        runCatching { store.preferences(identity.partition, preferences) }.onFailure { notice = errorCode(it) }
    }
    private fun clearRoster() { roster = null; nextRosterObservation = 0L }
    private fun resetPresence() {
        acceptanceReceipt = WorkspaceAcceptanceReceipt()
        presence.reset(fence()?.let(::scope), epoch)
        handshakeSerial = 0; connectedSession = null; clearRoster()
        bindSessionDirectory(null)
        if (intentPeer == null) selectedSession = selectedSession?.copy(send = false, rename = false, close = false)
    }
    private fun recordFailure(ticket: Fence, code: String) {
        if (!accepts(ticket)) return
        preferences.peers.find { it.id == ticket.peerId }?.let { peer ->
            connectionRetries.failed(WorkspaceActivationAttempts.Source.from(ticket.auth, peer), code, SystemClock.elapsedRealtime())
        }
        MobileDiagnosticLog.recordWorkspaceFailure(JSONObject().put("phase", "client.failed").put("error_code", code))
        transport?.invalidateSession(code)
        if (presence.failure(scope(ticket), ticket.epoch, code) == WorkspaceFailureEffect.RETIRE) retireRevoked(ticket)
        notice = code
    }
    private fun retireRevoked(ticket: Fence) {
        synchronized(gate) {
            if (!accepts(ticket)) return
            epoch++; intentPeer = null; transport?.close(); transport = null; relayScopeStatus = null
        }
        preferences = preferences.copy(receive = null)
        activationAttempts.clear()
        savePreferences(ticket.auth); resetPresence(); sourcePresence.clear(); schedule()
    }
    private fun markActive() { activeUntil = SystemClock.elapsedRealtime() + 60_000 }
    private fun fence(): Fence? = synchronized(gate) { auth?.let { a -> intentPeer?.let { Fence(a, it, epoch) } } }
    private fun scope(ticket: Fence) = "${ticket.auth.partition}\u0000${ticket.peerId}"
    private fun accepts(ticket: Fence): Boolean = auth == ticket.auth && intentPeer == ticket.peerId && epoch == ticket.epoch

    private fun publish() {
        val identity = auth
        if (stateAuth != identity) return
        val selected = preferences.selected.takeIf { identity != null }
        val projectedContacts = contacts.map { it.copy(avatar = profileAvatars[profileKey(it)]) }
        val session = selectedSession.takeIf { selected != null }
        val contact = projectedContacts.find { contact ->
            if (session == null) contact.conversationId == selectedConversation
            else !contact.public && session.target == OnlineSessionTarget("actor", contact.actorId.orEmpty())
        }.takeIf { selected != null }
        val group = groups.find { it.conversationId == selectedConversation }.takeIf { selected != null }
        val cached = cachedConversations.find { it.conversationId == selectedConversation }.takeIf { selected != null && group == null && contact == null && session == null }
        val conversation = session?.ref?.id ?: group?.conversationId ?: contact?.conversationId ?: cached?.conversationId
        val queue = if (identity == null) emptyList() else runCatching { store.pending(identity.partition) }
            .getOrElse { notice = "workspace.storage_unavailable"; emptyList() }
        val pending = queue.filter { it.peerId == selected && it.conversationId == conversation }
        val pendingGroups = if (identity == null) emptyList() else runCatching { store.groupPending(identity.partition) }
            .getOrElse { notice = "workspace.storage_unavailable"; emptyList() }
        val history = histories[conversation]
        val authoritative = history?.messages.orEmpty()
        val known = authoritative.map { it.id }.toSet()
        val combined = authoritative + pending.mapNotNull { it.message }.filter { it.id !in known }.distinctBy { it.id }
        val messages = when {
            history == null -> workspaceBoundHistory(combined, false) { it.cacheJson().toString().toByteArray(Charsets.UTF_8).size }
            history.browsingOlder || !workspaceHistoryFits(combined) { it.cacheJson().toString().toByteArray(Charsets.UTF_8).size } -> history.messages
            else -> combined
        }
        current = WorkspaceSnapshot(current.revision + 1, identity?.partition, selected,
            intentPeer.takeIf { identity != null }, preferences.peers, preferences.mode,
            presence.online(SystemClock.elapsedRealtime()), presence.deadline(), projectedContacts, contact,
            messages, pending.filter { it.state != WorkspacePublication.CONFIRMED }, draft, busy, notice,
            histories[conversation]?.next != null, directoryNext != null, epoch, groups, group, groupsNext != null,
            pendingGroups.filter { it.peerId == selected && it.state != WorkspacePublication.CONFIRMED }, localParticipant, draftFiles, cachedConversations, cached, session,
            draftImages, conversation?.let { currentReplyEvidence(it)?.ids }.orEmpty(),
            replySelection?.takeIf { it.evidence.conversation == conversation && it.evidence.fence.auth == identity &&
                it.evidence.fence.peerId == selected && it.evidence.fence.epoch == epoch }?.quote,
            roster.takeIf { selected != null && selected == intentPeer && connectedSession != null },
            sessionPage.takeIf { selected != null && selected == intentPeer && sessionDirectoryScope == fence() })
        if (identity != null) viewSelection = ViewSelection(identity, selected)
        notifyChanged()
    }
    private fun notifyChanged() { main.post { listeners.forEach { it() } } }
    private fun schedule(immediate: Boolean = false) {
        val token = ++timerSerial
        val ticket = fence()
        val now = SystemClock.elapsedRealtime()
        val requested = if (immediate) 0L else preferences.mode.interval(true, preferences.selected != null, activeUntil, now)
        val peer = ticket?.let { preferences.peers.find { peer -> peer.id == it.peerId } }
        val delay = if (ticket != null && peer != null)
            connectionRetries.delay(WorkspaceActivationAttempts.Source.from(ticket.auth, peer), now, requested) else requested
        main.post {
            timer?.let(main::removeCallbacks); timer = null
            if (!foreground || ticket == null || !accepts(ticket) || delay == null) return@post
            val task = Runnable {
                if (token == timerSerial && foreground && accepts(ticket)) pulse()
            }
            timer = task; main.postDelayed(task, delay)
        }
    }
    private fun scheduleExpiry(ticket: Fence, handshake: Long) {
        val now = SystemClock.elapsedRealtime()
        val deadline = (contacts.map { it.acceptedPresenceUntilElapsedMillis } + presence.deadline()).filter { it > now }.minOrNull() ?: return
        main.post {
            expiryTimer?.let(main::removeCallbacks)
            val task = Runnable {
                worker.execute {
                    if (accepts(ticket) && handshakeSerial == handshake && SystemClock.elapsedRealtime() >= deadline) {
                        publish(); scheduleExpiry(ticket, handshake)
                    }
                }
            }
            expiryTimer = task
            main.postDelayed(task, (deadline - SystemClock.elapsedRealtime()).coerceAtLeast(1))
        }
    }
    private fun errorCode(failure: Throwable): String = when (failure) {
        is WorkspaceException -> failure.code
        else -> failure.message?.takeIf { it.startsWith("workspace.") && it.length <= 128 }
            ?: "workspace.request_failed"
    }

    companion object {
        private const val PAGE_SIZE = 40
        private const val MAX_CONTACTS = 128
        private const val MAX_GROUPS = 128
        private const val MAX_MESSAGES = 160
        private const val MAX_HISTORY_SCOPES = 8
        private const val MAX_HISTORY_BYTES = 2 * 1024 * 1024
        @Volatile private var instance: WorkspaceClientOwner? = null
        fun get(context: Context, payloadCache: ((JSONObject) -> JSONObject)? = null): WorkspaceClientOwner = (instance ?: synchronized(this) {
            instance ?: WorkspaceClientOwner(context.applicationContext).also { instance = it }
        }).also { if (payloadCache != null) it.setPayloadCache(payloadCache) }
    }
}
