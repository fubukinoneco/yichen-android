package com.yichen.android.workspace

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import android.util.Base64
import java.util.concurrent.Executors

/** Bounded decoded LRU; the owner holds the encoded profile LRU. No URLs, files or network fetches. */
internal class WorkspaceAvatarCache {
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor { task -> Thread(task, "workspace-avatar").apply { isDaemon = true } }
    private val decoded = LinkedHashMap<String, Bitmap>(64, .75f, true)
    @Volatile private var scope = ""
    @Volatile private var generation = 0L
    @Volatile private var closed = false

    fun project(value: String) {
        if (scope == value) return
        scope = value; generation++
        worker.execute { decoded.clear() }
    }

    fun request(actorKey: String, revision: String?, data: String?, current: () -> Boolean, complete: (Bitmap?) -> Unit) {
        if (data == null || closed) { complete(null); return }
        val ticket = generation; val capturedScope = scope
        worker.execute {
            if (closed || ticket != generation || capturedScope != scope) return@execute
            val key = "$capturedScope\u0000$actorKey\u0000${revision ?: workspaceHash(data)}"
            val bitmap = decoded[key] ?: runCatching {
                val bytes = rasterBytes(data)
                val image = BitmapFactory.decodeByteArray(bytes, 0, bytes.size) ?: error("invalid_raster")
                require(image.width in 1..128 && image.height in 1..128 && image.allocationByteCount <= 128 * 128 * 4)
                decoded[key] = image
                image
            }.getOrNull()
            while (decoded.size > 64 || decoded.values.sumOf { it.allocationByteCount } > 4 * 1024 * 1024) decoded.remove(decoded.keys.first())
            main.post {
                if (!closed && ticket == generation && capturedScope == scope && current()) complete(bitmap)
            }
        }
    }

    fun release() {
        closed = true; generation++
        worker.execute { decoded.clear() }
        worker.shutdown()
    }

    companion object {
        fun rasterBytes(data: String): ByteArray {
            require(data.length <= 44_000)
            val marker = data.indexOf(','); require(marker > 0)
            val declared = when (data.substring(0, marker)) {
                "data:image/png;base64" -> "image/png"
                "data:image/jpeg;base64" -> "image/jpeg"
                "data:image/webp;base64" -> "image/webp"
                else -> error("invalid_raster_type")
            }
            val payload = data.substring(marker + 1)
            require(payload.length % 4 == 0 && payload.matches(Regex("[A-Za-z0-9+/]*={0,2}")))
            val bytes = Base64.decode(payload, Base64.NO_WRAP)
            require(bytes.size in 1..32_768)
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
            require(bounds.outMimeType == declared && bounds.outWidth in 1..128 && bounds.outHeight in 1..128)
            return bytes
        }
    }
}
