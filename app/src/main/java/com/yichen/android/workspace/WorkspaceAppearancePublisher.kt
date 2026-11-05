package com.yichen.android.workspace

import android.os.SystemClock
import com.yichen.android.MobilePixelSource
import org.json.JSONObject

/** One bounded pass on the existing workspace worker, not a task or retry queue. */
internal object WorkspaceAppearancePublisher {
    const val WORK_BUDGET_MS = 75_000L

    internal sealed class Result {
        object Published : Result()
        object Stopped : Result()
        data class Continue(val cursor: Cursor) : Result()
    }

    /** Only native handles/checkpoints survive a socket release, never its binding. */
    internal class Cursor(val source: MobilePixelSource, val nativeGeneration: Long, val sourceRef: String,
        val contentVersion: String, val sessionHandle: String, val publicationHandle: String,
        val partCount: Int, var nextPart: Int, var probed: Boolean, var missing: List<String>?) {
        var task: Task? = null
    }

    internal class Task(val assetId: String, val handle: String) {
        var staged = false
    }

    fun publish(link: WorkspaceTransport, peer: JSONObject, port: WorkspaceAppearancePort,
        deadline: Long = SystemClock.elapsedRealtime() + WORK_BUDGET_MS, continuation: Cursor? = null,
        selected: MobilePixelSource? = null, current: () -> Boolean): Result {
        fun controlTime() = SystemClock.elapsedRealtime() + WorkspaceProtocol.IO_TIMEOUT_MS <= deadline
        if (link.clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION || !current() || !controlTime()) return Result.Stopped
        val binding = link.captureAppearanceTransportBinding(peer)
        check(current() && binding.isCurrent()) { "workspace.scope_changed" }
        if (continuation != null && (binding.handle != continuation.sessionHandle || !continuation.source.current())) return Result.Stopped
        port.transport(binding,false)
        val recovery = port.prepareRecovery(binding)
        if (recovery.opt("available") == true) {
            check(current() && binding.isCurrent()) { "workspace.scope_changed" }
            if (recovery.opt("query_available") == true) {
                val response = link.exchangeAppearanceRecoveryQuery(binding,
                    workspaceString(recovery,"request_json",WorkspaceProtocol.MAX_FRAME_BYTES))
                check(current() && binding.isCurrent()) { "workspace.scope_changed" }
                port.decodeRecovery(binding,workspaceString(recovery,"prepared_handle",256),response)
                check(current() && binding.isCurrent()) { "workspace.scope_changed" }
            }
            return Result.Stopped
        }
        val source = continuation?.source ?: selected ?: port.selectedSource() ?: return Result.Stopped
        fun live() = current() && source.current() && binding.isCurrent()
        check(live()) { "workspace.scope_changed" }
        val cursor = continuation ?: run {
            val summary = port.invoke(binding,source,"capture",JSONObject())
            check(live()) { "workspace.scope_changed" }
            if (summary.opt("published") == true) return Result.Published
            if (!summary.isNull("pending_request_id")) throw WorkspaceException("transfer.effect_uncertain",true)
            Cursor(source, workspaceLong(summary,"native_generation"), WorkspaceProtocol.canonical(summary.getJSONObject("source_ref")),
                workspaceString(summary,"content_version",64), binding.handle, workspaceString(summary,"publication_handle",256),
                workspaceLong(summary,"part_count").toInt(), workspaceLong(summary,"next_part").toInt(),
                summary.opt("probed") == true, summary.optJSONArray("missing_asset_ids")?.let { ids ->
                    require(ids.length() <= 512)
                    List(ids.length()) { ids.getString(it) }
                })
        }
        require(cursor.partCount in 1..32 && cursor.nextPart in 0..cursor.partCount)
        var controls = 0
        var uploaded = false
        var progressed = false
        fun budget() = live() && controls < 12 && controlTime()
        fun pause(): Result = if (progressed && live() && controlTime()) Result.Continue(cursor) else Result.Stopped
        fun invoke(operation: String, payload: JSONObject): JSONObject {
            // Decode an already dispatched effect even if its I/O consumed the admission budget.
            check(live()) { "workspace.scope_changed" }
            val result = port.invoke(binding,source,operation,payload)
            check(live() && workspaceLong(result,"native_generation") == cursor.nativeGeneration) { "workspace.scope_changed" }
            return result
        }

        fun metadata(action: JSONObject): JSONObject {
            check(budget()) { "workspace.appearance_batch_complete" }
            val prepared = invoke("prepare",JSONObject().put("publication_handle",cursor.publicationHandle).put("action",action))
            val response = link.exchangeAppearanceControl(binding,workspaceString(prepared,"request_json",WorkspaceProtocol.MAX_FRAME_BYTES))
            controls++
            val decoded = invoke("decode",JSONObject().put("publication_handle",cursor.publicationHandle)
                .put("request_id",workspaceString(prepared,"request_id",32)).put("response_data",response))
            return decoded.getJSONObject("response")
        }

        if (!cursor.probed) {
            if (!budget()) return pause()
            if (metadata(JSONObject().put("kind","probe")).opt("matches") == true) return Result.Published
            cursor.probed = true; progressed = true
        }
        while (cursor.nextPart < cursor.partCount) {
            if (!budget()) return pause()
            val part = metadata(JSONObject().put("kind","part").put("index",cursor.nextPart))
            cursor.nextPart++; progressed = true
            if (part.opt("complete") == true) cursor.missing = part.getJSONArray("missing_asset_ids").let { ids ->
                require(ids.length() <= 512)
                List(ids.length()) { ids.getString(it) }
            }
        }
        while (true) {
            val ids = cursor.missing ?: throw WorkspaceException("transfer.effect_uncertain",true)
            if (ids.isEmpty()) break
            if (!budget() || uploaded) return pause()
            val asset = ids.first()
            val task = cursor.task ?: invoke("asset",JSONObject().put("publication_handle",cursor.publicationHandle).put("asset_id",asset))
                .let { Task(asset,workspaceString(it,"task_handle",256)) }.also { cursor.task = it }
            check(task.assetId == asset) { "workspace.source_mismatch" }
            var complete = false
            while (!complete) {
                if (!budget()) return pause()
                val next = invoke("next",JSONObject().put("publication_handle",cursor.publicationHandle).put("task_handle",task.handle))
                when (workspaceString(next,"step",32)) {
                    "control" -> {
                        val response = link.exchangeAppearanceControl(binding,workspaceString(next,"request_json",WorkspaceProtocol.MAX_FRAME_BYTES))
                        controls++
                        invoke("transfer_decode",JSONObject().put("task_handle",task.handle)
                            .put("prepared_handle",workspaceString(next,"prepared_handle",256)).put("response_data",response))
                    }
                    "upload" -> {
                        if (uploaded || task.staged || SystemClock.elapsedRealtime() + 30_000 >= deadline) return Result.Stopped
                        val staged = port.upload(binding,source,task.handle,asset)
                        require(staged.opt("staged") == true)
                        check(live()) { "workspace.scope_changed" }
                        uploaded = true; task.staged = true; progressed = true
                    }
                    "completed" -> {
                        complete = true; cursor.task = null; cursor.missing = ids.drop(1); progressed = true
                    }
                    else -> throw WorkspaceException("workspace.native_response_invalid")
                }
            }
        }
        if (!budget()) return pause()
        return if (metadata(JSONObject().put("kind","commit")).opt("published") == true) Result.Published else Result.Stopped
    }
}
