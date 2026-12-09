package com.yichen.android

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import org.json.JSONObject
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit

internal class JournalSourcePicker {
    private var pending: ((Intent?) -> Unit)? = null
    private var delivery: (() -> Unit)? = null
    fun open(activity: Activity, receive: (Intent?) -> Unit): Boolean {
        if (pending != null || delivery != null) return false
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
            .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or
                Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
        pending = receive
        return try { activity.startActivityForResult(intent, REQUEST); true }
        catch (_: Exception) { pending = null; false }
    }
    fun result(data: Intent?) { val action = pending ?: return; pending = null; delivery = { action(data) } }
    fun resume() { val action = delivery; delivery = null; action?.invoke() }
    fun close() { pending = null; delivery = null }
    companion object { const val REQUEST = 19642 }
}

internal object JournalSurfaceActions {
    val operations = setOf("journal.sources.pick", "journal.sources.image", "journal.entries.organize")
    private val worker = ThreadPoolExecutor(1, 1, 20L, TimeUnit.SECONDS, ArrayBlockingQueue(8),
        { job -> Thread(job, "journal-pages").apply { isDaemon = true } }, ThreadPoolExecutor.AbortPolicy())
        .apply { allowCoreThreadTimeOut(true) }
    private val main = Handler(Looper.getMainLooper())
    fun <T> io(job: () -> T, done: (T) -> Unit, fail: (String) -> Unit) {
        try { worker.execute {
            try { val data = job(); main.post { done(data) } }
            catch (e: Exception) { val code = if(e is JournalDocumentFailure) "mobile.journal."+e.code else e.message?.takeIf { it.matches(Regex("mobile\\.journal\\.[a-z0-9_]+")) }
                    ?: "mobile.journal.source_unavailable"; main.post { fail(code) } }
        } } catch (_: RejectedExecutionException) { fail("mobile.journal.busy") }
    }
    fun selected(data: Intent): List<Uri> {
        val values = linkedSetOf<Uri>()
        data.clipData?.let { clip ->
            require(clip.itemCount in 1..32)
            for (i in 0 until clip.itemCount) values.add(requireNotNull(clip.getItemAt(i).uri))
        }
        data.data?.let(values::add)
        require(values.size in 1..32 && values.all { it.scheme == "content" })
        return values.toList()
    }
    fun unwrap(raw: String): JSONObject {
        val envelope = JSONObject(raw)
        if (!envelope.optBoolean("ok")) throw IllegalStateException(envelope.optString("error_code", "mobile.journal.operation_failed"))
        return envelope.getJSONObject("data")
    }
}
