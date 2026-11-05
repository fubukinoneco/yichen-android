package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ComposeShader
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.Shader
import android.graphics.drawable.GradientDrawable
import android.text.Editable
import android.text.InputFilter
import android.text.TextWatcher
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import java.util.Locale

/** A local preview only; the caller receives a value once, on confirmation or cancellation. */
internal object MobileColorPicker {
    fun show(activity: Activity, profile: UiDisplayProfile, title: CharSequence, initial: Int,
        current: () -> Boolean = { true }, reply: (Int?) -> Unit): AlertDialog {
        fun dp(value: Int) = (value * activity.resources.displayMetrics.density + .5f).toInt()
        val body = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(8), dp(20), dp(12))
        }
        var selected = initial and 0xFFFFFF
        val previewFill = GradientDrawable().apply {
            cornerRadius = dp(6).toFloat(); setStroke(dp(1), Palette.divider)
        }
        val preview = View(activity).apply { contentDescription = "颜色预览"; background = previewFill }
        body.addView(preview, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(32)))
        val hsv = FloatArray(3).also { Color.colorToHSV(selected or (0xFF shl 24), it) }
        val input = EditText(activity).apply {
            tag = "color-picker:hex"; contentDescription = "颜色值"
            isSingleLine = true
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS
            filters = arrayOf(InputFilter.LengthFilter(7))
            SettingsLayout.input(this, profile)
        }
        val field = SaturationValueView(activity, hsv).apply {
            tag = "color-picker:field"; contentDescription = "饱和度与明度"
        }
        body.addView(field, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(184)).apply {
            topMargin = dp(14); bottomMargin = dp(4)
        })
        body.addView(TextView(activity).apply {
            text = "色相"; SettingsLayout.text(this, profile, 13); setTextColor(Palette.muted)
        })
        val hue = SeekBar(activity).apply {
            tag = "color-picker:hue"; max = 3599; progress = (hsv[0] * 10).toInt()
            contentDescription = "色相"; minimumHeight = dp(profile.touchTarget)
        }
        body.addView(hue)
        body.addView(input)
        var updating = false
        fun project(updateInput: Boolean = true) {
            selected = Color.HSVToColor(hsv) and 0xFFFFFF
            previewFill.setColor(selected or (0xFF shl 24))
            if (updateInput) {
                updating = true
                val hex = String.format(Locale.ROOT, "#%06X", selected)
                if (input.text.toString() != hex) { input.setText(hex); input.setSelection(input.length()) }
                input.error = null
                updating = false
            }
        }
        var previewPending = false
        var huePending = false
        val previewFrame = Runnable {
            previewPending = false
            if (huePending) { huePending = false; field.hueChanged() }
            project()
        }
        fun schedulePreview(hueChanged: Boolean = false) {
            huePending = huePending || hueChanged
            if (!previewPending) { previewPending = true; preview.postOnAnimation(previewFrame) }
        }
        field.changed = { schedulePreview() }
        hue.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(seek: SeekBar?, progress: Int, user: Boolean) {
                if (!user) return
                hsv[0] = progress / 10f; schedulePreview(hueChanged = true)
            }
            override fun onStartTrackingTouch(seek: SeekBar?) {}
            override fun onStopTrackingTouch(seek: SeekBar?) {}
        })
        input.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                if (updating) return
                if (previewPending) {
                    preview.removeCallbacks(previewFrame); previewPending = false
                    if (huePending) { huePending = false; field.hueChanged() }
                }
                parse(s?.toString())?.let {
                    Color.colorToHSV(it or (0xFF shl 24), hsv)
                    hue.progress = (hsv[0] * 10).toInt(); field.hueChanged(); project(false)
                }
            }
            override fun afterTextChanged(s: Editable?) {}
        })
        val swatches = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(12), 0, dp(2))
        }
        for (rgb in listOf(0x268577, 0x709ECA, 0x9C86BD, 0xD693AE, 0xCCA46A, 0x7EAA85, 0xFFFFFF, 0x1E2429, 0x000000)) {
            swatches.addView(View(activity).apply {
                val value = String.format(Locale.ROOT, "#%06X", rgb)
                contentDescription = value; tooltipText = value; isFocusable = true
                background = GradientDrawable().apply {
                    setColor(rgb or (0xFF shl 24)); cornerRadius = dp(6).toFloat(); setStroke(dp(1), Palette.divider)
                }
                setOnClickListener {
                    Color.colorToHSV(rgb or (0xFF shl 24), hsv)
                    hue.progress = (hsv[0] * 10).toInt(); field.hueChanged(); project()
                }
            }, LinearLayout.LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)).apply { marginEnd = dp(8) })
        }
        body.addView(HorizontalScrollView(activity).apply { isHorizontalScrollBarEnabled = false; addView(swatches) })
        project()
        var delivered = false
        fun deliver(value: Int?) { if (!delivered) { delivered = true; reply(value) } }
        val dialog = AlertDialog.Builder(activity).setTitle(title)
            .setView(SettingsLayout.dialogContent(activity, body))
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton(android.R.string.ok, null).create()
        dialog.setOnDismissListener { preview.removeCallbacks(previewFrame); deliver(null) }
        dialog.setOnShowListener {
            SettingsLayout.dialog(dialog, profile)
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                if (previewPending) { preview.removeCallbacks(previewFrame); previewFrame.run() }
                val value = parse(input.text.toString())
                if (value == null) input.error = activity.getString(R.string.ui_chat_color_invalid)
                else if (!current()) dialog.dismiss()
                else { deliver(value); dialog.dismiss() }
            }
        }
        dialog.show()
        return dialog
    }

    fun parse(value: String?): Int? = value?.trim()?.takeIf { it.matches(Regex("#[0-9a-fA-F]{6}")) }
        ?.substring(1)?.toIntOrNull(16)

    private class SaturationValueView(context: Context, private val hsv: FloatArray) : View(context) {
        var changed: (() -> Unit)? = null
        private val fill = Paint()
        private val marker = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
        init { isFocusable = true }
        fun hueChanged() { shader(); invalidate() }
        override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) { shader() }
        private fun shader() {
            if (width <= 0 || height <= 0) return
            val tone = Color.HSVToColor(floatArrayOf(hsv[0], 1f, 1f))
            fill.shader = ComposeShader(
                LinearGradient(0f, 0f, width.toFloat(), 0f, Color.WHITE, tone, Shader.TileMode.CLAMP),
                LinearGradient(0f, 0f, 0f, height.toFloat(), Color.WHITE, Color.BLACK, Shader.TileMode.CLAMP),
                PorterDuff.Mode.MULTIPLY)
        }
        override fun onDraw(canvas: Canvas) {
            canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), fill)
            val x = hsv[1] * width; val y = (1f - hsv[2]) * height
            marker.strokeWidth = 5f; marker.color = Color.BLACK; canvas.drawCircle(x, y, 10f, marker)
            marker.strokeWidth = 2f; marker.color = Color.WHITE; canvas.drawCircle(x, y, 10f, marker)
        }
        override fun onTouchEvent(event: MotionEvent): Boolean {
            if (event.actionMasked !in setOf(MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE, MotionEvent.ACTION_UP)) return true
            parent?.requestDisallowInterceptTouchEvent(event.actionMasked != MotionEvent.ACTION_UP)
            hsv[1] = (event.x / width.coerceAtLeast(1)).coerceIn(0f, 1f)
            hsv[2] = 1f - (event.y / height.coerceAtLeast(1)).coerceIn(0f, 1f)
            invalidate(); changed?.invoke()
            if (event.actionMasked == MotionEvent.ACTION_UP) performClick()
            return true
        }
        override fun performClick(): Boolean { super.performClick(); return true }
    }
}
