package com.yichen.android

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Bitmap
import android.util.LruCache
import android.view.View
import android.widget.ImageView
import android.widget.LinearLayout
import org.json.JSONObject

/** Page-owned small pixels only. One read/decode at a time uses the existing image reader. */
internal class LibraryThumbnailLoader(private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val decode: (String, String, String, Int, (Bitmap?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?) {
    data class Target(val id: String, val arguments: JSONObject, val image: ImageView, val ready: Boolean)
    private val cache = LruCache<String, Bitmap>(30)
    private var source: String? = null
    private var targets = emptyList<Target>()
    private var generation = 0L
    private var cursor = 0
    private var active = false
    private var operation = 0L
    private var inFlight: Long? = null

    fun replace(scope: String, values: List<Target>) {
        if (source != scope) cache.evictAll()
        source = scope; generation++; cursor = 0; targets = values.take(30)
        if (active) { showCached(); next() }
    }

    fun setActive(value: Boolean) {
        if (active == value) return
        active = value; generation++; cursor = 0
        if (value) { showCached(); next() }
        else targets.forEach { placeholder(it.image) }
    }

    private fun showCached() {
        targets.forEach { target -> cache.get(target.id)?.let { show(target.image, it) } }
    }

    private fun next() {
        val scope = source ?: return
        if (!active || inFlight != null || currentScope() != scope) return
        while (cursor < targets.size) {
            val target = targets[cursor++]
            if (!target.ready || cache.get(target.id) != null) continue
            val ticket = generation
            val read = ++operation
            inFlight = read
            invoke("preview", target.arguments) { value, error ->
                if (!current(ticket, scope)) { finish(read); return@invoke }
                if (error != null || value == null || value.optJSONObject("_host_error") != null) {
                    finish(read); return@invoke
                }
                try {
                    decode(value.getString("content_base64"), value.getString("mime_type"), scope, edge(target.image.context)) { bitmap, problem ->
                        if (current(ticket, scope) && bitmap != null && problem == null) {
                            cache.put(target.id, bitmap); show(target.image, bitmap)
                        }
                        finish(read)
                    }
                } catch (_: Exception) { finish(read) }
            }
            return
        }
    }

    private fun finish(read: Long) { if (inFlight == read) { inFlight = null; next() } }
    private fun current(ticket: Long, scope: String) = active && ticket == generation && source == scope && currentScope() == scope
    fun clear() {
        active = false; generation++; source = null; targets.forEach { it.image.setImageDrawable(null) }
        targets = emptyList(); cursor = 0; inFlight = null; cache.evictAll()
    }

    companion object {
        private fun edge(context: Context) = (52 * context.resources.displayMetrics.density + .5f).toInt()
        fun image(context: Context, description: String) = ImageView(context).apply {
            scaleType = ImageView.ScaleType.FIT_CENTER; contentDescription = description
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            setBackgroundColor(Palette.neutralSoft)
            layoutParams = LinearLayout.LayoutParams(edge(context), edge(context)).apply {
                marginEnd = (8 * context.resources.displayMetrics.density + .5f).toInt()
            }
            placeholder(this)
        }
        private fun placeholder(image: ImageView) {
            image.setImageResource(R.drawable.ic_ui_smile)
            image.imageTintList = ColorStateList.valueOf(Palette.muted)
            val inset = (14 * image.resources.displayMetrics.density + .5f).toInt()
            image.setPadding(inset, inset, inset, inset)
        }
        private fun show(image: ImageView, bitmap: Bitmap) {
            image.imageTintList = null; image.setPadding(0, 0, 0, 0); image.setImageBitmap(bitmap)
        }
    }
}
