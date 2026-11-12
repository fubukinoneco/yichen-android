package com.yichen.android.workspace.server

import java.util.concurrent.CopyOnWriteArrayList
import com.yichen.android.workspace.WorkspacePreparedMedia
import com.yichen.android.workspace.WorkspaceHumanContent
import com.yichen.android.workspace.WorkspaceContentProtocol
import com.yichen.android.workspace.WorkspaceStore
import com.yichen.android.workspace.WorkspaceFiles
import com.yichen.android.workspace.RemoteMediaPayloadCache
import org.json.JSONObject
import org.json.JSONArray

/** HubOwner supplies bounded lanes. The owner never creates an executor. */
internal interface ServerMemberScheduler {
    fun <T> execute(task: () -> T, complete: (Result<T>) -> Unit, rejected: () -> Unit)
    fun <T> executeAppearance(task: () -> T, complete: (Result<T>) -> Unit, rejected: () -> Unit) = execute(task, complete, rejected)
    fun <T> executeMaintenance(task: () -> T, complete: (Result<T>) -> Unit, rejected: () -> Unit) = execute(task, complete, rejected)
    fun executeRetirement(task: () -> Unit) = execute(task, {}, {})
    fun after(delayMillis: Long, task: () -> Unit): () -> Unit = {}
}
internal data class ServerConversationSelection(val target: ServerMessageTarget, val title: String, val threadId: String?,
    val session: com.yichen.android.workspace.OnlineSession? = null)
internal data class ServerMemberSnapshot(val identity: String? = null, val revision: Long = 0, val scopeEpoch: Long = 0,
    val savedSources: List<ServerMemberSelection> = emptyList(),
    val prepared: ServerPrepared? = null, val session: ServerMemberSession? = null,
    val registration: ServerRegistrationStatus? = null, val registrationSubmitted: Boolean = false,
    val busy: Boolean = false, val error: String? = null,
    val appearanceBusy: Boolean = false, val appearanceError: String? = null,
    val appearanceContentVersion: String? = null, val appearancePublished: Boolean = false,
    val members: List<ServerConversationMember> = emptyList(), val directoryNext: String? = null,
    val guests: List<ServerGuestAi> = emptyList(), val guestsNext: String? = null,
    val threads: List<ServerThread> = emptyList(), val threadsNext: ServerThreadCursor? = null,
    val currentBusinessAccountId: String? = null, val selected: ServerConversationSelection? = null,
    val messages: List<ServerMessage> = emptyList(), val messagesNext: Long? = null,
    val threadMembers: ServerThreadMembersPage? = null, val draft: String = "",
    val intents: List<ServerSendIntent> = emptyList(), val draftFiles: WorkspaceFiles? = null,
    val cachedSourceLabel: String? = null, val cachedThreads: List<ServerCachedThread> = emptyList(),
    val cachedSource: ServerMemberSelection? = null, val refreshing: Boolean = false)

