package com.yichen.android

import android.app.Instrumentation
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.CancellationSignal
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.provider.DocumentsContract
import com.chaquo.python.Python
import org.json.JSONObject
import java.io.File
import java.nio.file.Files
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

internal object Verification022Saf {
    private const val ASSET = "verification_022_saf.py"
    private val benchName = Regex("PhoneOperationBench-[a-f0-9]{32}")
    private const val AUTHORITY = "com.android.externalstorage.documents"
    private const val SESSION = "verification-022-saf"
    private const val BINDING = "verification-022-saf"
    private const val FIRST = "first.txt"
    private const val RECOVERY = "recovery.txt"
    private const val TEXT = "Yichen 0.2.2 SAF fixture\n"
    private val fixtureFiles = setOf(FIRST, RECOVERY)

    fun run(instrumentation: Instrumentation, host: MainActivity): JSONObject {
        val started = now()
        var phase = "instrumentation_guard"
        var privateRoot: File? = null
        var tree: Uri? = null
        var ownFolder: Uri? = null
        var port: Port? = null
        var cases = JSONObject()
        var reason: String? = null
        var ownedFolderCleaned = true
        var privateRootCleaned = true
        var grantsUnchanged = false
        try {
            check(Looper.myLooper() != Looper.getMainLooper())
            check(Build.HARDWARE in setOf("ranchu", "goldfish"))
            check(instrumentation.targetContext.packageName == host.packageName)
            phase = "fixture_grant"
            val selected = selectFixture(host)
            tree = selected.first
            val source = selected.second
            val rootDocument = Uri.parse(source.key)
            val name = "Yichen022Saf-" + UUID.randomUUID().toString().replace("-", "")
            val expectedFolder = childUri(tree, rootDocument, name)
            phase = "create_fixture_child"
            val created = DocumentsContract.createDocument(host.contentResolver, rootDocument,
                DocumentsContract.Document.MIME_TYPE_DIR, name)
            if (created != expectedFolder) {
                ownedFolderCleaned = created == null
                error("fixture_creation_unconfirmed")
            }
            ownFolder = created
            val native = Port(host, tree, expectedFolder)
            port = native
            phase = "isolated_python_fixture"
            val temporary = Files.createTempDirectory(host.cacheDir.toPath(), "verification-022-saf-").toFile()
            privateRoot = temporary
            val asset = File(temporary, ASSET)
            instrumentation.context.assets.open(ASSET).use { input ->
                val bytes = input.readBytes()
                check(bytes.size in 1..32768)
                asset.writeBytes(bytes)
            }
            val isolated = File(temporary, "documents")
            check(isolated.mkdir())
            val library = File(host.applicationInfo.nativeLibraryDir, "libyichen_identity_bridge.so")
            check(library.isFile && Python.isStarted())
            phase = "python_workspace_documents"
            val script = Python.getInstance().getModule("runpy").callAttr("run_path", asset.absolutePath)
            cases = JSONObject(script.callAttr("get", "run").callAttr("__call__",
                isolated.absolutePath, library.absolutePath, native).toString())
        } catch (_: Exception) {
            reason = phase
        } finally {
            val drained = port?.finishSlowOpen() ?: true
            if (ownFolder != null && tree != null) {
                ownedFolderCleaned = drained && removeFixture(host, tree, ownFolder)
                grantsUnchanged = hasGrant(host, tree)
            }
            privateRootCleaned = privateRoot?.let { runCatching { it.deleteRecursively() }.getOrDefault(false) } ?: true
        }
        for (name in listOf("B1", "B2")) {
            if (!cases.has(name)) cases.put(name, JSONObject().put("passed", false)
                .put("elapsed_ms", JSONObject.NULL).put("counts", JSONObject())
                .put("reason", reason ?: "case_not_reported"))
        }
        return JSONObject().put("test_only", true)
            .put("passed", cases.getJSONObject("B1").optBoolean("passed") &&
                cases.getJSONObject("B2").optBoolean("passed") && ownedFolderCleaned &&
                privateRootCleaned && grantsUnchanged)
            .put("elapsed_ms", millis(now() - started))
            .put("scope", "isolated_production_saf_and_workspace_document_delivery")
            .put("mobile_workspace_storage_owner", false)
            .put("real_slow_provider", false)
            .put("fixture_grant_still_read_write", grantsUnchanged)
            .put("synthetic_saf_child_removed", ownedFolderCleaned)
            .put("private_fixture_removed", privateRootCleaned)
            .put("cases", cases)
    }

