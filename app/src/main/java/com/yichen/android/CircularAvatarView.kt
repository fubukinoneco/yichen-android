package com.yichen.android

import android.content.Context
import android.graphics.Canvas
import android.graphics.Outline
import android.graphics.Path
import android.view.View
import android.view.ViewOutlineProvider
import android.widget.ImageView
import kotlin.math.min

/** Display mask only. Existing square images and stored data are never rewritten. */
internal class CircularAvatarView(context: Context) : ImageView(context) {
    private val circle = Path()
    init {
        scaleType = ScaleType.CENTER_CROP
        setBackgroundColor(Palette.neutralSoft)
        outlineProvider = object : ViewOutlineProvider() {
            override fun getOutline(view: View, outline: Outline) {
                val side = min(view.width, view.height)
                val left = (view.width - side) / 2; val top = (view.height - side) / 2
                outline.setOval(left, top, left + side, top + side)
            }
        }
        clipToOutline = true
    }
    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        circle.reset(); circle.addCircle(w / 2f, h / 2f, min(w, h) / 2f, Path.Direction.CW)
        invalidateOutline()
    }
    override fun draw(canvas: Canvas) {
        val save = canvas.save()
        canvas.clipPath(circle); super.draw(canvas); canvas.restoreToCount(save)
    }
}