/** Process-owned remote projection. Hiding a view never retires its intent or clears unknown writes. */
internal class ServerMemberOwner(private val client: ServerMemberClient, private val scheduler: ServerMemberScheduler,
    private val lane: ServerMemberIntentLane, private val selections: ServerMemberSelections,
    private val appearance: ServerAppearancePort? = null,
    clockMillis: () -> Long = { System.nanoTime() / 1_000_000 },
    private val historyStore: WorkspaceStore? = null,
    private val payloadCache: ((JSONObject) -> JSONObject)? = null,
    private val beforeRemoteIntent: () -> Unit) {
    private val repository = ServerMemberRepository(client, historyStore)
    private val listeners = CopyOnWriteArrayList<() -> Unit>()
    @Volatile private var epoch = 0L
    @Volatile private var identity: String? = null
    private var partition: String? = null
    @Volatile private var current = ServerMemberSnapshot()
    private val drafts = mutableMapOf<String, String>()
    private val fileDrafts = java.util.concurrent.ConcurrentHashMap<String, WorkspaceFiles>()
    @Volatile private var visible = false
    private var cancelPoll: (() -> Unit)? = null
    private var scheduledAt = Long.MAX_VALUE
    private var pollFailures = 0
    private var appearanceFailures = 0
    private val deadlines = ServerMemberDeadlines(clockMillis)
    private var appearanceBusy = false
    private var maintenanceBusy = false
    private var projectionBusy = false
    private var commandRevision = 0L
    private var messageRevision = 0L
    private var readHealthy = true
    private var maintenanceBlocked = false
    private var presenceAllowed = false
    private var authentication: ServerMemberAuthentication? = null
    private var presenceDeniedGeneration: Long? = null
    private val readAttempted = mutableMapOf<String, Long>()
    private val liveEpochs = mutableMapOf<String, String>()
    private val actorKinds = mutableMapOf<ServerMemberSource, Map<String, ServerActorKind>>()
    private var rosterAfter: String? = null
    private var olderHistoryThread: String? = null
    fun actorKind(actorId: String): ServerActorKind = current.session?.source?.let { actorKinds[it]?.get(actorId) } ?: ServerActorKind.UNKNOWN
    private fun mergeActorKinds(session: ServerMemberSession, observed: Map<String, ServerActorKind>) {
        val previous = actorKinds[session.source].orEmpty()
        if (observed.any { (id, kind) -> previous[id]?.let { it != kind } == true }) {
            throw ServerMemberException("server_member.actor_kind_changed")
        }
        actorKinds[session.source] = previous + observed
    }
    fun snapshot() = current
    fun observe(listener: () -> Unit): () -> Unit { listeners.add(listener); return { listeners.remove(listener) } }
    private fun payloadJournal(session: ServerMemberSession) = session.source.let { "server:${it.serverId}:${it.workspaceId}:${it.memberId}:${it.personId}:${it.deviceId}" }
    private fun payloadPort(session: ServerMemberSession, ticket: Long): ((JSONObject) -> JSONObject)? = payloadCache?.let { port -> { command ->
        if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed")
        port(command).also { if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed") }
    } }
    private fun recoverPayloadCache(session: ServerMemberSession, ticket: Long) {
        val port = payloadPort(session, ticket) ?: return
        if (ticket != epoch || current.session != session) return
        val rows = lane.payloadSnapshot(session.source).filter { it.requestFingerprint != null }.map { row ->
            RemoteMediaPayloadCache.RecoveryRow(row.mutationId, requireNotNull(row.requestFingerprint), row.files, row.mediaSources,
                row.state.name.lowercase(java.util.Locale.ROOT), row.payloadUploadPhase ?: RemoteMediaPayloadCache.NOT_STARTED, row.payloadCachePending)
        }
        val ids = (fileDrafts.values.toList() + listOfNotNull(current.draftFiles)).flatMap { it.attachments }
            .map { it.getJSONObject("file_ref").getString("file_id") }.toSet()
        RemoteMediaPayloadCache.reconcile(port, payloadJournal(session), rows, ids, { ticket == epoch && current.session == session }) { row ->
            lane.payloadAcknowledged(session.source, row.mutation, row.fingerprint)
        }
    }
    fun mediaAvailable(messageId: String, partId: String, complete: (Result<Boolean>) -> Unit) {
        val shown = current; val session = shown.session
        val message = shown.messages.singleOrNull { it.messageId == messageId }
        if (session == null || message == null) { complete(Result.failure(ServerMemberException("server_member.source_changed"))); return }
        val ticket = epoch
        scheduler.executeAppearance({
            if (ticket != epoch || current.session != session || current.selected != shown.selected) throw ServerMemberException("server_member.source_changed")
            val ref = if (partId.startsWith("file:")) message.files?.attachments?.singleOrNull {
                it.getJSONObject("file_ref").optString("file_id") == partId.removePrefix("file:")
            }?.getJSONObject("file_ref") else message.content?.parts?.let { parts -> (0 until parts.length()).map { parts.getJSONObject(it) }
                .singleOrNull { it.optString("part_id") == partId && it.optString("kind") == "attachment" }?.getJSONObject("attachment")?.getJSONObject("media_ref") }
            checkNotNull(ref) { "server_member.response_invalid" }
            RemoteMediaPayloadCache.available(payloadPort(session, ticket), RemoteMediaPayloadCache.receivedPath("server", session.source.workspaceId, ref))
        }, { result -> complete(if (ticket == epoch && current.session == session && current.selected == shown.selected) result else Result.failure(ServerMemberException("server_member.source_changed"))) },
            { complete(Result.failure(ServerMemberException("remote.control_pool_busy"))) })
    }
    fun loadMedia(messageId: String, partId: String, complete: (Result<java.io.File>) -> Unit) {
        val session = current.session
        val selected = current.selected
        val message = current.messages.singleOrNull { it.messageId == messageId }
        if (session == null || message == null || selected?.threadId != message.threadId) {
            complete(Result.failure(ServerMemberException("server_member.source_changed"))); return
        }
        val ticket = epoch
        scheduler.executeAppearance({
            if (ticket != epoch || current.session != session || current.selected != selected) throw ServerMemberException("server_member.source_changed")
            client.media(session, message, partId)
        }, { result ->
            if (ticket == epoch && current.session == session && current.selected == selected) complete(result)
            else complete(Result.failure(ServerMemberException("server_member.source_changed")))
        }, { complete(Result.failure(ServerMemberException("remote.control_pool_busy"))) })
    }
    fun visible(value: Boolean) {
        if (visible == value) return
        visible = value
        if (value) deadlines.shown()
        schedulePoll()
    }
    private fun schedulePoll() {
        if (current.session == null || maintenanceBlocked) {
            cancelPoll?.invoke(); cancelPoll = null; scheduledAt = Long.MAX_VALUE; return
        }
        val next = minOf(
            if (visible && !current.busy && !projectionBusy) deadlines.projectionAt else Long.MAX_VALUE,
            if (!maintenanceBusy) deadlines.keepaliveAt else Long.MAX_VALUE,
            if (visible && readHealthy && presenceAllowed && !maintenanceBusy) deadlines.presenceAt else Long.MAX_VALUE,
            if (appearance != null && !appearanceBusy) deadlines.appearanceAt else Long.MAX_VALUE)
        if (cancelPoll != null && scheduledAt <= next) return
        cancelPoll?.invoke(); cancelPoll = null; scheduledAt = next
        if (next == Long.MAX_VALUE) return
        val ticket = epoch
        cancelPoll = scheduler.after(deadlines.delay(next)) {
            cancelPoll = null; scheduledAt = Long.MAX_VALUE
            if (ticket == epoch && current.session != null && !maintenanceBlocked) {
                val now = deadlines.now()
                if (!maintenanceBusy && (now >= deadlines.keepaliveAt || visible && readHealthy && presenceAllowed && now >= deadlines.presenceAt)) maintain()
                if (visible && !current.busy && !projectionBusy && now >= deadlines.projectionAt) refreshProjection()
                if (appearance != null && !appearanceBusy && now >= deadlines.appearanceAt) refreshAppearance()
                schedulePoll()
            }
        }
    }
    private fun refreshAppearance() {
        val session = current.session ?: return
        val port = appearance ?: return
        if (appearanceBusy || maintenanceBlocked) return
        val ticket = epoch
        appearanceBusy = true
        publish(current.copy(appearanceBusy = true, appearanceContentVersion = null, appearancePublished = false))
        scheduler.executeAppearance({
            if (epoch != ticket) throw ServerMemberException("server_member.source_changed")
            ServerAppearancePublisher.publish(session, port) { epoch == ticket && current.session == session }
        }, { result ->
            if (ticket != epoch) return@executeAppearance
            appearanceBusy = false
            val publication = result.getOrNull()
            val error = publication?.error ?: result.exceptionOrNull()?.let(::errorCode)
            appearanceFailures = if (error == null) 0 else minOf(appearanceFailures + 1, 4)
            deadlines.appearanceFinished(appearanceFailures)
            // Human results never wait for, or inherit busy from, the binary lane.
            publish(current.copy(appearanceBusy = false, appearanceError = error,
                appearanceContentVersion = publication?.contentVersion, appearancePublished = publication?.published == true))
        }, {
            if (ticket == epoch) {
                appearanceBusy = false; deadlines.appearanceFinished(1)
                publish(current.copy(appearanceBusy = false, appearanceError = "server_member.request_discarded"))
            }
        })
    }
    fun project(value: String?, partition: String? = value) {
        if (identity == value) return
        retire()
        identity = value
        this.partition = partition
        repository.historyIdentity = partition
        drafts.clear()
        fileDrafts.clear()
        actorKinds.clear()
        publish(ServerMemberSnapshot(identity = value, scopeEpoch = epoch))
        if (value != null && partition != null) {
            // Saved selectors belong to the identity, not its current remote connection.
            val sameIdentity = { identity == value && this.partition == partition }
            scheduler.execute({
                if (!sameIdentity()) throw ServerMemberException("server_member.source_changed")
                ServerMemberDiagnostics.stage("persistence") { selections.load(partition) }
            }, { result ->
                if (sameIdentity()) result.fold(
                    onSuccess = { publish(current.copy(savedSources = it)) },
                    onFailure = { publish(current.copy(error = errorCode(it))) })
            }, {
                if (sameIdentity()) publish(current.copy(error = "server_member.request_discarded"))
            })
        }
    }
    /** Synchronously fences new work; the original lane closes native handles asynchronously. */
    fun retire() {
        cancelPoll?.invoke(); cancelPoll = null
        scheduledAt = Long.MAX_VALUE; deadlines.clear()
        pollFailures = 0; appearanceFailures = 0; rosterAfter = null; liveEpochs.clear(); readAttempted.clear(); olderHistoryThread = null
        appearanceBusy = false; maintenanceBusy = false; projectionBusy = false
        readHealthy = false; maintenanceBlocked = false; presenceAllowed = false
        authentication = null; presenceDeniedGeneration = null
        epoch++
        val previous = current
        val handle = previous.session?.ownerHandle ?: previous.prepared?.ownerHandle ?: previous.registration?.ownerHandle
        val nativeEpoch = previous.session?.epoch ?: previous.prepared?.epoch ?: previous.registration?.epoch
        publish(ServerMemberSnapshot(identity = identity, scopeEpoch = epoch, savedSources = previous.savedSources))
        if (handle != null && nativeEpoch != null) scheduler.executeRetirement { client.close(handle, nativeEpoch) }
    }
    private fun beginRemoteIntent(): Long? {
        if (identity == null || current.busy) return null
        beforeRemoteIntent()
        retire()
        return epoch
    }
    fun prepare(invitationCode: String, locator: String? = null) {
        val ticket = beginRemoteIntent() ?: return
        val selectedPartition = partition ?: return
        perform(ticket, {
            val saved = ServerMemberDiagnostics.stage("persistence") { selections.load(selectedPartition) }
            val prepared = client.prepare(invitationCode, locator)
            if (saved.size >= 16 && saved.none { it.serverId == prepared.serverId && it.workspaceId == prepared.workspaceId }) {
                runCatching { client.close(prepared.ownerHandle, prepared.epoch) }
                throw ServerMemberException("server_member.selection_capacity")
            }
            prepared to saved
        }) { result ->
            result.fold(onSuccess = { publish(current.copy(prepared = it.first, savedSources = it.second, busy = false, error = null)) },
                onFailure = { fail(it) })
        }
    }
    fun restore(serverId: String, workspaceId: String) {
        val ticket = beginRemoteIntent() ?: return
        perform(ticket, { client.restore(serverId, workspaceId) }) { applyConnection(it) }
    }
    fun password(accountName: String, password: ByteArray) {
        val prepared = current.prepared
        if (prepared == null || current.busy) { password.fill(0); return }
        perform(epoch, { try { client.password(prepared, accountName, password) } finally { password.fill(0) } },
            rejected = { password.fill(0) }) { applyConnection(it) }
    }
    fun refresh(status: Boolean = false) {
        if (current.busy) return
        val prepared = current.prepared
        val registration = current.registration
        if (prepared != null) perform(epoch, { client.refresh(prepared, status) }) { applyConnection(it) }
        else if (registration != null) perform(epoch, { client.registrationStatus(registration) }) { applyConnection(it) }
    }
    fun register(accountName: String, answers: Map<String, String>, password: ByteArray, joinPassword: ByteArray) {
        val prepared = current.prepared
        if (prepared == null || current.busy || current.registrationSubmitted) { password.fill(0); joinPassword.fill(0); return }
        val copied = answers.toMap()
        perform(epoch, { try { client.submit(prepared, copied["user_nickname"].orEmpty(), accountName, copied, password, joinPassword) }
            finally { password.fill(0); joinPassword.fill(0) } }, rejected = { password.fill(0); joinPassword.fill(0) }) { result ->
            result.fold(onSuccess = {
                publish(current.copy(registration = it, registrationSubmitted = !it.limited, busy = false, error = null))
                if (!it.limited) remember(ServerMemberSelection(prepared.serverId, prepared.workspaceId, prepared.displayName))
            }, onFailure = {
                val noEffect = it is ServerMemberException && !it.outcomeUnknown
                publish(current.copy(registrationSubmitted = !noEffect, busy = false, error = errorCode(it)))
            })
        }
    }
    private fun applyConnection(result: Result<ServerConnectionResult>) {
        result.fold(onSuccess = { value -> when (value) {
            is ServerConnectionResult.Waiting -> {
                publish(current.copy(session = null, registration = value.status, registrationSubmitted = true, busy = false, error = null))
                val status = value.status
                if (status.serverId != null && status.workspaceId != null && status.displayName != null)
                    remember(ServerMemberSelection(status.serverId, status.workspaceId, status.displayName))
            }
            is ServerConnectionResult.Connected -> {
                deadlines.connect(); readHealthy = false; maintenanceBlocked = false; presenceAllowed = false
                authentication = null; presenceDeniedGeneration = null
                publish(current.copy(session = value.session, registration = null, busy = false, error = null))
                if (!observeAuthentication(value.session.authentication)) {
                    fail(ServerMemberException("server_member.source_changed")); return@fold
                }
                remember(ServerMemberSelection(value.session.source.serverId, value.session.source.workspaceId, value.session.displayName))
                refreshProjection()
            }
        } }, onFailure = { fail(it) })
    }
    private fun remember(value: ServerMemberSelection) {
        val selectedPartition = partition ?: return
        perform(epoch, { ServerMemberDiagnostics.stage("persistence") { selections.remember(selectedPartition, value) } }, busy = false) { result ->
            result.fold(onSuccess = { publish(current.copy(savedSources = it)) },
                onFailure = { fail(it) })
        }
    }

    fun refreshProjection(latest: Boolean = false) {
        val session = current.session ?: return
        if (current.busy || projectionBusy || maintenanceBlocked) return
        if (latest) olderHistoryThread = null
        val ticket = epoch
        val startedCommand = commandRevision
        val startedMessages = messageRevision
        val selection = current.selected
        val historyThread = olderHistoryThread
        val after = rosterAfter
        val liveEpoch = selection?.threadId?.let { liveEpochs[it] ?: newServerMutationId() }
        projectionBusy = true
        publish(current.copy(refreshing = true))
        scheduler.execute({
            if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed")
            runCatching { recoverPayloadCache(session, ticket) }
            ServerMemberDiagnostics.stage("owner_operation") {
            val directory = runCatching { ServerMemberDiagnostics.stage("owner_directory") { repository.directory(session) } }
            val guests = runCatching { repository.guests(session) }
            val threads = runCatching { repository.threadsObserved(session) }
            val roster = runCatching { repository.roster(session, after) }
            val live = if (visible) selection?.threadId?.let { thread -> runCatching {
                repository.live(session, thread, liveEpoch ?: newServerMutationId())
            } } else null
            val messages = selection?.threadId?.takeIf { it != historyThread }?.let { runCatching { repository.messages(session, it) } }
            Projection(directory, guests, threads, messages, lane.snapshot(session.source), roster, live)
            }
        }, { result ->
            if (ticket != epoch || current.session != session) return@execute
            projectionBusy = false
            result.fold(onSuccess = { value ->
            val threadObservation = value.threads.getOrNull()
            val directory = value.directory.getOrNull(); val guests = value.guests.getOrNull(); val threads = threadObservation?.page
            val messagePage = value.messages?.getOrNull()
            if (value.threads.isSuccess && !observeAuthentication(threadObservation?.authentication)) {
                projectionFailed(ServerMemberException("server_member.source_changed"), startedCommand); return@fold
            }
            val failures = listOfNotNull(value.directory.exceptionOrNull(), value.guests.exceptionOrNull(),
                value.threads.exceptionOrNull(), value.messages?.exceptionOrNull(), value.roster.exceptionOrNull(),
                value.live?.exceptionOrNull())
            value.roster.getOrNull()?.let { page ->
                runCatching { mergeActorKinds(session, page.kinds) }.exceptionOrNull()?.let { cause ->
                    projectionFailed(cause, startedCommand); return@fold
                }
                rosterAfter = page.nextAfterActorId
            }
            value.live?.getOrNull()?.let { live -> selection?.threadId?.let { liveEpochs[it] = live } }
            val invalidSession = failures.firstOrNull { invalidatesSession(errorCode(it)) }
            if (invalidSession != null) { projectionFailed(invalidSession, startedCommand); return@fold }
            pollFailures = if (failures.isEmpty()) 0 else minOf(pollFailures + 1, 4)
            readHealthy = failures.isEmpty() && (threadObservation?.authentication?.generation?.let { it == authentication?.generation } ?: true)
            deadlines.projectionFinished(pollFailures)
            val sameCommand = commandRevision == startedCommand
            val sameMessages = sameCommand && current.selected == selection && messageRevision == startedMessages && olderHistoryThread == historyThread
            publish(current.copy(refreshing = false,
                error = if (sameMessages) failures.firstOrNull()?.let(::errorCode) ?: messagePage?.metadataError else current.error,
                members = if (sameCommand) directory?.members ?: current.members else current.members,
                directoryNext = if (sameCommand && directory != null) directory.nextAfterMemberId else current.directoryNext,
                currentBusinessAccountId = if (sameCommand && directory != null) directory.currentBusinessAccountId else current.currentBusinessAccountId,
                guests = if (sameCommand) guests?.actors ?: current.guests else current.guests,
                guestsNext = if (sameCommand && guests != null) guests.nextAfterActorId else current.guestsNext,
                threads = if (sameCommand) threads?.threads ?: current.threads else current.threads,
                threadsNext = if (sameCommand && threads != null) threads.next else current.threadsNext,
                messages = if (sameMessages) messagePage?.messages ?: current.messages else current.messages,
                messagesNext = if (sameMessages && messagePage != null) messagePage.nextBeforeThreadSequence else current.messagesNext,
                intents = if (sameMessages) value.intents else current.intents))
            // Observe the authoritative watermark before a new read mutation.
            // A previous Unknown is not replayed even when its goal is still unmet.
            val thread = selection?.threadId
            if (visible && readHealthy && sameMessages && thread != null && current.selected == selection) {
                val target = messagePage?.messages?.lastOrNull()?.threadSequence
                val observed = threads?.threads?.find { it.threadId == thread }?.lastReadThreadSequence
                if (target != null && observed != null && target > observed && target > (readAttempted[thread] ?: -1L)) maintainRead(session, thread, target)
            }
            }, onFailure = { projectionFailed(it, startedCommand) })
        }, {
            if (ticket == epoch && current.session == session) {
                projectionBusy = false
                projectionFailed(ServerMemberException("server_member.request_discarded"), startedCommand)
            }
        })
    }
    private fun projectionFailed(failure: Throwable, startedCommand: Long) {
        pollFailures = minOf(pollFailures + 1, 4)
        val code = errorCode(failure)
        if (invalidatesReadObservation(code)) readHealthy = false
        if (invalidatesSession(code)) maintenanceBlocked = true
        deadlines.projectionFinished(pollFailures)
        publish(current.copy(refreshing = false, error = if (commandRevision == startedCommand) code else current.error))
    }
    private data class Projection(val directory: Result<ServerDirectoryPage>, val guests: Result<ServerGuestAiPage>,
        val threads: Result<ServerMemberThreadObservation>, val messages: Result<ServerMessagePage>?, val intents: List<ServerSendIntent>,
        val roster: Result<ServerRosterPage>, val live: Result<String>?)
    private fun observeAuthentication(value: ServerMemberAuthentication?): Boolean {
        if (value == null) { presenceAllowed = false; return true }
        val session = current.session ?: return false
        if (!value.matches(session)) { presenceAllowed = false; return false }
        val previous = authentication
        if (previous != null && value.generation < previous.generation) return true
        if (previous != null && value.generation == previous.generation && value != previous) {
            presenceAllowed = false; return false
        }
        if (previous == null || value.generation > previous.generation) readHealthy = false
        authentication = value
        presenceAllowed = value.presenceGranted && (presenceDeniedGeneration?.let { value.generation > it } ?: true)
        return true
    }
    private fun denyPresence(generation: Long?) {
        if (generation == null) { presenceAllowed = false; return }
        presenceDeniedGeneration = maxOf(presenceDeniedGeneration ?: 0, generation)
        val latest = authentication
        presenceAllowed = latest != null && latest.presenceGranted && latest.generation > presenceDeniedGeneration!!
    }
    private fun maintain() {
        val session = current.session ?: return
        val ticket = epoch
        if (maintenanceBusy || maintenanceBlocked) return
        val keepalive = deadlines.now() >= deadlines.keepaliveAt
        if (!keepalive && (!visible || !readHealthy || !presenceAllowed || deadlines.now() < deadlines.presenceAt)) return
        if (keepalive) deadlines.reserveKeepalive() else deadlines.reservePresence()
        val presenceGeneration = authentication?.generation
        maintenance(session, failed = { if (!keepalive && errorCode(it) == "remote.capability_forbidden") denyPresence(presenceGeneration) },
            succeeded = { if (keepalive && !observeAuthentication(it)) fail(ServerMemberException("server_member.source_changed")) }) {
            runCatching { recoverPayloadCache(session, ticket) }
            if (keepalive) client.keepalive(session) else { repository.presence(session); null }
        }
    }
    private fun maintainRead(session: ServerMemberSession, thread: String, sequence: Long) {
        if (maintenanceBusy || maintenanceBlocked || !readHealthy) return
        readAttempted[thread] = sequence
        val mutationId = newServerMutationId()
        maintenance(session, noEffect = { if (readAttempted[thread] == sequence) readAttempted.remove(thread) }) {
            repository.read(session, thread, sequence, mutationId)
            null
        }
    }
    private fun maintenance(session: ServerMemberSession, noEffect: () -> Unit = {}, failed: (Throwable) -> Unit = {},
        succeeded: (ServerMemberAuthentication?) -> Unit = {}, action: () -> ServerMemberAuthentication?) {
        val ticket = epoch
        maintenanceBusy = true
        scheduler.executeMaintenance({
            if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed")
            ServerMemberDiagnostics.stage("owner_operation", action)
        }, { result ->
            if (ticket == epoch) {
                maintenanceBusy = false
                if (result.isSuccess) succeeded(result.getOrNull())
                result.exceptionOrNull()?.let {
                    if (it is ServerMemberException && !it.outcomeUnknown) noEffect()
                    failed(it)
                    if (invalidatesReadObservation(errorCode(it))) readHealthy = false
                    if (invalidatesSession(errorCode(it))) maintenanceBlocked = true
                    publish(current.copy(error = errorCode(it)))
                }
                schedulePoll()
            }
        }, {
            if (ticket == epoch) { maintenanceBusy = false; readHealthy = false; schedulePoll() }
        })
    }
    fun moreDirectory() {
        val session = current.session ?: return; val after = current.directoryNext ?: return
        if (current.busy) return
        perform(epoch, { repository.directory(session, after) }) { result -> result.fold(onSuccess = {
            publish(current.copy(busy = false, error = null, members = current.members + it.members,
                directoryNext = it.nextAfterMemberId, currentBusinessAccountId = it.currentBusinessAccountId))
        }, onFailure = { fail(it) }) }
    }
    fun moreGuests() {
        val session = current.session ?: return; val after = current.guestsNext ?: return
        if (current.busy) return
        perform(epoch, { repository.guests(session, after) }) { result -> result.fold(onSuccess = {
            publish(current.copy(busy = false, error = null, guests = current.guests + it.actors, guestsNext = it.nextAfterActorId))
        }, onFailure = { fail(it) }) }
    }
    fun moreThreads() {
        val session = current.session ?: return; val cursor = current.threadsNext ?: return
        if (current.busy) return
        perform(epoch, { repository.threads(session, cursor) }) { result -> result.fold(onSuccess = {
            publish(current.copy(busy = false, error = null, threads = current.threads + it.threads, threadsNext = it.next))
        }, onFailure = { fail(it) }) }
    }
    fun selectPublic() = select(ServerConversationSelection(ServerMessageTarget.PublicRoom, "公屏",
        current.threads.firstOrNull { it.kind == ServerThreadKind.PUBLIC_ROOM }?.threadId))
    fun selectMember(memberId: String) {
        if (contactKind(memberId) != ServerActorKind.HUMAN) return
        val member = current.members.find { it.memberId == memberId && !it.isSelf } ?: return
        select(ServerConversationSelection(ServerMessageTarget.DirectMember(memberId), member.displayName,
            current.threads.firstOrNull { it.kind == ServerThreadKind.DIRECT && it.peerMemberId == memberId }?.threadId))
    }
    fun canOpenThread(thread: ServerThread): Boolean {
        if (thread.kind != ServerThreadKind.DIRECT) return true
        val peer = thread.peerMemberId ?: return false
        return when (contactKind(peer)) {
            ServerActorKind.AI -> false
            ServerActorKind.HUMAN -> true
            ServerActorKind.UNKNOWN -> thread.peerRoleId != "framework" && thread.peerRoleId != "guest_framework"
        }
    }
    fun selectThread(threadId: String) {
        val thread = current.threads.find { it.threadId == threadId } ?: return
        if (!canOpenThread(thread)) return
        val target = when (thread.kind) {
            ServerThreadKind.PUBLIC_ROOM -> ServerMessageTarget.PublicRoom
            ServerThreadKind.DIRECT -> ServerMessageTarget.DirectMember(thread.peerMemberId ?: return)
            ServerThreadKind.GROUP -> ServerMessageTarget.Group(thread.threadId)
        }
        select(ServerConversationSelection(target, thread.displayName, thread.threadId))
    }
    fun isAiTarget(memberId: String) = current.guests.any { it.actorId == memberId } || actorKind(memberId) == ServerActorKind.AI
    fun contactKind(memberId: String) = if (isAiTarget(memberId)) ServerActorKind.AI else actorKind(memberId)

    fun resolveContactKind(memberId: String, complete: (ServerActorKind) -> Unit) {
        val session = current.session ?: return
        if (current.busy || current.members.none { it.memberId == memberId && !it.isSelf }) return
        val known = contactKind(memberId)
        if (known != ServerActorKind.UNKNOWN) { complete(known); return }
        val selection = current.selected
        perform(epoch, { repository.rosterKind(session, memberId) }) { result ->
            result.mapCatching { kind ->
                if (current.session != session) throw ServerMemberException("server_member.source_changed")
                if (kind != ServerActorKind.UNKNOWN) mergeActorKinds(session, mapOf(memberId to kind))
                contactKind(memberId).also {
                    if (it == ServerActorKind.UNKNOWN) throw ServerMemberException("server_member.actor_kind_unavailable")
                }
            }.fold(onSuccess = { kind ->
                publish(current.copy(busy = false, error = null))
                if (current.selected == selection && current.members.any { it.memberId == memberId && !it.isSelf }) complete(kind)
            }, onFailure = ::fail)
        }
    }

    fun onlineSessions(target: com.yichen.android.workspace.OnlineSessionTarget, cursor: String?,
        complete: (Result<com.yichen.android.workspace.OnlineSessionPage>) -> Unit) =
        sessionCall(target, false, { repository.sessions(it, cursor) }, complete)

    fun mutateSession(mutation: com.yichen.android.workspace.OnlineSessionMutation,
        complete: (Result<com.yichen.android.workspace.OnlineSession>) -> Unit) =
        sessionCall(mutation.target, true, { repository.mutateSession(it, mutation) }) { result ->
            result.onSuccess { session ->
                val selected = current.selected
                if (selected != null && selected.session?.let { it.ref == session.ref &&
                        (it.revision < session.revision || it.revision == session.revision && session.state == "closed") } == true) {
                    if (session.state == "closed") backToDirectory()
                    else publish(current.copy(selected = selected.copy(title = session.title, session = session)))
                }
            }
            complete(result)
        }

    private fun <T> sessionCall(target: com.yichen.android.workspace.OnlineSessionTarget, mutation: Boolean,
        task: (ServerMemberSession) -> T, complete: (Result<T>) -> Unit) {
        val session = current.session
        if (session == null || target.kind != "member" || !isAiTarget(target.id)) {
            complete(Result.failure(ServerMemberException("server_member.source_changed"))); return
        }
        val ticket = epoch
        scheduler.execute({
            if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed")
            task(session)
        }, { result ->
            if (ticket == epoch && current.session == session) complete(result)
            else complete(Result.failure(ServerMemberException("server_member.source_changed", mutation)))
        }, { complete(Result.failure(ServerMemberException("server_member.request_discarded"))) })
    }

    fun selectOnlineSession(session: com.yichen.android.workspace.OnlineSession) {
        if (session.state != "open" || session.ref.authority != "server" ||
            current.session?.source?.workspaceId != session.ref.workspace || !isAiTarget(session.target.id)) return
        select(ServerConversationSelection(ServerMessageTarget.DirectThread(session.ref.id), session.title, session.ref.id, session))
    }
    private fun selectionKey(value: ServerConversationSelection?) = "${current.session?.source}\u0000${value?.target?.json()}"
    private fun select(value: ServerConversationSelection) {
        if (current.session == null || current.busy) return
        olderHistoryThread = null
        drafts[selectionKey(current.selected)] = current.draft
        current.draftFiles?.let { fileDrafts[selectionKey(current.selected)] = it }
        publish(current.copy(selected = value, messages = emptyList(), messagesNext = null, threadMembers = null,
            draft = drafts[selectionKey(value)].orEmpty(), draftFiles = fileDrafts[selectionKey(value)], error = null))
        if (value.threadId != null) loadMessages()
    }
    fun backToDirectory() {
        drafts[selectionKey(current.selected)] = current.draft
        current.draftFiles?.let { fileDrafts[selectionKey(current.selected)] = it }
        publish(current.copy(selected = null, messages = emptyList(), messagesNext = null, threadMembers = null, draft = "", draftFiles = null))
    }
    fun showCachedSource(source: ServerMemberSelection) {
        if (identity == null || current.busy || source !in current.savedSources) return
        beforeRemoteIntent(); retire()
        perform(epoch, { repository.cachedIndex(source.serverId, source.workspaceId) }, busy = false) { result ->
            result.onSuccess { rows -> publish(current.copy(cachedSourceLabel = source.label, cachedSource = source, cachedThreads = rows, selected = null, error = null)) }
                .onFailure(::fail)
        }
    }
    fun clearCachedSource(source: ServerMemberSelection, complete: (Result<Int>) -> Unit) {
        val selectedIdentity = identity
        val cacheIdentity = partition
        if (selectedIdentity == null || cacheIdentity == null || current.savedSources.none {
                it.serverId == source.serverId && it.workspaceId == source.workspaceId }) {
            complete(Result.failure(ServerMemberException("server_member.source_changed"))); return
        }
        if (current.busy || projectionBusy) {
            complete(Result.failure(ServerMemberException("server_member.busy"))); return
        }
        val ticket = epoch
        perform(ticket, { repository.clearCachedSource(source.serverId, source.workspaceId, cacheIdentity) }, rejected = {
            complete(Result.failure(ServerMemberException(if (ticket != epoch || identity != selectedIdentity)
                "server_member.source_changed" else "server_member.request_discarded")))
        }) { result -> result.fold(onSuccess = { count ->
            val displayed = current.cachedSource?.let { it.serverId == source.serverId && it.workspaceId == source.workspaceId } == true
            publish(current.copy(busy = false, error = null, cachedThreads = if (displayed) emptyList() else current.cachedThreads,
                messages = if (displayed) emptyList() else current.messages, messagesNext = if (displayed) null else current.messagesNext))
            complete(Result.success(count))
        }, onFailure = { fail(it); complete(Result.failure(it)) }) }
    }
    fun selectCachedThread(thread: ServerCachedThread) {
        if (current.session != null || current.cachedSourceLabel == null || thread !in current.cachedThreads || current.busy) return
        val target = when (thread.kind) {
            ServerThreadKind.PUBLIC_ROOM -> ServerMessageTarget.PublicRoom
            ServerThreadKind.DIRECT -> ServerMessageTarget.DirectMember(thread.peerId ?: return)
            ServerThreadKind.GROUP -> ServerMessageTarget.Group(thread.threadId)
        }
        perform(epoch, { repository.cachedMessages(thread.source, thread.threadId) }, busy = false) { result ->
            result.onSuccess { page -> publish(current.copy(selected = ServerConversationSelection(target, thread.title, thread.threadId),
                messages = page?.messages.orEmpty(), messagesNext = null, draft = "", draftFiles = null, error = null)) }.onFailure(::fail)
        }
    }
    fun canCompose(): Boolean {
        if (current.session == null) return false
        val selected = current.selected ?: return false
        return when (val target = selected.target) {
            is ServerMessageTarget.DirectMember -> contactKind(target.memberId) == ServerActorKind.HUMAN
            is ServerMessageTarget.DirectThread -> selected.session?.send == true
            else -> true
        }
    }
    fun setDraft(value: String) { if (canCompose()) publish(current.copy(draft = value)) }
    fun fileScope(): String? = current.takeIf { it.session != null && it.selected != null }?.let {
        "${it.identity}\u0000${it.session!!.source}\u0000${it.scopeEpoch}\u0000${it.selected!!.target.json()}"
    }
    fun outgoingFileScope(): String? = fileScope().takeIf { canCompose() && current.selected?.session == null }
    fun addFiles(files: WorkspaceFiles, expectedScope: String): String? {
        if (outgoingFileScope() != expectedScope) return "server_member.source_changed"
        if (current.busy) return "server_member.busy"
        return runCatching { WorkspaceFiles.from(JSONArray(current.draftFiles?.attachments.orEmpty() + files.attachments)) }.fold(
            onSuccess = { fileDrafts[selectionKey(current.selected)] = it; publish(current.copy(draftFiles = it)); null },
            onFailure = { publish(current.copy(error = "workspace.file_count_limit")); "workspace.file_count_limit" })
    }
    fun removeFile(fileId: String) {
        if (outgoingFileScope() == null) return
        val session = current.session; val ticket = epoch
        val removed = current.draftFiles?.attachments.orEmpty().any { it.getJSONObject("file_ref").optString("file_id") == fileId }
        val files = current.draftFiles?.attachments.orEmpty().filterNot { it.getJSONObject("file_ref").opt("file_id") == fileId }
            .takeIf { it.isNotEmpty() }?.let { WorkspaceFiles.from(JSONArray(it)) }
        if (files == null) fileDrafts.remove(selectionKey(current.selected)) else fileDrafts[selectionKey(current.selected)] = files
        publish(current.copy(draftFiles = files))
        if (removed && session != null) scheduler.executeRetirement { RemoteMediaPayloadCache.removeDraft(payloadPort(session, ticket), fileId) }
    }
    fun loadMessages(older: Boolean = false) {
        val session = current.session ?: return; val thread = current.selected?.threadId ?: return
        val before = if (older) current.messagesNext ?: return else null
        if (current.busy) return
        val displayed = current.messages
        perform(epoch, {
            repository.cachedMessages(session, thread) to runCatching { repository.messages(session, thread, before, displayed) }
        }) { result ->
            if (current.selected?.threadId != thread) { publish(current.copy(busy = false)); return@perform }
            result.fold(onSuccess = { (cached, refreshed) ->
            val page = refreshed.getOrNull() ?: cached.takeUnless { older }
            if (refreshed.isSuccess) olderHistoryThread = thread.takeIf { older }
            if (page != null) publish(current.copy(busy = false, messages = page.messages, messagesNext = page.nextBeforeThreadSequence,
                error = refreshed.exceptionOrNull()?.let(::errorCode) ?: page.metadataError))
            refreshed.exceptionOrNull()?.let(::fail)
        }, onFailure = { fail(it) }) }
    }
    fun loadMembers() {
        val session = current.session ?: return; val thread = current.selected?.threadId ?: return
        if (current.busy) return
        val after = current.threadMembers?.takeIf { it.threadId == thread }?.nextAfterMemberId
        perform(epoch, { repository.members(session, thread, after) }) { result ->
            if (current.selected?.threadId != thread) { publish(current.copy(busy = false)); return@perform }
            result.fold(onSuccess = {
            publish(current.copy(busy = false, error = null, threadMembers = if (after == null) it else
                it.copy(members = current.threadMembers.orEmptyMembers() + it.members)))
        }, onFailure = { fail(it) }) }
    }
    fun submit() {
        val session = current.session ?: return; val selected = current.selected?.takeIf { canCompose() } ?: return
        val body = current.draft
        current.draftFiles?.let { submitFiles(session, selected, body, it); return }
        if (current.busy || body.isBlank()) return
        if (current.intents.any { it.target == selected.target && it.body == body &&
                it.state in setOf(ServerSendState.ATTEMPTING, ServerSendState.UNKNOWN) }) return
        val ticket = epoch
        val cacheIdentity = partition
        perform(ticket, {
            val intent = lane.begin(session.source, selected.target, body)
            val result = try {
                if (epoch != ticket) throw ServerMemberException("server_member.source_changed")
                repository.send(session, intent.request())
            } catch (failure: Exception) {
                lane.failed(intent, failure)
                throw failure
            }
            lane.confirmed(intent, result)
            repository.cachePublished(session, result, cacheIdentity)
            SendProjection(result, lane.snapshot(session.source))
        }) { result -> result.fold(onSuccess = { value ->
            val sent = value.result
            val shown = current.selected?.takeIf { it.target == selected.target && it.threadId == selected.threadId }
            if (shown == null && drafts[selectionKey(selected)] == body) drafts.remove(selectionKey(selected))
            val threads = (listOf(sent.thread) + current.threads.filterNot { it.threadId == sent.thread.threadId })
                .sortedWith(compareByDescending<ServerThread> { it.latestWorkspaceEventSequence }.thenBy { it.threadId })
            publish(current.copy(busy = false, error = if (shown != null) null else current.error,
                selected = shown?.copy(threadId = sent.thread.threadId) ?: current.selected, threads = threads,
                messages = if (shown == null) current.messages else (current.messages + sent.message).distinctBy { it.messageId }.takeLast(WorkspaceStore.MAX_HISTORY_MESSAGES),
                draft = if (shown != null && current.draft == body) "" else current.draft, intents = value.intents))
        }, onFailure = {
            if (current.selected?.target == selected.target) fail(it)
            else publish(current.copy(busy = false))
            // A separate local read updates status; it never sends or infers a receipt from history.
            perform(epoch, { lane.snapshot(session.source) }, busy = false) { rows ->
                rows.onSuccess { intents -> publish(current.copy(intents = intents)) }
            }
        }) }
    }
    private fun submitFiles(session: ServerMemberSession, selected: ServerConversationSelection, body: String, files: WorkspaceFiles) {
        if (current.busy) return
        val direct = selected.target as? ServerMessageTarget.DirectMember
        if (selected.session != null || direct != null && actorKind(direct.memberId) == ServerActorKind.AI) {
            publish(current.copy(error = "conversation.files_target_unsupported")); return
        }
        val projected = files.legacyBody(body)
        if (current.intents.any { it.target == selected.target && it.files == files && it.body == projected &&
                it.state in setOf(ServerSendState.ATTEMPTING, ServerSendState.UNKNOWN) }) return
        val ticket = epoch
        val cacheIdentity = partition
        publish(current.copy(busy = true, error = null))
        scheduler.executeAppearance({
            if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed")
            if (!repository.supportsFiles(session)) throw ServerMemberException("server.files_unsupported")
            var intent = lane.begin(session.source, selected.target, projected, files = files, fileText = body,
                beforePersist = { candidate -> RemoteMediaPayloadCache.sending(payloadPort(session, ticket), candidate.files, candidate.mediaSources, candidate.mutationId,
                    RemoteMediaPayloadCache.scope("server", session.source.workspaceId, selected.threadId ?: "draft"), payloadJournal(session), requireNotNull(candidate.requestFingerprint)) })
            var attempted = false
            val sent = try {
                RemoteMediaPayloadCache.advance(payloadPort(session, ticket), intent.files, intent.mediaSources, intent.mutationId, "durable")
                repository.receipt(session, intent) ?: run {
                    val thread = repository.prepareFiles(session, intent)
                    if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed")
                    intent = lane.payloadPhase(intent, RemoteMediaPayloadCache.UPLOADING)
                    RemoteMediaPayloadCache.advance(payloadPort(session, ticket), intent.files, intent.mediaSources, intent.mutationId, "effect_started")
                    client.uploadFiles(session, intent, thread)
                    intent = lane.payloadPhase(intent, RemoteMediaPayloadCache.UPLOADED)
                    RemoteMediaPayloadCache.advance(payloadPort(session, ticket), intent.files, intent.mediaSources, intent.mutationId, "effect_complete")
                    if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed")
                    attempted = true
                    repository.sendFiles(session, intent)
                }
            } catch (failure: Exception) {
                val effect = if (attempted) failure else ServerMemberException(errorCode(failure), false, failure)
                runCatching { lane.failed(intent, effect) }
                runCatching { recoverPayloadCache(session, ticket) }; throw effect
            }
            lane.confirmed(intent, sent)
            runCatching { recoverPayloadCache(session, ticket) }
            repository.cachePublished(session, sent, cacheIdentity)
            SendProjection(sent, lane.snapshot(session.source))
        }, { result ->
            if (ticket != epoch || current.session != session) return@executeAppearance
            result.fold(onSuccess = { value ->
                val sent = value.result
                val same = current.selected == selected
                val messages = if (same) (current.messages + sent.message).distinctBy { it.messageId }.takeLast(WorkspaceStore.MAX_HISTORY_MESSAGES) else current.messages
                fileDrafts.remove(selectionKey(selected)); drafts.remove(selectionKey(selected))
                publish(current.copy(busy = false, error = null,
                    selected = if (same) selected.copy(threadId = sent.thread.threadId) else current.selected,
                    threads = (listOf(sent.thread) + current.threads.filterNot { it.threadId == sent.thread.threadId })
                        .sortedWith(compareByDescending<ServerThread> { it.latestWorkspaceEventSequence }.thenBy { it.threadId }),
                    messages = messages, draft = if (same && current.draft == body) "" else current.draft,
                    draftFiles = if (same && current.draftFiles == files) null else current.draftFiles, intents = value.intents))
            }, onFailure = { failure ->
                fail(failure)
                perform(ticket, { runCatching { recoverPayloadCache(session, ticket) }; lane.snapshot(session.source) }, busy = false) { rows -> rows.onSuccess { publish(current.copy(intents = it)) } }
            })
        }, { if (ticket == epoch) fail(ServerMemberException("remote.control_pool_busy")) })
    }
    fun sendSticker(prepared: WorkspacePreparedMedia) {
        val session = current.session ?: return
        val selected = current.selected?.takeIf { canCompose() } ?: return
        if (current.busy) return
        val content = WorkspaceHumanContent.build("", listOf(prepared))
        if (current.intents.any { it.target == selected.target && it.content == content && it.state in setOf(ServerSendState.ATTEMPTING, ServerSendState.UNKNOWN) }) return
        val ticket = epoch
        val cacheIdentity = partition
        publish(current.copy(busy = true, error = null))
        scheduler.executeAppearance({
            if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed")
            if (!repository.supportsContent(session)) throw ServerMemberException("server.media_unsupported")
            var intent = lane.begin(session.source, selected.target, WorkspaceContentProtocol.legacyBody(content.value()), content = content, media = listOf(prepared),
                beforePersist = { candidate -> RemoteMediaPayloadCache.sending(payloadPort(session, ticket), candidate.files, candidate.mediaSources, candidate.mutationId,
                    RemoteMediaPayloadCache.scope("server", session.source.workspaceId, selected.threadId ?: "draft"), payloadJournal(session), requireNotNull(candidate.requestFingerprint)) })
            var messageAttempted = false
            val result = try {
                RemoteMediaPayloadCache.advance(payloadPort(session, ticket), intent.files, intent.mediaSources, intent.mutationId, "durable")
                val receipt = repository.receipt(session, intent)
                if (receipt != null) receipt else {
                    val thread = repository.prepareContent(session, intent)
                    if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed")
                    intent = lane.payloadPhase(intent, RemoteMediaPayloadCache.UPLOADING)
                    RemoteMediaPayloadCache.advance(payloadPort(session, ticket), intent.files, intent.mediaSources, intent.mutationId, "effect_started")
                    client.uploadSticker(session, intent, thread)
                    intent = lane.payloadPhase(intent, RemoteMediaPayloadCache.UPLOADED)
                    RemoteMediaPayloadCache.advance(payloadPort(session, ticket), intent.files, intent.mediaSources, intent.mutationId, "effect_complete")
                    if (ticket != epoch || current.session != session) throw ServerMemberException("server_member.source_changed")
                    messageAttempted = true
                    repository.sendContent(session, intent)
                }
            } catch (failure: Exception) {
                val effect = if (messageAttempted) failure else ServerMemberException(errorCode(failure), false, failure)
                runCatching { lane.failed(intent, effect) }
                runCatching { recoverPayloadCache(session, ticket) }; throw effect
            }
            lane.confirmed(intent, result)
            runCatching { recoverPayloadCache(session, ticket) }
            repository.cachePublished(session, result, cacheIdentity)
            SendProjection(result, lane.snapshot(session.source))
        }, { result ->
            if (ticket != epoch || current.session != session) return@executeAppearance
            result.fold(onSuccess = { value ->
                val sent = value.result
                val same = current.selected == selected
                publish(current.copy(busy = false, error = null,
                    selected = if (same) selected.copy(threadId = sent.thread.threadId) else current.selected,
                    threads = (listOf(sent.thread) + current.threads.filterNot { it.threadId == sent.thread.threadId })
                        .sortedWith(compareByDescending<ServerThread> { it.latestWorkspaceEventSequence }.thenBy { it.threadId }),
                    messages = if (same) (current.messages + sent.message).distinctBy { it.messageId }.takeLast(WorkspaceStore.MAX_HISTORY_MESSAGES) else current.messages, intents = value.intents))
            }, onFailure = { failure ->
                fail(failure)
                perform(ticket, { runCatching { recoverPayloadCache(session, ticket) }; lane.snapshot(session.source) }, busy = false) { rows -> rows.onSuccess { publish(current.copy(intents = it)) } }
            })
        }, { if (ticket == epoch) fail(ServerMemberException("remote.control_pool_busy")) })
    }
    fun resolve(mutationId: String) {
        val session = current.session ?: return
        val intent = current.intents.singleOrNull { it.mutationId == mutationId && it.state == ServerSendState.UNKNOWN } ?: return
        if (current.busy) return
        val cacheIdentity = partition
        val ticket = epoch
        perform(ticket, {
            val result = repository.receipt(session, intent)
            if (result != null) { lane.resolved(intent, result)
                runCatching { recoverPayloadCache(session, ticket) }
                repository.cachePublished(session, result, cacheIdentity) }
            Pair(result, lane.snapshot(session.source))
        }) { result -> result.fold(onSuccess = {
            val error = if (current.selected?.target != intent.target) current.error
                else if (it.first == null) "server_member.receipt_unavailable" else null
            publish(current.copy(busy = false, error = error, intents = it.second))
        }, onFailure = {
            if (current.selected?.target == intent.target) fail(it)
            else publish(current.copy(busy = false))
        }) }
    }
    private data class SendProjection(val result: ServerMessageSendResult, val intents: List<ServerSendIntent>)
    private fun ServerThreadMembersPage?.orEmptyMembers() = this?.members.orEmpty()
    private fun <T> perform(ticket: Long, task: () -> T, rejected: () -> Unit = {}, busy: Boolean = true,
        complete: (Result<T>) -> Unit) {
        if (identity == null || ticket != epoch) { rejected(); return }
        if (busy) publish(current.copy(busy = true, error = null))
        scheduler.execute({
            if (ticket != epoch) throw ServerMemberException("server_member.source_changed")
            ServerMemberDiagnostics.stage("owner_operation", task)
        }, { result ->
            if (ticket == epoch && identity != null) complete(result) else rejected()
        }, {
            rejected()
            if (ticket == epoch) fail(ServerMemberException("server_member.request_discarded"))
        })
    }
    private fun errorCode(failure: Throwable) = (failure as? ServerMemberException)?.code ?: "server_member.operation_failed"
    private fun invalidatesSession(code: String) = code.contains("authentication") || code.contains("member_card") ||
        code.contains("session_invalid") || code.contains("client_owner_stale") || code.contains("tls_rejected") ||
        code.contains("scope") || code.contains("source_changed") || code.contains("response_invalid") || code.contains("response_binding_invalid")
    private fun invalidatesReadObservation(code: String) = invalidatesSession(code) || code in setOf(
        "remote.connection_failed", "remote.request_send_failed", "remote.response_receive_failed", "remote.session_expired",
        "server.policy_generation_changed", "server.membership_required", "remote.idempotency_response_invalid")
    private fun fail(failure: Throwable) {
        pollFailures = minOf(pollFailures + 1, 4)
        val code = errorCode(failure)
        if (invalidatesReadObservation(code)) readHealthy = false
        if (current.session != null && invalidatesSession(code)) maintenanceBlocked = true
        publish(current.copy(busy = false, error = code))
    }
    private fun publish(value: ServerMemberSnapshot) {
        if (value.busy && !current.busy) commandRevision++
        if (value.selected != current.selected || value.messages != current.messages || value.intents != current.intents) messageRevision++
        current = value.copy(revision = current.revision + 1, scopeEpoch = epoch)
        listeners.forEach { it() }
        schedulePoll()
    }
}