    private fun selectFixture(context: Context): Pair<Uri, AuthorizedDocumentProvider.Node> {
        val candidates = context.contentResolver.persistedUriPermissions.mapNotNull { permission ->
            val uri = permission.uri
            if (!permission.isReadPermission || !permission.isWritePermission || uri.scheme != "content" ||
                uri.authority != AUTHORITY || !DocumentsContract.isTreeUri(uri)) return@mapNotNull null
            val id = DocumentsContract.getTreeDocumentId(uri)
            val label = id.substringAfter(':').substringAfterLast('/')
            if (!benchName.matches(label)) return@mapNotNull null
            val root = DocumentsContract.buildDocumentUriUsingTree(uri, id)
            val node = provider(context, uri, CancellationSignal()).describeUri(root)
            if (node.name != label || node.key != root.toString() || !node.directory || !node.create)
                return@mapNotNull null
            uri to node
        }
        return candidates.single()
    }

    private fun hasGrant(context: Context, tree: Uri) = runCatching {
        context.contentResolver.persistedUriPermissions.any { it.uri == tree && it.isReadPermission && it.isWritePermission }
    }.getOrDefault(false)

    private fun childUri(tree: Uri, parent: Uri, name: String) = DocumentsContract.buildDocumentUriUsingTree(tree,
        DocumentsContract.getDocumentId(parent).trimEnd('/') + "/" + name)

    private fun provider(context: Context, tree: Uri, signal: CancellationSignal, active: () -> Unit = {}) =
        MobileSafAuthorizedDocuments(context, tree, signal, { signal.throwIfCanceled(); active() },
            {}, {}, { close -> close() }, emptyList())

    private fun removeFixture(context: Context, tree: Uri, folder: Uri): Boolean = runCatching {
        val provider = provider(context, tree, CancellationSignal())
        val parent = provider.describeUri(folder)
        val allowed = fixtureFiles.associateBy { childUri(tree, folder, it).toString() }
        val children = provider.children(parent)
        if (!children.all { !it.directory && allowed[it.key] == it.name }) return@runCatching false
        if (!children.all { provider.delete(it) }) return@runCatching false
        provider.delete(parent)
    }.getOrDefault(false)

    private fun now() = SystemClock.elapsedRealtimeNanos()
    private fun millis(nanos: Long) = nanos / 1_000_000.0

    // This port only accepts the two generated fixture names, even if the Python caller is changed.
    class Port(private val context: Context, private val tree: Uri, private val folder: Uri) {
        private data class Metric(var calls: Int = 0, var nanos: Long = 0)
        private val metrics = mutableMapOf<String, Metric>()
        private val providerChecks = AtomicLong()
        private val slowArmed = AtomicBoolean()
        private val entered = AtomicLong()
        private val cancelRequested = AtomicLong()
        private val signalCancelled = AtomicLong()
        private val observedReturn = AtomicLong()
        private val released = CountDownLatch(1)
        private val openReturned = CountDownLatch(1)

        private inline fun <T> measure(key: String, work: () -> T): T {
            val start = now()
            try { return work() }
            finally {
                synchronized(metrics) {
                    val metric = metrics.getOrPut(key) { Metric() }
                    metric.calls++
                    metric.nanos += now() - start
                }
            }
        }

        fun metricsJson(): String = synchronized(metrics) {
            JSONObject().put("provider_active_check_calls", providerChecks.get()).also { result ->
                for ((key, metric) in metrics) result.put(key,
                    JSONObject().put("calls", metric.calls).put("elapsed_ms", millis(metric.nanos)))
            }.toString()
        }

        fun newDocumentCancellation() = CancellationSignal()

        private fun requireScope(session: String, generation: Long) {
            require(session == SESSION && generation == 1L)
        }

        private fun fixtureUri(path: String): Uri {
            require(path in fixtureFiles)
            return childUri(tree, folder, path)
        }

        private fun description(node: AuthorizedDocumentProvider.Node, path: String) = JSONObject()
            .put("binding_id", BINDING).put("path", path).put("uri", node.key)
            .put("parent_uri", folder.toString()).put("name", node.name)
            .put("size_bytes", node.size ?: JSONObject.NULL).put("last_modified", node.modified ?: JSONObject.NULL)

