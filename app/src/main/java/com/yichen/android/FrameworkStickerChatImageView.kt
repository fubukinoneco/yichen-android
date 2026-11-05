package com.yichen.android

import android.content.Context
import android.graphics.Rect
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.Drawable
import android.view.Gravity
import android.view.ViewTreeObserver
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import org.json.JSONObject

internal class FrameworkStickerChatImageView(context: Context, private val profile: UiDisplayProfile,
    private val sticker: FrameworkStickerProjection, private val sessionId: String,
    private val currentScope: () -> String?,
    private val read: (FrameworkStickerProjection, String, (JSONObject?, String?) -> Unit) -> Unit,
    private val decode: (String, String, String, (Drawable?, String?) -> Unit) -> Unit,
    private val detached: (FrameworkStickerChatImageView) -> Unit) : FrameLayout(context),
    ViewTreeObserver.OnScrollChangedListener, ViewTreeObserver.OnGlobalLayoutListener {
    private var presentationVisible = false
    private var loading = false
    private var failed = false
    private var released = false
    private var generation = 0L
    private var boundScope: String? = null
    private var drawing: Drawable? = null
    private val image = ImageView(context).apply {
        tag = "chat:sticker-image"; contentDescription = sticker.tags.joinToString(" / "); scaleType = ImageView.ScaleType.FIT_CENTER
    }
    private val retry = Button(context).apply {
        tag = "chat:sticker-retry"; setText(R.string.ui_meme_preview)
        SettingsLayout.command(this, profile, R.drawable.ic_ui_refresh, UiSemantics.CommandRole.SECONDARY)
        setOnClickListener { failed = false; sync() }
    }
    init {
        tag = "chat:sticker:${sticker.token}"
        addView(image, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        addView(retry, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT, Gravity.CENTER))
    }
    fun setPresentationVisible(value: Boolean) { presentationVisible = value; sync() }
    private fun visible() = !released && presentationVisible && isAttachedToWindow && isShown && currentScope() != null && getGlobalVisibleRect(Rect())
    private fun sync() {
        val scope = currentScope()
        if (scope != boundScope) { boundScope = scope; invalidateImage(); failed = false }
        if (!visible()) { invalidateImage(); return }
        if (drawing != null || loading || failed) return
        val source = scope ?: return
        val ticket = ++generation
        loading = true; retry.visibility = VISIBLE; retry.isEnabled = false; retry.setText(R.string.ui_meme_loading)
        read(sticker, sessionId) { result, error ->
            if (released || generation != ticket || currentScope() != source || !visible()) return@read
            if (error != null || result == null || result.has("_host_error")) { unavailable(); return@read }
            decode(result.optString("content_base64"), result.optString("mime_type"), source) { value, problem ->
                if (released || generation != ticket || currentScope() != source || !visible()) {
                    (value as? AnimatedImageDrawable)?.stop(); return@decode
                }
                loading = false
                if (value == null || problem != null) unavailable()
                else { drawing = value; image.setImageDrawable(value); retry.visibility = GONE; (value as? AnimatedImageDrawable)?.start() }
            }
        }
    }
    private fun unavailable() { loading = false; failed = true; retry.visibility = VISIBLE; retry.isEnabled = true; retry.setText(R.string.ui_meme_preview_unavailable) }
    private fun invalidateImage() {
        generation++; loading = false; (drawing as? AnimatedImageDrawable)?.stop(); drawing = null; image.setImageDrawable(null)
    }
    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val width = MeasureSpec.getSize(widthMeasureSpec).coerceAtLeast(1)
        val height = minOf(width, dp(240))
        super.onMeasure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(height, MeasureSpec.EXACTLY))
    }
    override fun onAttachedToWindow() {
        super.onAttachedToWindow(); viewTreeObserver.addOnScrollChangedListener(this); viewTreeObserver.addOnGlobalLayoutListener(this); post { sync() }
    }
    override fun onScrollChanged() { sync() }
    override fun onGlobalLayout() { sync() }
    override fun onDetachedFromWindow() {
        if (viewTreeObserver.isAlive) { viewTreeObserver.removeOnScrollChangedListener(this); viewTreeObserver.removeOnGlobalLayoutListener(this) }
        release(); detached(this); super.onDetachedFromWindow()
    }
    fun release() { released = true; invalidateImage() }
    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}
