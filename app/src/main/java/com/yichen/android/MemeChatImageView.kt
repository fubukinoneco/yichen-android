package com.yichen.android

import android.content.Context
import android.graphics.Rect
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.Drawable
import android.view.Gravity
import android.view.View
import android.view.ViewTreeObserver
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import org.json.JSONObject

/** Resolves only a frozen response attachment and retains pixels only while the row is visible. */
internal class MemeChatImageView(context: Context, private val profile: UiDisplayProfile,
    private val attachment: ResponseAttachmentProjection,
    private val currentScope: () -> String?,
    private val read: (ResponseAttachmentProjection, (JSONObject?, String?) -> Unit) -> Unit,
    private val decode: (String, String, String, (Drawable?, String?) -> Unit) -> Unit,
    private val detached: (MemeChatImageView) -> Unit = {}) : FrameLayout(context),
    ViewTreeObserver.OnScrollChangedListener, ViewTreeObserver.OnGlobalLayoutListener {
    private var presentationVisible = false
    private var loading = false
    private var failed = false
    private var released = false
    private var generation = 0L
    private var boundScope: String? = null
    private var drawable: Drawable? = null
    private val image = ImageView(context).apply {
        tag = "response:meme-image"; contentDescription = attachment.filename
        scaleType = ImageView.ScaleType.FIT_CENTER
    }
    private val retry = Button(context).apply {
        tag = "response:meme-retry"; setText(R.string.ui_meme_preview)
        SettingsLayout.command(this, profile, R.drawable.ic_ui_refresh, UiSemantics.CommandRole.SECONDARY)
        setOnClickListener { failed = false; syncVisibility() }
    }

    init {
        tag = "response:meme:${attachment.responseId}:${attachment.attachmentId}"
        addView(image, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        addView(retry, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT, Gravity.CENTER))
    }

    fun setPresentationVisible(value: Boolean) { presentationVisible = value; syncVisibility() }

    private fun visibleNow() = !released && presentationVisible && isAttachedToWindow && isShown &&
        getGlobalVisibleRect(Rect()) && currentScope() != null

    private fun syncVisibility() {
        val current = currentScope()
        if (boundScope != current) { boundScope = current; generation++; loading = false; failed = false; clearImage() }
        if (!visibleNow()) { clearImage(); return }
        if (drawable != null) { (drawable as? AnimatedImageDrawable)?.start(); return }
        if (loading || failed) return
        val source = currentScope() ?: return
        val ticket = ++generation
        loading = true; retry.visibility = VISIBLE; retry.isEnabled = false; retry.setText(R.string.ui_meme_loading)
        read(attachment) { result, error ->
            if (released || ticket != generation) return@read
            if (!visibleNow() || currentScope() != source) { loading = false; return@read }
            if (error != null || result == null || result.has("_host_error")) { unavailable(); return@read }
            val content = result.optString("content_base64")
            val mime = result.optString("mime_type")
            decode(content, mime, source) { value, failure ->
                if (released || ticket != generation) { (value as? AnimatedImageDrawable)?.stop(); return@decode }
                loading = false
                if (!visibleNow() || currentScope() != source) { (value as? AnimatedImageDrawable)?.stop(); return@decode }
                if (failure != null || value == null) unavailable()
                else { drawable = value; image.setImageDrawable(value); retry.visibility = GONE; (value as? AnimatedImageDrawable)?.start() }
            }
        }
    }

    private fun unavailable() {
        loading = false; failed = true; retry.visibility = VISIBLE; retry.isEnabled = true
        retry.setText(R.string.ui_meme_preview_unavailable)
    }

    private fun clearImage() {
        (drawable as? AnimatedImageDrawable)?.stop(); image.setImageDrawable(null); drawable = null
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val width = MeasureSpec.getSize(widthMeasureSpec).coerceAtLeast(1)
        val height = minOf(width, dp(240))
        super.onMeasure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(height, MeasureSpec.EXACTLY))
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        viewTreeObserver.addOnScrollChangedListener(this); viewTreeObserver.addOnGlobalLayoutListener(this)
        post { syncVisibility() }
    }
    override fun onScrollChanged() { syncVisibility() }
    override fun onGlobalLayout() { syncVisibility() }
    override fun onDetachedFromWindow() {
        if (viewTreeObserver.isAlive) {
            viewTreeObserver.removeOnScrollChangedListener(this); viewTreeObserver.removeOnGlobalLayoutListener(this)
        }
        release(); detached(this); super.onDetachedFromWindow()
    }
    fun release() { released = true; generation++; loading = false; clearImage() }
    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}