        @JvmOverloads
        fun documentCallJson(session: String, generation: Long, operation: String, arguments: String,
            cancellation: CancellationSignal = CancellationSignal()): String {
            val supportedOperation = operation.takeIf { it in setOf("status", "create_text", "describe") } ?: "denied"
            return measure(supportedOperation + "_bridge") {
                try {
                    requireScope(session, generation)
                    require(arguments.length <= 2048)
                    val request = JSONObject(arguments)
                    val provider = provider(context, tree, cancellation) { providerChecks.incrementAndGet() }
                    val value = when (supportedOperation) {
                        "status" -> {
                            require(request.length() == 0)
                            provider.checkCurrent()
                            JSONObject().put("state", "ready").put("binding_id", BINDING)
                        }
                        "create_text" -> {
                            require(request.length() == 3 && request.getString("binding_id") == BINDING)
                            val path = request.getString("path")
                            val expectedUri = fixtureUri(path)
                            require(request.getString("text") == TEXT)
                            val parent = provider.describeUri(folder)
                            val files = MobileAuthorizedDocuments(provider, folder.toString())
                            val result = files.create(MobileAuthorizedDocuments.Target(parent, null, emptyList()),
                                path, TEXT, false)
                            require(result.node?.key == expectedUri.toString())
                            result.data
                        }
                        "describe" -> {
                            require(request.length() == 2 && request.getString("binding_id") == BINDING)
                            val path = request.getString("path")
                            val uri = fixtureUri(path)
                            val node = measure("describe_saf") { provider.describeUri(uri) }
                            require(!node.directory && node.name == path && node.key == uri.toString())
                            description(node, path)
                        }
                        else -> error("fixture_scope_denied")
                    }
                    JSONObject().put("ok", true).put("data", value).toString()
                } catch (failure: AuthorizedDocumentFailure) {
                    JSONObject().put("ok", false).put("error_code", "mobile.documents." + failure.code)
                        .put("outcome_unknown", failure.uncertain).toString()
                } catch (_: Exception) {
                    JSONObject().put("ok", false).put("error_code", "mobile.documents.fixture_unavailable")
                        .put("outcome_unknown", supportedOperation == "create_text").toString()
                }
            }
        }

        fun openWorkspaceDocument(session: String, generation: Long, binding: String, path: String,
            uri: String, signal: CancellationSignal): ParcelFileDescriptor = measure("open_bridge") {
            requireScope(session, generation)
            val expected = fixtureUri(path)
            require(binding == BINDING && uri == expected.toString())
            if (slowArmed.compareAndSet(true, false)) {
                require(path == FIRST)
                signal.setOnCancelListener { signalCancelled.compareAndSet(0L, now()) }
                entered.set(now())
                try {
                    // Deliberately stall before the resolver, not in the real document provider.
                    released.await(3, TimeUnit.SECONDS)
                    signal.throwIfCanceled()
                    error("controlled_open_not_cancelled")
                } finally {
                    signal.setOnCancelListener(null)
                    openReturned.countDown()
                }
            }
            val provider = provider(context, tree, signal) { providerChecks.incrementAndGet() }
            val node = measure("open_reproof_saf") { provider.describeUri(expected) }
            require(node.key == uri && !node.directory && node.name == path)
            measure("open_resolver") { checkNotNull(context.contentResolver.openFileDescriptor(expected, "r", signal)) }
        }

        fun armSlowOpen() {
            check(entered.get() == 0L && released.count == 1L && slowArmed.compareAndSet(false, true))
        }

        fun shouldCancelSlowOpen(): Boolean {
            val started = entered.get()
            if (started == 0L || now() - started < 100_000_000L) return false
            cancelRequested.compareAndSet(0L, now())
            return true
        }

        fun slowOpenStillHeld(): Boolean {
            observedReturn.compareAndSet(0L, now())
            return entered.get() != 0L && openReturned.count == 1L
        }

        fun finishSlowOpen(): Boolean {
            slowArmed.set(false)
            released.countDown()
            return entered.get() == 0L || openReturned.await(1, TimeUnit.SECONDS)
        }

        fun slowOpenJson(): String {
            val start = entered.get()
            val requested = cancelRequested.get()
            val cancelled = signalCancelled.get()
            val done = observedReturn.get()
            return JSONObject().put("entered", start != 0L).put("native_returned", openReturned.count == 0L)
                .put("cancel_signal_received", cancelled != 0L)
                .put("open_to_request_ms", if (requested != 0L && start != 0L) millis(requested - start) else JSONObject.NULL)
                .put("request_to_signal_ms", if (cancelled != 0L && requested != 0L) millis(cancelled - requested) else JSONObject.NULL)
                .put("request_to_caller_return_ms", if (done != 0L && requested != 0L) millis(done - requested) else JSONObject.NULL)
                .toString()
        }
    }
}
