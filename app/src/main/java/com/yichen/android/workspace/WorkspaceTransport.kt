package com.yichen.android.workspace

import android.os.Looper
import android.os.SystemClock
import android.graphics.BitmapFactory
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import java.security.KeyStore
import java.security.SecureRandom
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.util.Base64
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference
import javax.net.ssl.SNIHostName
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLException
import javax.net.ssl.SSLSocket
import javax.net.ssl.TrustManagerFactory

/** Outbound-only client. A locator is a TLS/raw-frame endpoint, never an HTTP URL. */
class WorkspaceTransport internal constructor(
    private val identity: WorkspaceIdentityPort,
    private val current: () -> Boolean,
    private val expectedNativeGeneration: Long?,
    internal val clientVersion: String = WorkspaceProtocol.CLIENT_VERSION,
    private val activationPermit: String? = null,
    private val tlsForChecks: ((WorkspaceLocator, JSONObject, Long) -> SSLSocket)? = null,
    private val appearancePort: WorkspaceAppearancePort? = null,
) : AutoCloseable {
    constructor(identity: WorkspaceIdentityPort, current: () -> Boolean) : this(identity, current, null)

    private val stateGate = Any()
    private val socket = AtomicReference<Socket?>(null)
    private var socketActivityMillis: Long? = null // Guarded by stateGate.
    private val epoch = AtomicLong(0)
    private val sessionHandle = AtomicReference<String?>(null)
    @Volatile private var session: JSONObject? = null
    private var connectedResult: JSONObject? = null
    private var connectedPeerInput: String? = null
    private var verifiedPeer: JSONObject? = null
    private var localCredential: JSONObject? = null
    private var connectedPeerId: String? = null
    private var connectedLocator: String? = null
    private var desiredTtl = WorkspaceProtocol.MAX_ONLINE_TTL_MS
    private var nativeGeneration = -1L
    private var failureObserver: ((JSONObject) -> Unit)? = null
    private var failureContext: JSONObject? = null
    private var pendingActivationPermit = activationPermit
    private var activationControlPinned = false
    private var appearanceBinding: AppearanceTransportBinding? = null
    private var pendingAppearanceRetirement: AppearanceTransportBinding? = null
    private var scopeStatusUnsupported = false
    @Volatile private var rosterUnsupported = false
    private var contentCapability: Boolean? = null
    private var filesCapability: Boolean? = null
    @Volatile private var presentationCapability: Boolean? = null

    /** Issued only by this transport from its current authenticated socket, never a locator DTO. */
    internal class AppearanceTransportBinding internal constructor(
        private val owner: WorkspaceTransport,
        internal val socket: SSLSocket,
        internal val handle: String,
        internal val transportEpoch: Long,
    ) {
        @Volatile private var cleanupSnapshot: String? = null
        fun isCurrent(): Boolean = owner.appearanceBindingCurrent(this)

        fun snapshotForNative(): String {
            val snapshot = owner.appearanceBindingSnapshot(this)
            cleanupSnapshot = JSONObject().put("session_handle", handle).put("transport_epoch", transportEpoch).toString()
            return snapshot.toString()
        }

        fun cleanupForNative(): String = cleanupSnapshot ?: throw WorkspaceException("workspace.appearance_transport_stale")
    }

    private fun appearanceBindingCurrent(binding: AppearanceTransportBinding): Boolean = synchronized(stateGate) {
        appearanceBinding === binding && current() && epoch.get() == binding.transportEpoch &&
            sessionHandle.get() == binding.handle && socket.get() === binding.socket && !binding.socket.isClosed &&
            clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION && session?.let(::sessionCurrent) == true
    }

    private fun appearanceBindingSnapshot(binding: AppearanceTransportBinding): JSONObject = synchronized(stateGate) {
        if (!appearanceBindingCurrent(binding)) throw WorkspaceException("workspace.scope_changed")
        val remote = binding.socket.remoteSocketAddress as? InetSocketAddress
            ?: throw WorkspaceException("workspace.locator_unreachable")
        val address = remote.address ?: throw WorkspaceException("workspace.locator_unreachable")
        if (remote.port !in 1..65535 || address.isAnyLocalAddress || address.isLoopbackAddress || address.isMulticastAddress)
            WorkspaceProtocol.fail("locator_forbidden")
        JSONObject().put("session_handle", binding.handle).put("transport_epoch", binding.transportEpoch)
            .put("remote_address", JSONObject().put("ip_octets", JSONArray(address.address.map { it.toInt() and 255 }))
                .put("port", remote.port).put("ipv6_scope_id", (address as? java.net.Inet6Address)?.scopeId ?: 0))
    }

    @Synchronized
    internal fun captureAppearanceTransportBinding(peer: JSONObject): AppearanceTransportBinding {
        background()
        val expectedEpoch = epoch.get()
        live(expectedEpoch)
        if (clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION || connectedPeerInput != WorkspaceProtocol.canonical(peer))
            WorkspaceProtocol.fail("incompatible")
        verifyLocalCredential(native("public_credential", JSONObject(), expectedEpoch))
        return synchronized(stateGate) {
            live(expectedEpoch)
            if (pendingAppearanceRetirement != null) throw WorkspaceException("workspace.appearance_cleanup_pending")
            val tls = socket.get() as? SSLSocket ?: throw WorkspaceException("workspace.disconnected")
            val handle = sessionHandle.get() ?: throw WorkspaceException("workspace.session_required")
            appearanceBinding?.takeIf { appearanceBindingCurrent(it) } ?: AppearanceTransportBinding(this, tls, handle, expectedEpoch).also {
                appearanceBinding = it
                try { it.snapshotForNative() } catch (failure: Exception) { appearanceBinding = null; throw failure }
            }
        }
    }

    @Synchronized internal fun observeFailures(observer: (JSONObject) -> Unit) { failureObserver = observer }

    private fun <T> observed(action: String?, block: () -> T): T {
        // A call may connect first; only its outer boundary reports the failure.
        if (failureContext != null) return block()
        val context = JSONObject().put("phase", "transport.failed")
        if (action != null) context.put("action", action)
        failureContext = context
        try { return block() }
        catch (error: Exception) {
            val failure = error as? WorkspaceException ?: translated(error, false)
            diagnosticText("error_code", failure.code, DIAGNOSTIC_CODE)
            context.put("outcome_unknown", failure.outcomeUnknown)
            try { failureObserver?.invoke(context) } catch (_: Throwable) { /* Observation cannot change traffic. */ }
            throw error
        } finally { failureContext = null }
    }

    private fun diagnosticText(key: String, value: Any?, pattern: Regex = DIAGNOSTIC_ID) {
        if (value is String && pattern.matches(value)) failureContext?.put(key, value)
    }

    private fun diagnosticSource(verified: JSONObject) {
        diagnosticText("source_device_id", verified.opt("device_id"))
        diagnosticText("source_workspace_id", verified.opt("workspace_id"))
    }

    private fun background() {
        if (Looper.myLooper() == Looper.getMainLooper()) throw WorkspaceException("workspace.background_thread_required")
    }

    private fun live(expectedEpoch: Long) {
        if (!current() || epoch.get() != expectedEpoch) throw WorkspaceException("workspace.scope_changed")
    }

    private fun native(operation: String, payload: JSONObject, expectedEpoch: Long, checkGeneration: Boolean = true): JSONObject {
        live(expectedEpoch)
        val result = try { identity.invoke(operation, payload) } catch (error: WorkspaceException) { throw error }
            catch (error: Exception) {
                val safeCode=error.message?.takeIf {it.matches(Regex("(?:workspace|identity)\\.[A-Za-z0-9_.]{1,128}"))}
                throw WorkspaceException(safeCode ?: "workspace.identity_unavailable", false, error)
            }
        try {
            live(expectedEpoch)
            if (result.opt("ok") == false) throw WorkspaceException(result.optString("error", "workspace.identity_unavailable"))
            if (result.has("_host_error")) throw WorkspaceException(result.getJSONObject("_host_error").optString("code", "workspace.identity_unavailable"))
            if (checkGeneration && WorkspaceProtocol.integer(result,"native_generation") != nativeGeneration) throw WorkspaceException("workspace.scope_changed")
        } catch (error: Exception) {
            if (operation == "session_open") (result.opt("session_handle") as? String)?.let(::retireHandle)
            throw error
        }
        return result
    }

    @Synchronized
    fun connect(peer: JSONObject, desiredOnlineTtlMillis: Long, freshHandshake: Boolean = false): JSONObject =
        observed("connect") { connectUnobserved(peer, desiredOnlineTtlMillis, freshHandshake) }

    private fun connectUnobserved(peer: JSONObject, desiredOnlineTtlMillis: Long, freshHandshake: Boolean): JSONObject {
        background()
        val capabilities = WorkspaceOriginProtocol.capabilities(clientVersion)
        if(desiredOnlineTtlMillis !in 1_000..WorkspaceProtocol.MAX_ONLINE_TTL_MS) throw WorkspaceException("workspace.presence_invalid")
        val ttlChanged=desiredTtl!=desiredOnlineTtlMillis
        desiredTtl=desiredOnlineTtlMillis
        var expectedEpoch=epoch.get()
        var reusing=false
        try {
            live(expectedEpoch)
            val peerInput=WorkspaceProtocol.canonical(peer)
            val cached=connectedResult
            if(!freshHandshake && !ttlChanged && cached!=null && sessionHandle.get()!=null && connectedPeerInput==peerInput &&
                session?.let(::sessionCurrent)==true) {
                reusing=true
                verifyLocalCredential(native("public_credential",JSONObject(),expectedEpoch))
                // verify_peer replaces the native peer handle; re-running it here would
                // invalidate the original runtime session. Exact input and pin stay fenced.
                val verified=verifiedPeer ?: throw WorkspaceException("workspace.session_required")
                diagnosticSource(verified)
                if(socket.get()==null) batchTls(WorkspaceProtocol.locator(WorkspaceProtocol.text(peer,"locator",512)),verified,expectedEpoch)
                return synchronized(stateGate) {live(expectedEpoch);JSONObject(cached.toString())}
            }
            close()
            expectedEpoch=epoch.get()
            live(expectedEpoch)
            val verified=native("verify_peer",JSONObject().put("peer",peer),expectedEpoch,false)
            diagnosticSource(verified)
            nativeGeneration=WorkspaceProtocol.integer(verified,"native_generation")
            if(expectedNativeGeneration!=null && nativeGeneration!=expectedNativeGeneration) throw WorkspaceException("workspace.scope_changed")
            val credential=native("public_credential",JSONObject(),expectedEpoch)
            if(WorkspaceProtocol.text(credential,"client_version")!=WorkspaceProtocol.CLIENT_VERSION ||
                WorkspaceProtocol.text(credential,"presentation_kind")!="client_only") throw WorkspaceException("workspace.incompatible")
            val rawLocator=WorkspaceProtocol.text(peer,"locator",512)
            val locator=WorkspaceProtocol.locator(rawLocator)
            val tls=batchTls(locator,verified,expectedEpoch)
            val hello=JSONObject().put("protocol_support",JSONObject().put("minimum",WorkspaceProtocol.version()).put("current",WorkspaceProtocol.version()))
                .put("trace",trace()).put("handshake_id",WorkspaceProtocol.id())
                .put("target_workspace_id",WorkspaceProtocol.text(verified,"workspace_id"))
                .put("person_id",WorkspaceProtocol.text(credential,"person_id")).put("device_id",WorkspaceProtocol.text(credential,"device_id"))
                .put("intent","trusted_device_authentication").put("requested_capabilities",JSONArray(capabilities))
                .put("client_nonce",nonce()).put("client_time_unix_ms",System.currentTimeMillis())
            val targeted=native("public_credential",JSONObject().put("peer_handle",verified.get("peer_handle")).put("hello",hello)
                .also {
                    if (clientVersion != WorkspaceProtocol.CLIENT_VERSION) it.put("client_version", clientVersion)
                    if (pendingActivationPermit != null) {
                        if (clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION) WorkspaceProtocol.fail("incompatible")
                        it.put("activation_permit", pendingActivationPermit)
                    }
                },expectedEpoch)
            if (WorkspaceProtocol.text(targeted,"client_version") != clientVersion) WorkspaceProtocol.fail("incompatible")
            WorkspaceProtocol.capabilities(targeted.optJSONArray("capabilities") ?: WorkspaceProtocol.fail("incompatible"), clientVersion)
            val presentation=JSONObject().put("kind","client_only").put("client_version",clientVersion)
                .put("person_id",credential.get("person_id")).put("device_id",credential.get("device_id"))
                .put("source_workspace_id",credential.get("source_workspace_id"))
                .put("identity_public_key",credential.get("identity_public_key")).put("device_public_key",credential.get("device_public_key"))
                .put("device_license_base64",credential.get("device_license_base64"))
                .put("client_credential",targeted.getJSONObject("client_credential"))
            val begin=JSONObject().put("kind","pdi_client_begin").put("client_version",clientVersion)
                .put("hello",hello).put("credential",presentation).put("desired_online_ttl_ms",desiredTtl)
            val challengeResponse=exchange(tls,begin,expectedEpoch)
            requireKind(challengeResponse,"pdi_client_challenge")
            WorkspaceProtocol.capabilities(challengeResponse.optJSONArray("capabilities") ?: WorkspaceProtocol.fail("incompatible"), clientVersion)
            val challenge=challengeResponse.optJSONObject("challenge") ?: WorkspaceProtocol.fail()
            val proof=native("challenge_proof",JSONObject().put("peer_handle",verified.get("peer_handle"))
                .put("hello",hello).put("challenge",challenge),expectedEpoch)
            val completion=JSONObject().put("hello",hello).put("challenge",challenge).put("proof",proof.get("proof"))
                .put("credential",presentation).put("desired_online_ttl_ms",desiredTtl)
            val response=exchange(tls,JSONObject().put("kind","pdi_client_complete").put("client_version",clientVersion)
                .put("completion",completion),expectedEpoch)
            if(response.optString("kind")=="personal_device_approval_pending") throw WorkspaceException("workspace.device_approval_pending")
            requireKind(response,"pdi_client_authenticated")
            val result=response.optJSONObject("result") ?: WorkspaceProtocol.fail()
            validateSession(result,verified,credential)
            val opened=native("session_open",JSONObject(result.toString()).put("peer_handle",verified.get("peer_handle"))
                .put("native_generation",nativeGeneration),expectedEpoch)
            val handle=WorkspaceProtocol.text(opened,"session_handle")
            val connected=JSONObject(result.toString()).put("session_handle",handle).put("native_generation",nativeGeneration)
                .put("client_version",clientVersion)
                .put("capabilities",result.getJSONObject("session").getJSONArray("granted_capabilities"))
            try {
                return synchronized(stateGate) {
                    live(expectedEpoch)
                    sessionHandle.set(handle)
                    session=JSONObject(result.getJSONObject("session").toString());verifiedPeer=verified;localCredential=credential
                    connectedPeerId=peer.optString("id",verified.getString("device_id"));connectedLocator=rawLocator
                    connectedPeerInput=peerInput;connectedResult=JSONObject(connected.toString())
                    pendingActivationPermit = null
                    connected
                }
            } catch(error:Exception) {retireHandle(handle);throw error}
        } catch(error:Exception) {
            val failure=translated(error,false)
            if(!reusing || invalidatesSession(failure.code)) close() else releaseSocket()
            throw failure
        }
    }

    private fun verifyLocalCredential(credential:JSONObject) {
        val original=localCredential ?: throw WorkspaceException("workspace.session_required")
        val fields=listOf("person_id","device_id","identity_public_key","device_public_key","source_workspace_id","native_principal_id")
        if(WorkspaceProtocol.integer(credential,"native_generation")!=nativeGeneration ||
            expectedNativeGeneration?.let {it!=nativeGeneration}==true ||
            fields.any {credential.opt(it)!=original.opt(it)}) throw WorkspaceException("workspace.scope_changed")
    }

    /** Native-prepared original envelope bytes are never reserialized by JSONObject. */
    @Synchronized
    internal fun exchangeAppearanceRecoveryQuery(binding: AppearanceTransportBinding, requestJson: String): JSONObject {
        background()
        if (!appearanceBindingCurrent(binding)) throw WorkspaceException("workspace.scope_changed")
        val request = JSONObject(requestJson)
        val payload = request.optJSONObject("payload") ?: WorkspaceProtocol.fail("request_invalid")
        if (request.opt("operation") != "pdi.appearance.transfer" || request.opt("effect") != "read_only" ||
            !request.isNull("idempotency") || payload.keys().asSequence().toSet() != setOf("action", "identity") ||
            payload.opt("action") != "query") WorkspaceProtocol.fail("request_invalid")
        return exchangeAppearanceControl(binding, requestJson)
    }

    /** Native-prepared original envelope bytes are never reserialized by JSONObject. */
    @Synchronized
    internal fun exchangeAppearanceControl(binding: AppearanceTransportBinding, requestJson: String): JSONObject = observed("pdi.appearance") {
        background()
        if (!appearanceBindingCurrent(binding)) throw WorkspaceException("workspace.scope_changed")
        val expectedEpoch = binding.transportEpoch
        var submitted = false
        var missingMediaQuery = false
        try {
            if (requestJson.toByteArray(Charsets.UTF_8).size > WorkspaceProtocol.MAX_FRAME_BYTES) WorkspaceProtocol.fail("frame_too_large")
            val request = JSONObject(requestJson)
            val state = session ?: throw WorkspaceException("workspace.session_required")
            val peer = verifiedPeer ?: throw WorkspaceException("workspace.session_required")
            val operation = WorkspaceProtocol.text(request, "operation", 128)
            if (operation !in setOf("pdi.appearance.transfer", "pdi.appearance.own_probe", "pdi.appearance.publish.part", "pdi.appearance.publish.commit", "pdi.conversation_media.transfer") ||
                request.opt("workspace_id") != peer.opt("workspace_id") ||
                request.optJSONObject("scope")?.let { it.keys().asSequence().toSet() != setOf("scope", "session_id") ||
                    it.opt("scope") != "session" || it.opt("session_id") != state.opt("session_id") } != false)
                WorkspaceProtocol.fail("source_mismatch")
            WorkspaceProtocol.requireVersion(request.getJSONObject("protocol_version"))
            val effect = WorkspaceProtocol.text(request, "effect", 32)
            if (effect !in setOf("read_only", "mutation")) WorkspaceProtocol.fail("request_invalid")
            val requestId = WorkspaceProtocol.text(request, "request_id", 256)
            val trace = request.getJSONObject("trace")
            fun validTrace(value: JSONObject): Boolean {
                fun hex(key: String, size: Int): Boolean {
                    val text = value.opt(key) as? String ?: return false
                    return text.length == size && text.all { it in '0'..'9' || it in 'a'..'f' } && text.any { it != '0' }
                }
                return hex("trace_id", 32) && hex("span_id", 16) && (value.isNull("parent_span_id") || hex("parent_span_id", 16))
            }
            if (!validTrace(trace)) WorkspaceProtocol.fail("request_invalid")
            if (operation == "pdi.conversation_media.transfer") failureContext?.put("action", operation)
            val authorize = native("appearance_authorize", JSONObject().put("session_handle", binding.handle), expectedEpoch)
            if (authorize.opt("authorized") != true) WorkspaceProtocol.fail("session_required")
            val messageId = WorkspaceProtocol.id()
            val frame = WorkspaceProtocol.encodeFrozenSessionFrame(messageId, requestJson)
            if (!appearanceBindingCurrent(binding)) throw WorkspaceException("workspace.scope_changed")
            submitted = effect == "mutation"
            val response = exchangeFrame(binding.socket, messageId, frame, expectedEpoch)
            if (response.opt("kind") == "failure") {
                val error = response.optJSONObject("error") ?: throw WorkspaceException("workspace.protocol_invalid", submitted)
                submitted = false
                remoteFailure(error, effect == "mutation", mediaTransfer = operation == "pdi.conversation_media.transfer")
            }
            if (response.opt("kind") != "session") WorkspaceProtocol.fail("incompatible")
            val result = response.getJSONObject("response")
            WorkspaceProtocol.requireVersion(result.getJSONObject("protocol_version"))
            val responseTrace = result.optJSONObject("trace") ?: WorkspaceProtocol.fail()
            if (!validTrace(responseTrace) || result.opt("request_id") != requestId || responseTrace.opt("trace_id") != trace.opt("trace_id") ||
                WorkspaceProtocol.integer(result, "server_time_unix_ms") <= 0) WorkspaceProtocol.fail()
            val outcome = result.getJSONObject("outcome")
            val expectedIdempotency = request.optJSONObject("idempotency")
            val actualIdempotency = result.optJSONObject("idempotency")
            if (effect == "read_only") {
                if (!request.isNull("idempotency") || !result.isNull("idempotency")) WorkspaceProtocol.fail()
            } else if (expectedIdempotency == null ||
                (actualIdempotency == null && (!result.isNull("idempotency") || outcome.opt("status") != "failed")) ||
                (actualIdempotency != null && (actualIdempotency.opt("key") != expectedIdempotency.opt("key") ||
                    actualIdempotency.opt("origin") !in setOf("executed", "reused")))) WorkspaceProtocol.fail()
            if (outcome.opt("status") == "failed") {
                val error = outcome.optJSONObject("error") ?: throw WorkspaceException("workspace.protocol_invalid", submitted)
                if (error.opt("trace_id") != trace.opt("trace_id")) WorkspaceProtocol.fail()
                if (operation == "pdi.conversation_media.transfer" && effect == "read_only" &&
                    request.optJSONObject("payload")?.opt("action") == "query" && error.opt("code") == "transfer.request_not_found" &&
                    listOf(error.opt("outcome_unknown"), error.optJSONObject("details")?.opt("outcome_unknown"),
                        error.optJSONObject("safe_params")?.opt("outcome_unknown")).none { it == true }) {
                    if (!appearanceBindingCurrent(binding)) throw WorkspaceException("workspace.scope_changed")
                    verifyLocalCredential(native("public_credential", JSONObject(), expectedEpoch))
                    // The original Query -> Enqueue branch must retain this authenticated binding.
                    missingMediaQuery = true
                }
                submitted = false
                remoteFailure(error, effect == "mutation", mediaTransfer = operation == "pdi.conversation_media.transfer")
            }
            if (outcome.opt("status") != "succeeded") WorkspaceProtocol.fail()
            val data = result.getJSONObject("outcome").getJSONObject("data")
            if (!appearanceBindingCurrent(binding)) throw WorkspaceException("workspace.scope_changed")
            verifyLocalCredential(native("public_credential", JSONObject(), expectedEpoch))
            data
        } catch (error: Exception) {
            val failure = translated(error, submitted)
            if (!missingMediaQuery || failure.code != "transfer.request_not_found" || failure.outcomeUnknown) {
                if (invalidatesSession(failure.code)) close() else releaseSocket()
            }
            throw failure
        }
    }

    private fun sessionCurrent(state:JSONObject):Boolean {
        val idle=WorkspaceProtocol.integer(state,"idle_expires_at_unix_ms")
        val absolute=WorkspaceProtocol.integer(state,"expires_at_unix_ms")
        return System.currentTimeMillis()<minOf(idle,absolute)
    }

    internal fun holdsSession(handle:String):Boolean = current() && sessionHandle.get()==handle && session!=null

    internal fun invalidateSession(code:String) {if(invalidatesSession(code)) close()}

    private fun batchTls(locator:WorkspaceLocator,peer:JSONObject,expectedEpoch:Long):SSLSocket {
        val tls=tlsForChecks?.invoke(locator,peer,expectedEpoch)?.also { checked ->
            synchronized(stateGate) {
                try {live(expectedEpoch);socket.set(checked)} catch(error:Exception) {checked.close();throw error}
            }
        } ?: openTls(locator,peer,expectedEpoch)
        recordSocketActivity(tls,expectedEpoch)
        return tls
    }

    private fun recordSocketActivity(tls: SSLSocket, expectedEpoch: Long) {
        synchronized(stateGate) {
            if (epoch.get() == expectedEpoch && socket.get() === tls) socketActivityMillis = SystemClock.elapsedRealtime()
        }
    }

    private fun refreshIndependentControlSocket(verified: JSONObject, expectedEpoch: Long): Long {
        if (activationControlPinned) return expectedEpoch
        val stale = synchronized(stateGate) {
            live(expectedEpoch)
            val tls = socket.get() as? SSLSocket ?: throw WorkspaceException("workspace.disconnected")
            tls.isClosed || socketActivityMillis?.let { SystemClock.elapsedRealtime() - it >= CONTROL_IDLE_REUSE_MS } == true
        }
        if (!stale) return expectedEpoch
        val locator = WorkspaceProtocol.locator(connectedLocator ?: throw WorkspaceException("workspace.session_required"))
        // No business frame was sent. Reopen pinned TLS without renewing the authenticated session.
        val reopenedEpoch = releaseSocket(expectedEpoch)
        verifyLocalCredential(native("public_credential", JSONObject(), reopenedEpoch))
        batchTls(locator, verified, reopenedEpoch)
        return reopenedEpoch
    }

    @Synchronized
    fun call(peer: JSONObject, operation: String, payload: JSONObject): JSONObject {
        if (operation == "scope_status" && scopeStatusUnsupported) {
            background()
            WorkspaceProtocol.validateRequest(operation, payload, clientVersion)
            throw WorkspaceException("workspace.operation_unsupported")
        }
        return observed(operation.takeIf { it in WorkspaceProtocol.OPERATIONS }?.let(::wireOperation)) {
            try { callUnobserved(peer, operation, payload) }
            catch (failure: WorkspaceException) {
                if (operation == "scope_status" && failure.code == "workspace.operation_unsupported") scopeStatusUnsupported = true
                throw failure
            }
        }
    }

    @Synchronized
    internal fun readRoster(peer: JSONObject): WorkspaceRoster? {
        if (clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION || rosterUnsupported) return null
        val operation = WorkspaceOriginProtocol.ROSTER_OPERATION
        return observed(wireOperation(operation)) {
            var roster: WorkspaceRoster? = null
            try {
                callUnobserved(peer, operation, JSONObject()) { roster = it }
                roster
            } catch (failure: WorkspaceException) {
                if (failure.code != "workspace.operation_unsupported") throw failure
                rosterUnsupported = true
                null
            }
        }
    }

    internal fun contentSupported(peer: JSONObject): Boolean {
        if (clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION) return false
        contentCapability?.let { return it }
        return try {
            WorkspaceContentProtocol.capabilities(call(peer, "content_capabilities", JSONObject()))
            true.also { contentCapability = it }
        } catch (failure: WorkspaceException) {
            if (failure.code != "workspace.operation_unsupported") throw failure
            false.also { contentCapability = it }
        }
    }

    internal fun filesSupported(peer: JSONObject): Boolean {
        if (clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION) return false
        filesCapability?.let { return it }
        return try { WorkspaceFilesProtocol.capabilities(call(peer, "file_capabilities_v1", JSONObject())); true.also { filesCapability = it } }
        catch (failure: WorkspaceException) {
            if (failure.code != "workspace.operation_unsupported") throw failure
            false.also { filesCapability = it }
        }
    }

    internal fun presentationSupported(peer: JSONObject): Boolean {
        if (clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION) return false
        presentationCapability?.let { return it }
        return try {
            WorkspacePresentationProtocol.capabilities(call(peer, WorkspacePresentationProtocol.CAPABILITIES, JSONObject()))
            true.also { presentationCapability = it }
        } catch (failure: WorkspaceException) {
            if (failure.code != "workspace.operation_unsupported") throw failure
            false.also { presentationCapability = it }
        }
    }

    internal fun presentationSession(): String? = sessionHandle.get()?.takeIf {
        presentationCapability == true && current() && session?.let(::sessionCurrent) == true && holdsSession(it)
    }

    private fun wireOperation(operation: String) =
        if (operation == WorkspaceOriginProtocol.KEEPALIVE_OPERATION) operation else "pdi.$operation"

    /** The stop evidence comes only from this original authenticated exchange. */
    @Synchronized
    internal fun prepareVersion3(peer: JSONObject, runtime: WorkspaceRuntimePort, settleAccepted: (String) -> Unit): String = observed("pdi.stop_accepting") {
        background()
        if (clientVersion != WorkspaceProtocol.CLIENT_VERSION) WorkspaceProtocol.fail("incompatible")
        val expectedEpoch = epoch.get()
        val handle = sessionHandle.get() ?: throw WorkspaceException("workspace.session_required")
        fun unchanged() {
            live(expectedEpoch)
            if (!holdsSession(handle) || connectedPeerInput != WorkspaceProtocol.canonical(peer))
                throw WorkspaceException("workspace.scope_changed")
        }
        activationControlPinned = true
        try {
            unchanged()
            val paused = runtime.invoke("activation_pause", JSONObject().put("session_handle", handle))
            unchanged()
            require(paused.keys().asSequence().toSet() == setOf("paused", "activation_handle") && paused.opt("paused") == true)
            val phase = workspaceString(paused, "activation_handle", 512)
            val stopped = callUnobserved(peer, "stop_accepting", JSONObject().put("accepting", false))
            unchanged()
            if (stopped.opt("accepting") != false) throw WorkspaceException("workspace.peer_stop_unconfirmed")
            settleAccepted(handle)
            unchanged()
            val permit = runtime.invoke("activation_prepare_v3", JSONObject().put("session_handle", handle)
                .put("activation_handle", phase).put("stop_response", JSONObject().put("accepting", false)))
            unchanged()
            require(permit.keys().asSequence().toSet() == setOf("activation_permit"))
            workspaceString(permit, "activation_permit", 512)
        } finally { activationControlPinned = false }
    }

    /** Only this authenticated TLS reload may seed the private ephemeral source seal. */
    @Synchronized
    internal fun captureIssuedSource(peer: JSONObject, issued: JSONObject, withContent: Boolean = false): JSONObject = observed("pdi.event_source") {
        WorkspaceOriginProtocol.issued(issued)
        captureSourceUnobserved(peer, issued.getJSONObject("delivery"), issued, withContent)
    }

    @Synchronized
    internal fun captureAcceptedSource(peer: JSONObject, delivery: JSONObject, withContent: Boolean = false): JSONObject = observed("pdi.event_source") {
        WorkspaceOriginProtocol.delivery(delivery)
        captureSourceUnobserved(peer, delivery, null, withContent)
    }

    private fun captureSourceUnobserved(peer: JSONObject, delivery: JSONObject, expectedIssued: JSONObject?, withContent: Boolean): JSONObject {
        if (clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION) WorkspaceProtocol.fail("incompatible")
        val content = if (withContent && contentSupported(peer)) callUnobserved(peer, "content_event_source_v1", JSONObject().put("delivery", delivery)) else null
        val reloaded = content?.getJSONObject("source") ?: callUnobserved(peer, "event_source", JSONObject().put("delivery", delivery))
        if (expectedIssued != null && WorkspaceProtocol.canonical(reloaded) != WorkspaceProtocol.canonical(expectedIssued))
            WorkspaceProtocol.fail("source_mismatch")
        val expectedEpoch = epoch.get()
        val credential = localCredential ?: throw WorkspaceException("workspace.session_required")
        val target = reloaded.getJSONObject("delivery").getJSONObject("target_source_ref")
        if (target.getString("software_id") != "beichen" || listOf("person_id", "device_id", "source_workspace_id")
                .any { target.get(it) != credential.get(it) }) WorkspaceProtocol.fail("source_mismatch")
        val handle = sessionHandle.get() ?: throw WorkspaceException("workspace.session_required")
        return try {
            native("capture_issued_source", JSONObject().put("session_handle", handle).put("issued", reloaded), expectedEpoch).also { captured ->
                content?.let { captured.put("content", it.get("content")).put("source", reloaded) }
            }
        } catch (error: Exception) {
            // The private bridge may finish after its caller times out. Retire
            // this session rather than reuse an unowned captured-source slot.
            close()
            throw translated(error, false)
        }
    }

    @Synchronized
    internal fun releaseIssuedSources(handles: JSONArray) {
        val expectedEpoch = epoch.get()
        val handle = sessionHandle.get() ?: return
        native("release_issued_sources", JSONObject().put("session_handle", handle).put("source_handles", handles), expectedEpoch)
    }

    private fun callUnobserved(peer: JSONObject, operation: String, input: JSONObject,
        onRoster: ((WorkspaceRoster) -> Unit)? = null): JSONObject {
        background()
        if(operation !in WorkspaceProtocol.OPERATIONS) throw WorkspaceException("workspace.operation_unsupported")
        val payload = if (operation == WorkspaceOriginProtocol.LIVE_POLL_OPERATION) JSONObject(WorkspaceProtocol.canonical(input)) else input
        WorkspaceProtocol.validateRequest(operation,payload,clientVersion)
        if(operation=="profile_publish" && !payload.isNull("avatar_data_url")) validateRaster(payload.getString("avatar_data_url"))
        var submitted=false
        try {
            val state=session
            val peerId=peer.optString("id",peer.optString("source_device_id"))
            if(state!=null && !sessionCurrent(state)) throw WorkspaceException("workspace.session_expired")
            if(state==null || connectedPeerId!=peerId || connectedLocator!=peer.optString("locator") ||
                connectedPeerInput!=WorkspaceProtocol.canonical(peer) || socket.get()==null) connect(peer,desiredTtl)
            val original = if (operation in setOf("file_publish_v1","content_publish_v1")) payload.getJSONObject("request") else payload
            if (operation in setOf("publish","file_publish_v1","content_publish_v1") && original.has("reply_to_message_id")) {
                val handle = sessionHandle.get() ?: throw WorkspaceException("workspace.session_required")
                if (!presentationSupported(peer)) throw WorkspaceException("workspace.reply_unsupported")
                if (!holdsSession(handle)) throw WorkspaceException("workspace.scope_changed")
            }
            var expectedEpoch=epoch.get()
            live(expectedEpoch)
            val authenticated=session ?: throw WorkspaceException("workspace.session_required")
            val verified=verifiedPeer ?: throw WorkspaceException("workspace.session_required")
            diagnosticSource(verified)
            val credential=native("public_credential",JSONObject(),expectedEpoch)
            verifyLocalCredential(credential)
            original.optJSONObject("author")?.let {author ->
                if(author.optString("actor_id")!=WorkspaceOriginProtocol.nativeHumanActor(credential,clientVersion) || author.optString("actor_kind")!="human" ||
                    author.optString("source_device_id")!=credential.getString("device_id") ||
                    author.optString("source_workspace_id")!=credential.getString("source_workspace_id")) throw WorkspaceException("workspace.author_mismatch")
                if(!author.isNull("avatar_data_url")) validateRaster(author.getString("avatar_data_url"))
            }
            if(!sessionCurrent(authenticated)) throw WorkspaceException("workspace.session_expired")
            val requestId=WorkspaceProtocol.id()
            val trace=trace()
            val sessionOperation = operation in OnlineSessionProtocol.operations
            val optionalOperation = sessionOperation || operation == "scope_status" ||
                operation == WorkspaceOriginProtocol.ROSTER_OPERATION || operation in WorkspacePresentationProtocol.operations ||
                operation in WorkspaceContentProtocol.operations || operation in WorkspaceFilesProtocol.operations
            val sourceWorkspace = verified.getString("workspace_id")
            if (sessionOperation) OnlineSessionProtocol.request(operation, payload, "personal", sourceWorkspace)
            val mutation=operation in WorkspaceProtocol.MUTATIONS
            val request=JSONObject().put("protocol_version",WorkspaceProtocol.version()).put("trace",trace)
                .put("request_id",requestId).put("workspace_id",verified.get("workspace_id"))
                .put("scope",JSONObject().put("scope","session").put("session_id",authenticated.get("session_id")))
                .put("operation",wireOperation(operation)).put("effect",if(mutation) "mutation" else "read_only")
                .put("client_time_unix_ms",System.currentTimeMillis()).put("payload",payload)
            diagnosticText("request_id", request.opt("request_id"))
            diagnosticText("trace_id", trace.opt("trace_id"))
            diagnosticText("span_id", trace.opt("span_id"))
            if(mutation) {
                val stable=when(operation) {
                    "publish", in OnlineSessionProtocol.mutations -> WorkspaceProtocol.text(payload,"mutation_id")
                    "content_publish_v1", "file_publish_v1" -> WorkspaceProtocol.text(payload.getJSONObject("request"),"mutation_id")
                    "ai_publish", "content_ai_publish_v1" -> WorkspaceProtocol.text(payload,"publication_id")
                    "profile_publish" -> "profile:"+credential.getString("device_id")+":"+WorkspaceProtocol.text(payload,"revision")
                    else -> WorkspaceProtocol.canonical(payload)
                }
                request.put("idempotency",JSONObject().put("key",WorkspaceProtocol.sha256(stable.toByteArray(Charsets.UTF_8)).take(32))
                    .put("request_fingerprint",WorkspaceProtocol.sha256(WorkspaceProtocol.canonical(payload).toByteArray(Charsets.UTF_8)))
                    .put("scope","pdi.$operation"))
            }
            val messageId=WorkspaceProtocol.id()
            val frame=WorkspaceProtocol.encodeFrame(WorkspaceProtocol.envelope(messageId,JSONObject().put("kind","session").put("request",request)))
            expectedEpoch=refreshIndependentControlSocket(verified,expectedEpoch)
            if(!sessionCurrent(authenticated)) throw WorkspaceException("workspace.session_expired")
            val tls=socket.get() as? SSLSocket ?: throw WorkspaceException("workspace.disconnected")
            live(expectedEpoch)
            submitted=mutation
            val response=exchangeFrame(tls,messageId,frame,expectedEpoch)
            if(response.optString("kind")=="failure") {
                val failure=response.optJSONObject("error") ?: throw WorkspaceException("workspace.protocol_invalid",mutation)
                submitted=false;remoteFailure(failure,mutation,optionalOperation)
            }
            if(response.optString("kind")!="session") WorkspaceProtocol.fail("incompatible")
            val result=response.optJSONObject("response") ?: WorkspaceProtocol.fail()
            WorkspaceProtocol.requireVersion(result.optJSONObject("protocol_version") ?: WorkspaceProtocol.fail())
            if(WorkspaceProtocol.text(result,"request_id")!=requestId || WorkspaceProtocol.canonical(result.optJSONObject("trace"))!=WorkspaceProtocol.canonical(trace)
                || WorkspaceProtocol.integer(result,"server_time_unix_ms")<=0) WorkspaceProtocol.fail()
            val outcome=result.optJSONObject("outcome") ?: WorkspaceProtocol.fail()
            if(outcome.optString("status")=="failed") {
                val failure=outcome.optJSONObject("error") ?: throw WorkspaceException("workspace.protocol_invalid",mutation)
                submitted=false;remoteFailure(failure,mutation,optionalOperation)
            }
            if(outcome.optString("status")!="succeeded") WorkspaceProtocol.fail()
            val data=outcome.optJSONObject("data") ?: WorkspaceProtocol.fail()
            if (sessionOperation) {
                if (operation == "session_list") {
                    if (result.has("idempotency") && !result.isNull("idempotency")) WorkspaceProtocol.fail()
                    OnlineSessionProtocol.page(payload, data, "personal", sourceWorkspace)
                } else {
                    val receipt = result.optJSONObject("idempotency") ?: WorkspaceProtocol.fail()
                    if (receipt.keys().asSequence().toSet() != setOf("key", "origin") ||
                        receipt.opt("key") != request.getJSONObject("idempotency").get("key") ||
                        receipt.opt("origin") !in setOf("executed", "reused")) WorkspaceProtocol.fail()
                    OnlineSessionProtocol.receipt(operation, payload, data, "personal", sourceWorkspace)
                }
            } else if (operation == WorkspaceOriginProtocol.ROSTER_OPERATION) {
                val roster = WorkspaceRoster.read(data, verified.getString("person_id"), verified.getString("device_id"), sourceWorkspace)
                onRoster?.invoke(roster)
            } else WorkspaceProtocol.validateResult(operation,payload,data,clientVersion)
            if (operation == WorkspaceOriginProtocol.LIVE_POLL_OPERATION) data.optJSONObject("event")?.let {
                if (it.get("workspace_id") != verified.get("workspace_id")) WorkspaceProtocol.fail("source_mismatch")
            }
            if (operation in setOf("relay_scopes", "scope_status", WorkspaceOriginProtocol.KEEPALIVE_OPERATION)) {
                val host = data.getJSONObject("host_source_ref")
                if (listOf("person_id", "device_id").any { host.get(it) != verified.get(it) } ||
                    host.get("source_workspace_id") != verified.get("workspace_id")) WorkspaceProtocol.fail("source_mismatch")
                val target = data.getJSONObject(if (operation == WorkspaceOriginProtocol.KEEPALIVE_OPERATION) "source_ref" else "target_source_ref")
                if (listOf("person_id", "device_id", "source_workspace_id").any { target.get(it) != credential.get(it) })
                    WorkspaceProtocol.fail("source_mismatch")
            }
            if(operation in setOf("ai_publish","ai_receipt","content_ai_publish_v1") && data.optString("status")=="published" &&
                (data.getString("source_workspace_id")!=verified.getString("workspace_id") || data.getString("source_device_id")!=verified.getString("device_id"))) WorkspaceProtocol.fail("source_mismatch")
            if(operation=="profile_publish" && (data.getString("source_device_id")!=credential.getString("device_id") ||
                data.getString("source_workspace_id")!=credential.getString("source_workspace_id"))) WorkspaceProtocol.fail("source_mismatch")
            live(expectedEpoch)
            verifyLocalCredential(native("public_credential",JSONObject(),expectedEpoch))
            return data
        } catch(error:Exception) {
            val failure=translated(error,submitted)
            if(invalidatesSession(failure.code)) close() else releaseSocket()
            throw failure
        }
    }

    private fun validateSession(result: JSONObject, peer: JSONObject, credential: JSONObject) {
        val allowed=setOf("session","source_device_id","source_workspace_id","accepted_online_ttl_ms","handshake_sequence")
        if(result.keys().asSequence().any {it !in allowed}) WorkspaceProtocol.fail("incompatible")
        if(WorkspaceProtocol.text(result,"source_device_id")!=peer.getString("device_id") ||
            WorkspaceProtocol.text(result,"source_workspace_id")!=peer.getString("workspace_id")) WorkspaceProtocol.fail("source_mismatch")
        if(WorkspaceProtocol.integer(result,"accepted_online_ttl_ms") !in 1_000..WorkspaceProtocol.MAX_ONLINE_TTL_MS ||
            WorkspaceProtocol.integer(result,"handshake_sequence")<=0) WorkspaceProtocol.fail("presence_invalid")
        val state=result.optJSONObject("session") ?: WorkspaceProtocol.fail()
        if(state.optString("kind")!="trusted_device" || state.optString("person_id")!=credential.getString("person_id") ||
            state.optString("device_id")!=credential.getString("device_id") || state.optString("workspace_id")!=peer.getString("workspace_id") ||
            !state.isNull("server_id") || !state.isNull("member_id")) WorkspaceProtocol.fail("session_binding_mismatch")
        WorkspaceProtocol.capabilities(state.optJSONArray("granted_capabilities") ?: WorkspaceProtocol.fail("incompatible"),clientVersion)
        WorkspaceProtocol.text(state,"session_id")
        if(!sessionCurrent(state)) WorkspaceProtocol.fail("session_expired")
    }

    private fun requireKind(response:JSONObject,kind:String) {
        if(response.optString("kind")=="failure") remoteFailure(response.getJSONObject("error"),false)
        if(response.optString("kind")!=kind || response.optString("client_version")!=clientVersion) WorkspaceProtocol.fail("incompatible")
    }

    private fun remoteFailure(error:JSONObject,mutation:Boolean,optionalObservation:Boolean=false,mediaTransfer:Boolean=false):Nothing {
        val remote=error.optString("code")
        diagnosticText("remote_error_code", error.opt("code"), DIAGNOSTIC_CODE)
        if (optionalObservation && remote == "remote.unsupported_operation")
            throw WorkspaceException("workspace.operation_unsupported")
        if (mediaTransfer && !mutation && remote == "transfer.request_not_found")
            throw WorkspaceException("transfer.request_not_found")
        val code=when(remote) {
            "remote.incompatible_version","remote.unsupported_operation","workspace.incompatible" -> "workspace.incompatible"
            "remote.session_expired" -> "workspace.session_expired"
            "remote.rate_limited", "workspace.rate_limited" -> "workspace.rate_limited"
            "workspace.device_approval_pending" -> remote
            "workspace.device_revoked","workspace.permission_denied" -> remote
            "conversation.target_offline", "conversation.files_target_unsupported", "conversation.file_not_found", "remote.capability_forbidden",
            "conversation.session_closed", "conversation.session_revision_conflict", "conversation.mutation_conflict",
            "conversation.not_found", "conversation.forbidden", "conversation.invalid_request",
            "workspace.source_mismatch", "workspace.business_unavailable", "workspace.access_denied",
            "workspace.invalid_request", "workspace.idempotency_conflict", "workspace.not_found" -> remote
            else -> "workspace.remote_rejected"
        }
        val noEffect=remote in setOf("remote.incompatible_version","remote.unsupported_operation","remote.session_expired",
            "remote.rate_limited","workspace.device_approval_pending","workspace.device_revoked","workspace.permission_denied",
            "conversation.target_offline", "conversation.files_target_unsupported", "conversation.file_not_found", "remote.capability_forbidden") ||
            (remote == "workspace.rate_limited" && !mutation)
        val details=error.optJSONObject("details")
        val safe=error.optJSONObject("safe_params")
        val effects=listOf(error.opt("outcome_unknown"),details?.opt("outcome_unknown"),safe?.opt("outcome_unknown"))
            .filterIsInstance<Boolean>()
        val unknown=when {
            effects.any {it} -> true
            effects.isNotEmpty() -> false
            else -> !noEffect
        }
        throw WorkspaceException(code,mutation && unknown)
    }

    private fun exchange(tls:SSLSocket,request:JSONObject,expectedEpoch:Long):JSONObject {
        val id=WorkspaceProtocol.id()
        return exchangeFrame(tls,id,WorkspaceProtocol.encodeFrame(WorkspaceProtocol.envelope(id,request)),expectedEpoch)
    }

    private fun exchangeFrame(tls:SSLSocket,id:String,frame:ByteArray,expectedEpoch:Long):JSONObject {
        live(expectedEpoch)
        val deadline=System.nanoTime()+TimeUnit.MILLISECONDS.toNanos(WorkspaceProtocol.IO_TIMEOUT_MS.toLong())
        // SSLSocket has no write timeout; closing it at the absolute budget also interrupts blocked writes.
        val timeout=DEADLINES.schedule({try{tls.close()}catch(_:Exception){}},WorkspaceProtocol.IO_TIMEOUT_MS.toLong(),TimeUnit.MILLISECONDS)
        try {
            WorkspaceProtocol.writeFrame(tls.outputStream,frame)
            val value=WorkspaceProtocol.readFrame(tls.inputStream) {
                live(expectedEpoch)
                val remaining=TimeUnit.NANOSECONDS.toMillis(deadline-System.nanoTime())
                if(remaining<=0) throw SocketTimeoutException("workspace.io_timeout")
                tls.soTimeout=remaining.coerceAtMost(WorkspaceProtocol.IO_TIMEOUT_MS.toLong()).coerceAtLeast(1).toInt()
            }
            live(expectedEpoch)
            return WorkspaceProtocol.unwrap(value,id).also { recordSocketActivity(tls,expectedEpoch) }
        } finally {timeout.cancel(false)}
    }

    private fun openTls(locator:WorkspaceLocator,peer:JSONObject,expectedEpoch:Long):SSLSocket {
        val expectedName=WorkspaceProtocol.text(peer,"expected_name")
        if(expectedName!="${WorkspaceProtocol.text(peer,"device_id")}.yichen.local") WorkspaceProtocol.fail("peer_binding_mismatch")
        val encoded=WorkspaceProtocol.text(peer,"tls_certificate_der_base64",100_000)
        val der=try{Base64.getUrlDecoder().decode(encoded)}catch(_:Exception){WorkspaceProtocol.fail("peer_certificate_invalid")}
        if(der.size>65_536 || WorkspaceProtocol.sha256(der)!=WorkspaceProtocol.text(peer,"tls_certificate_sha256")) WorkspaceProtocol.fail("peer_certificate_invalid")
        val certificate=CertificateFactory.getInstance("X.509").generateCertificate(ByteArrayInputStream(der)) as X509Certificate
        certificate.checkValidity()
        val store=KeyStore.getInstance(KeyStore.getDefaultType()).apply {load(null);setCertificateEntry("verified-peer",certificate)}
        val trust=TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm()).apply {init(store)}
        val context=SSLContext.getInstance("TLSv1.3").apply {init(null,trust.trustManagers,SecureRandom())}
        val started=System.nanoTime()
        val lookup=DNS.submit<List<InetAddress>> {InetAddress.getAllByName(locator.host).toList()}
        val addresses=try {lookup.get(WorkspaceProtocol.CONNECT_TIMEOUT_MS.toLong(),TimeUnit.MILLISECONDS)}
            catch(error:Exception){lookup.cancel(true);throw WorkspaceException("workspace.locator_unreachable",false,error)}
        if(addresses.isEmpty() || addresses.size>8 || addresses.any {it.isAnyLocalAddress || it.isLoopbackAddress || it.isMulticastAddress}) WorkspaceProtocol.fail("locator_forbidden")
        val tcp=Socket()
        socket.set(tcp)
        live(expectedEpoch)
        val remaining=(WorkspaceProtocol.CONNECT_TIMEOUT_MS-TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-started)).coerceAtLeast(1).toInt()
        // One resolved endpoint per explicit request. No hidden scanning or cross-target fallback.
        tcp.connect(InetSocketAddress(addresses.first(),locator.port),remaining)
        live(expectedEpoch)
        val tls=context.socketFactory.createSocket(tcp,expectedName,locator.port,true) as SSLSocket
        if(!socket.compareAndSet(tcp,tls)) {tls.close();throw WorkspaceException("workspace.scope_changed")}
        tls.enabledProtocols=arrayOf("TLSv1.3")
        tls.enableSessionCreation=true
        tls.soTimeout=WorkspaceProtocol.IO_TIMEOUT_MS
        tls.sslParameters=tls.sslParameters.apply {
            endpointIdentificationAlgorithm="HTTPS"
            serverNames=listOf(SNIHostName(expectedName))
            applicationProtocols=arrayOf(WorkspaceProtocol.ALPN)
        }
        val timeout=DEADLINES.schedule({try{tls.close()}catch(_:Exception){}},WorkspaceProtocol.IO_TIMEOUT_MS.toLong(),TimeUnit.MILLISECONDS)
        try {tls.startHandshake()} finally {timeout.cancel(false)}
        live(expectedEpoch)
        val leaf=tls.session.peerCertificates.firstOrNull() as? X509Certificate ?: WorkspaceProtocol.fail("peer_certificate_invalid")
        leaf.checkValidity()
        if(!leaf.encoded.contentEquals(der) || WorkspaceProtocol.sha256(leaf.encoded)!=peer.getString("tls_certificate_sha256") ||
            tls.session.protocol!="TLSv1.3" || tls.applicationProtocol!=WorkspaceProtocol.ALPN) WorkspaceProtocol.fail("tls_identity_mismatch")
        return tls
    }

    /** End a bounded TLS batch without retiring its native session or presence evidence. */
    fun releaseSocket() { releaseSocket(null) }

    private fun releaseSocket(expectedEpoch: Long?): Long {
        val retired=synchronized(stateGate) {
            expectedEpoch?.let(::live)
            val nextEpoch=epoch.incrementAndGet()
            val binding=appearanceBinding
            if (binding != null && appearancePort != null) pendingAppearanceRetirement=binding
            appearanceBinding=null
            socketActivityMillis=null
            Triple(socket.getAndSet(null),binding,nextEpoch)
        }
        try {retired.first?.close()} catch(_:Exception) {}
        retired.second?.let(::retireAppearance)
        return retired.third
    }

    override fun close() {
        val retired=synchronized(stateGate) {
            epoch.incrementAndGet()
            val binding=appearanceBinding
            if (binding != null && appearancePort != null) pendingAppearanceRetirement=binding
            val value=Triple(socket.getAndSet(null),sessionHandle.getAndSet(null),binding)
            socketActivityMillis=null
            session=null;verifiedPeer=null;localCredential=null;connectedPeerId=null;connectedLocator=null;contentCapability=null;filesCapability=null;presentationCapability=null
            rosterUnsupported = false
            appearanceBinding=null
            connectedResult=null;connectedPeerInput=null
            value
        }
        try {retired.first?.close()} catch(_:Exception) {}
        if (retired.third != null || retired.second != null) enqueueCleanup {
            // One original-lane job, so a queue of one cannot discard the
            // session cleanup merely because endpoint cleanup was queued first.
            retired.third?.let(::retireAppearanceNow)
            retired.second?.let(::retireHandleNow)
        }
    }

    private fun retireAppearance(binding: AppearanceTransportBinding) {
        if (Looper.myLooper() == Looper.getMainLooper()) enqueueCleanup { retireAppearanceNow(binding) }
        else retireAppearanceNow(binding)
    }

    private fun retireAppearanceNow(binding: AppearanceTransportBinding) {
        val port=appearancePort ?: return
        try {
            val reply=port.transport(binding,true)
            require(reply.opt("retired") == true)
            synchronized(stateGate) { if (pendingAppearanceRetirement === binding) pendingAppearanceRetirement=null }
        } catch (_: Exception) { /* Original pending material remains until an actual matching acknowledgement. */ }
    }

    private fun retireHandle(handle:String) {
        // Native cleanup may wait for its host lane; it must never block socket deadlines.
        enqueueCleanup { retireHandleNow(handle) }
    }

    private fun retireHandleNow(handle:String) {
        try {
            val result=appearancePort?.closeSession(handle) ?: identity.invoke("session_close",JSONObject().put("session_handle",handle))
            if (result.opt("closed") == true) synchronized(stateGate) {
                if (pendingAppearanceRetirement?.handle == handle) pendingAppearanceRetirement=null
            }
        } catch(_:Exception) {}
    }

    private fun enqueueCleanup(cleanup: () -> Unit) {
        try { CLEANUP.execute { cleanup() } }
        catch (_: RejectedExecutionException) {
            // No synchronous UI fallback and no invented retirement receipt.
            try { failureObserver?.invoke(JSONObject().put("phase","cleanup.rejected").put("error_code","workspace.cleanup_queue_full")) }
            catch (_: Exception) { /* Diagnostics must not change traffic or cleanup ownership. */ }
        }
    }

    private fun translated(error:Exception,submitted:Boolean):WorkspaceException {
        if(error is WorkspaceException) return WorkspaceException(error.code,error.outcomeUnknown || submitted,error)
        val code=when(error) {
            is SocketTimeoutException -> "workspace.timeout"
            is SSLException, is java.security.cert.CertificateException -> "workspace.tls_rejected"
            is org.json.JSONException -> "workspace.protocol_invalid"
            else -> "workspace.connection_failed"
        }
        return WorkspaceException(code,submitted,error)
    }

    private fun trace()=JSONObject().put("trace_id",WorkspaceProtocol.id()).put("span_id",WorkspaceProtocol.id().take(16))
    private fun nonce()=ByteArray(32).also{SecureRandom().nextBytes(it)}.joinToString(""){"%02x".format(it)}

    private fun validateRaster(data:String) {
        if(data.length>44_000) WorkspaceProtocol.fail("avatar_invalid")
        val marker=data.indexOf(',')
        if(marker<=0) WorkspaceProtocol.fail("avatar_invalid")
        val mime=when(data.substring(0,marker)) {
            "data:image/png;base64" -> "image/png"
            "data:image/jpeg;base64" -> "image/jpeg"
            "data:image/webp;base64" -> "image/webp"
            else -> WorkspaceProtocol.fail("avatar_invalid")
        }
        val raw=data.substring(marker+1)
        if(raw.length%4!=0 || !raw.matches(Regex("[A-Za-z0-9+/]*={0,2}"))) WorkspaceProtocol.fail("avatar_invalid")
        val bytes=try{Base64.getDecoder().decode(raw)}catch(_:Exception){WorkspaceProtocol.fail("avatar_invalid")}
        if(bytes.size !in 1..32_768) WorkspaceProtocol.fail("avatar_invalid")
        val bounds=BitmapFactory.Options().apply{inJustDecodeBounds=true}
        BitmapFactory.decodeByteArray(bytes,0,bytes.size,bounds)
        if(bounds.outMimeType!=mime || bounds.outWidth !in 1..128 || bounds.outHeight !in 1..128) WorkspaceProtocol.fail("avatar_invalid")
    }

    companion object {
        // A Personal Host closes control TLS after 15 seconds idle. Leave time for the next frame to reach it.
        private const val CONTROL_IDLE_REUSE_MS = 12_000L
        private val DIAGNOSTIC_ID = Regex("[A-Za-z0-9_-]{1,256}")
        private val DIAGNOSTIC_CODE = Regex("(?:(?:workspace|remote|identity|mobile|xingshi)\\.[A-Za-z0-9_.-]{1,128}|transfer\\.request_not_found|conversation\\.(?:target_offline|files_target_unsupported|file_not_found|session_closed|session_revision_conflict|mutation_conflict|not_found|forbidden|invalid_request))")
        private fun invalidatesSession(code:String):Boolean = code.startsWith("identity.") || code in setOf(
            "workspace.scope_changed", "workspace.identity_unavailable", "workspace.session_required",
            "workspace.session_expired", "workspace.session_handle_stale", "workspace.peer_handle_stale",
            "workspace.session_binding_mismatch", "workspace.peer_binding_mismatch", "workspace.source_mismatch",
            "workspace.peer_root_mismatch", "workspace.peer_signature_invalid", "workspace.peer_license_invalid",
            "workspace.peer_certificate_rotation_required", "workspace.peer_certificate_invalid",
            "workspace.device_revoked", "workspace.permission_denied", "workspace.incompatible",
            "workspace.presence_sequence_invalid",
        )
        private val DNS=ThreadPoolExecutor(1,1,0,TimeUnit.MILLISECONDS,ArrayBlockingQueue(1),{run -> Thread(run,"pdi-dns").apply{isDaemon=true}},ThreadPoolExecutor.AbortPolicy())
        private val DEADLINES=java.util.concurrent.ScheduledThreadPoolExecutor(1){run -> Thread(run,"pdi-io-budget").apply{isDaemon=true}}.apply{removeOnCancelPolicy=true}
        // An obsolete handle is scope-fenced and replaced on the next open, so saturated cleanup can be dropped.
        private val CLEANUP=ThreadPoolExecutor(1,1,30,TimeUnit.SECONDS,ArrayBlockingQueue(1),{run -> Thread(run,"pdi-session-cleanup").apply{isDaemon=true}},ThreadPoolExecutor.AbortPolicy()).apply{allowCoreThreadTimeOut(true)}
    }
}
