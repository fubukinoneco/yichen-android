package com.yichen.android

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Typeface
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import android.widget.TextView
import java.lang.ref.WeakReference
import kotlin.math.ceil

internal class ChatIdentityHeader(context: Context, val role: MessageRole, private val preview: Boolean,
    private val voice: Boolean, private val isError: Boolean) : LinearLayout(context) {
    private val avatar = CircularAvatarView(context).apply {
        tag = if (role == MessageRole.USER) "chat:avatar:user" else "chat:avatar:hub"
        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
    }
    private val name = TextView(context).apply {
        tag = when {
            role == MessageRole.HUB -> if (preview) "chat:hub-name:preview" else "chat:hub-name"
            voice -> "speech:input"
            else -> "chat:user-name"
        }
        setTextColor(if (isError) Palette.error else Palette.muted)
        letterSpacing = 0f
    }
    val avatarEdge: Int get() = avatar.layoutParams.width
    init {
        tag = if (role == MessageRole.USER) "chat:identity:user" else "chat:identity:hub"
        orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        addView(avatar, LayoutParams(0, 0))
        addView(name, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply {
            marginStart = (8 * resources.displayMetrics.density + .5f).toInt()
        })
    }
    fun bind(displayName: String, bitmap: Bitmap?, bodySp: Float, fontWeight: Int) {
        val sourceRole = if (voice) context.getString(R.string.ui_speech_input_role, displayName) else displayName
        val label = if (preview) context.getString(R.string.ui_role_preview, sourceRole) else sourceRole
        if (name.text.toString() != label) name.text = label
        name.textSize = bodySp
        name.typeface = Typeface.create(Typeface.SANS_SERIF, fontWeight, false)
        val edge = ceil(name.lineHeight * 1.75).toInt().coerceAtLeast(1)
        if (avatar.layoutParams.width != edge) avatar.layoutParams = LayoutParams(edge, edge)
        if (bitmap == null) {
            val inset = edge / 5
            avatar.setPadding(inset, inset, inset, inset); avatar.setImageResource(R.drawable.ic_ui_user)
        } else { avatar.setPadding(0, 0, 0, 0); avatar.setImageBitmap(bitmap) }
    }
    fun clearImage() { avatar.setImageDrawable(null) }
}

/** Two bounded, identity-scoped images shared by all visible message headers; no file or network IO. */
internal class ChatIdentityPresentation(private val decode: (String?) -> Bitmap? = MobilePersonaAvatarPicker::preview) {
    private data class Key(val scope: MobileBridgeScopeFence.Scope?, val name: String, val source: String?,
        val bodySp: Float, val weight: Int, val edge: Int)
    private data class Entry(val key: Key, val bitmap: Bitmap?)
    private val entries = mutableMapOf<MessageRole, Entry>()
    private val headers = mutableListOf<WeakReference<ChatIdentityHeader>>()

    fun attach(header: ChatIdentityHeader) {
        headers.removeAll { it.get() == null }
        headers.add(WeakReference(header))
        entries[header.role]?.let { header.bind(it.key.name, it.bitmap, it.key.bodySp, it.key.weight) }
    }
    fun project(context: Context, scope: MobileBridgeScopeFence.Scope?, role: MessageRole,
        name: String, source: String?, bodySp: Float, weight: Int) {
        require(role in setOf(MessageRole.USER, MessageRole.HUB))
        val paint = android.text.TextPaint().apply {
            textSize = bodySp * context.resources.displayMetrics.scaledDensity
            typeface = Typeface.create(Typeface.SANS_SERIF, weight, false)
        }
        val edge = ceil((paint.fontMetricsInt.descent - paint.fontMetricsInt.ascent + paint.fontMetricsInt.leading) * 1.75).toInt().coerceAtLeast(1)
        val key = Key(scope, name, source.takeIf { scope != null }, bodySp, weight, edge)
        val before = entries[role]
        if (before?.key == key) return
        val sameImage = before?.key?.let { it.scope == key.scope && it.source == key.source && it.edge == key.edge } == true
        val image = if (sameImage) before?.bitmap else decode(key.source)?.let { decoded ->
            val target = key.edge.coerceAtMost(256)
            val longest = maxOf(decoded.width, decoded.height)
            if (longest <= target) decoded else {
                val scaled = Bitmap.createScaledBitmap(decoded, (decoded.width * target / longest).coerceAtLeast(1),
                    (decoded.height * target / longest).coerceAtLeast(1), true)
                if (scaled !== decoded) decoded.recycle()
                scaled
            }
        }
        entries[role] = Entry(key, image)
        headers.removeAll { it.get() == null }
        headers.forEach { it.get()?.takeIf { header -> header.role == role }?.bind(name, image, bodySp, weight) }
        if (before?.bitmap !== image) before?.bitmap?.recycle()
    }
    fun release() {
        headers.forEach { it.get()?.clearImage() }; headers.clear()
        entries.values.forEach { it.bitmap?.recycle() }; entries.clear()
    }
}
