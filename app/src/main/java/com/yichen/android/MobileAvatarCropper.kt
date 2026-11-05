package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowManager
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import kotlin.math.max
import kotlin.math.min

internal data class AvatarCrop(val left: Float, val top: Float, val side: Float) {
    init { require(left.isFinite() && top.isFinite() && side.isFinite() && side > 0) }
    fun render(source: Bitmap, size: Int = 256): Bitmap = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888).also {
        val scale = size / side
        Canvas(it).drawBitmap(source, Matrix().apply {
            postScale(scale, scale); postTranslate(-left * scale, -top * scale)
        }, Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG))
    }
}

/** Gestures change a matrix, never a bitmap. The sole output image is made after confirmation. */
internal object MobileAvatarCropper {
    fun show(activity: Activity, profile: UiDisplayProfile, source: Bitmap, current: () -> Boolean,
        reply: (AvatarCrop?) -> Unit): AlertDialog {
        fun dp(value: Int) = (value * activity.resources.displayMetrics.density + .5f).toInt()
        val body = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(20), dp(4), dp(20), dp(12))
        }
        val editor = CropView(activity, source)
        val metrics = activity.windowManager.currentWindowMetrics
        val insets = metrics.windowInsets.getInsetsIgnoringVisibility(WindowInsets.Type.systemBars())
        val usableHeight = metrics.bounds.height() - insets.top - insets.bottom
        body.addView(editor, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
            min(dp(300), (usableHeight - dp(240)).coerceAtLeast(dp(72)))))
        val footer = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(0, dp(12), 0, 0)
        }
        val preview = PreviewView(activity, source, editor)
        footer.addView(preview, LinearLayout.LayoutParams(dp(56), dp(56)))
        val zoom = SeekBar(activity).apply {
            tag = "avatar-crop:zoom"; max = 700; contentDescription = "头像缩放"
            minimumHeight = dp(profile.touchTarget)
        }
        footer.addView(zoom, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        footer.addView(ImageButton(activity).apply {
            tag = "avatar-crop:reset"; setImageResource(android.R.drawable.ic_menu_revert)
            contentDescription = "重置裁剪"; tooltipText = contentDescription
            SettingsLayout.icon(this, profile)
            setOnClickListener { editor.reset() }
        }, LinearLayout.LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        body.addView(footer)
        var syncing = false
        editor.changed = {
            syncing = true; zoom.progress = ((editor.zoom - 1f) * 100).toInt(); syncing = false
            preview.invalidate()
        }
        zoom.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(seek: SeekBar?, value: Int, user: Boolean) {
                if (!syncing && user) editor.setZoom(1f + value / 100f)
            }
            override fun onStartTrackingTouch(seek: SeekBar?) {}
            override fun onStopTrackingTouch(seek: SeekBar?) {}
        })
        var delivered = false
        fun deliver(value: AvatarCrop?) { if (!delivered) { delivered = true; reply(value) } }
        val dialog = AlertDialog.Builder(activity).setTitle("裁剪头像")
            .setView(SettingsLayout.dialogContent(activity, body))
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton("使用头像", null).create()
        dialog.setOnDismissListener { deliver(null) }
        dialog.setOnShowListener {
            SettingsLayout.dialog(dialog, profile)
            // Material dialog buttons are borderless: tinting their transparent background
            // leaves the primary white label invisible. Give this existing action a real fill.
            dialog.getButton(AlertDialog.BUTTON_NEGATIVE).tag = "avatar-crop:cancel"
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).apply {
                tag = "avatar-crop:confirm"
                backgroundTintList = null
                background = GradientDrawable().apply {
                    setColor(Palette.accent); cornerRadius = dp(profile.corner).toFloat()
                }
                setTextColor(Color.WHITE)
            }.setOnClickListener {
                if (current()) deliver(editor.crop())
                dialog.dismiss()
            }
            dialog.window?.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN or
                WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
            activity.getSystemService(android.view.inputmethod.InputMethodManager::class.java)
                ?.hideSoftInputFromWindow(activity.window.decorView.windowToken, 0)
        }
        dialog.show()
        return dialog
    }

    private class CropView(context: Context, private val source: Bitmap) : View(context) {
        var changed: (() -> Unit)? = null
        var zoom = 1f
            private set
        private var x = 0f
        private var y = 0f
        private var lastX = 0f
        private var lastY = 0f
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        private val frame = RectF()
        private val detector = ScaleGestureDetector(context, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
            override fun onScale(detector: ScaleGestureDetector): Boolean {
                setZoom(zoom * detector.scaleFactor, detector.focusX, detector.focusY)
                return true
            }
        })
        init { tag = "avatar-crop:viewport"; contentDescription = "头像裁剪区域"; isFocusable = true }
        private fun base() = max(frame.width() / source.width, frame.height() / source.height)
        private fun clamp() {
            val scale = base() * zoom
            x = x.coerceIn(frame.right - source.width * scale, frame.left)
            y = y.coerceIn(frame.bottom - source.height * scale, frame.top)
        }
        override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
            val side = min(w, h).toFloat()
            frame.set((w - side) / 2, (h - side) / 2, (w + side) / 2, (h + side) / 2)
            reset()
        }
        fun reset() {
            zoom = 1f
            val scale = base()
            x = frame.centerX() - source.width * scale / 2
            y = frame.centerY() - source.height * scale / 2
            invalidate(); changed?.invoke()
        }
        fun setZoom(value: Float, focusX: Float = frame.centerX(), focusY: Float = frame.centerY()) {
            val next = value.coerceIn(1f, 8f)
            val ratio = next / zoom
            x = focusX - (focusX - x) * ratio; y = focusY - (focusY - y) * ratio
            zoom = next; clamp(); invalidate(); changed?.invoke()
        }
        fun crop(): AvatarCrop {
            val scale = base() * zoom
            return AvatarCrop(((frame.left - x) / scale).coerceAtLeast(0f),
                ((frame.top - y) / scale).coerceAtLeast(0f),
                (frame.width() / scale).coerceAtMost(min(source.width, source.height).toFloat()))
        }
        override fun onDraw(canvas: Canvas) {
            canvas.drawColor(Color.rgb(26, 29, 31))
            canvas.save(); canvas.clipRect(frame)
            canvas.drawBitmap(source, Matrix().apply { postScale(base() * zoom, base() * zoom); postTranslate(x, y) }, paint)
            paint.color = 0x88000000.toInt()
            val mask = Path().apply {
                fillType = Path.FillType.EVEN_ODD; addRect(frame, Path.Direction.CW)
                addCircle(frame.centerX(), frame.centerY(), frame.width() / 2, Path.Direction.CW)
            }
            canvas.drawPath(mask, paint)
            paint.color = Color.WHITE; paint.style = Paint.Style.STROKE; paint.strokeWidth = resources.displayMetrics.density
            canvas.drawCircle(frame.centerX(), frame.centerY(), frame.width() / 2 - paint.strokeWidth, paint)
            paint.style = Paint.Style.FILL; canvas.restore()
        }
        override fun onTouchEvent(event: MotionEvent): Boolean {
            detector.onTouchEvent(event)
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> { lastX = event.x; lastY = event.y; parent?.requestDisallowInterceptTouchEvent(true) }
                MotionEvent.ACTION_MOVE -> {
                    if (!detector.isInProgress && event.pointerCount == 1) {
                        x += event.x - lastX; y += event.y - lastY; clamp(); invalidate(); changed?.invoke()
                    }
                    lastX = event.x; lastY = event.y
                }
                MotionEvent.ACTION_POINTER_UP -> {
                    val retained = if (event.actionIndex == 0) 1 else 0
                    lastX = event.getX(retained); lastY = event.getY(retained)
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> { parent?.requestDisallowInterceptTouchEvent(false); performClick() }
            }
            return true
        }
        override fun performClick(): Boolean { super.performClick(); return true }
    }

    private class PreviewView(context: Context, private val source: Bitmap, private val editor: CropView) : View(context) {
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
        init { contentDescription = "最终头像预览" }
        override fun onDraw(canvas: Canvas) {
            if (source.isRecycled || editor.width == 0) return
            val crop = editor.crop()
            canvas.save()
            canvas.clipPath(Path().apply { addCircle(width / 2f, height / 2f, min(width, height) / 2f, Path.Direction.CW) })
            val scale = width / crop.side
            canvas.drawBitmap(source, Matrix().apply {
                postScale(scale, scale); postTranslate(-crop.left * scale, -crop.top * scale)
            }, paint)
            canvas.restore()
        }
    }
}
