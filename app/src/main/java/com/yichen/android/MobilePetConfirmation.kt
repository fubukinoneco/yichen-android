package com.yichen.android

import android.app.Dialog
import android.content.Context
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.ViewGroup
import android.view.Window
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** Process-local projection of one existing interaction, never a new grant or persisted decision. */
internal data class MobilePetConfirmation(val key: String, val prompt: String, val expiresAtUnixMillis: Long?,
    val current: () -> Boolean, val decide: (String) -> Unit) {
    fun valid(now: Long = System.currentTimeMillis()) = current() &&
        (expiresAtUnixMillis == null || now < expiresAtUnixMillis)
}

internal class MobilePetConfirmationDialog(context: Context, private val request: MobilePetConfirmation,
    private val visible: () -> Boolean) : Dialog(context) {
    private val main = Handler(Looper.getMainLooper())
    private val expiry = Runnable { dismiss() }
    private var submitted = false
    init {
        requestWindowFeature(Window.FEATURE_NO_TITLE)
        window?.apply {
            setType(WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY)
            addFlags(WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL)
            clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND)
            setBackgroundDrawable(GradientDrawable().apply { setColor(Palette.surface); cornerRadius = dp(8).toFloat() })
        }
        setCanceledOnTouchOutside(false)
        val body = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL; tag = "pet:confirmation"; setPadding(dp(16), dp(12), dp(16), dp(8))
        }
        body.addView(TextView(context).apply {
            text = "操作授权"; textSize = 16f; setTextColor(Palette.ink)
        })
        body.addView(ScrollView(context).apply {
            addView(TextView(context).apply {
                text = request.prompt; textSize = 14f; setTextColor(Palette.ink)
                setPadding(0, dp(8), 0, dp(8)); setTextIsSelectable(true)
            })
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        val actions = LinearLayout(context).apply { gravity = Gravity.END; orientation = LinearLayout.HORIZONTAL }
        actions.addView(Button(context).apply {
            text = "返回"; tag = "pet:confirmation:return"; minimumHeight = dp(48)
            setOnClickListener { submit("rejected") }
        }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        actions.addView(Button(context).apply {
            text = "授权"; tag = "pet:confirmation:approve"; minimumHeight = dp(48)
            setTextColor(Palette.accent); setOnClickListener { submit("accepted") }
        }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        body.addView(actions)
        setContentView(body)
    }
    private fun submit(decision: String) {
        if (submitted || !isShowing || !visible() || !request.valid()) { dismiss(); return }
        submitted = true
        dismiss()
        request.decide(decision)
    }
    override fun onStart() {
        super.onStart()
        val metrics = context.resources.displayMetrics
        window?.setGravity(Gravity.CENTER)
        window?.setLayout(minOf(dp(320), metrics.widthPixels - dp(24)).coerceAtLeast(1),
            minOf(dp(300), metrics.heightPixels - dp(48)).coerceAtLeast(1))
        request.expiresAtUnixMillis?.let { main.postDelayed(expiry, (it - System.currentTimeMillis()).coerceAtLeast(0)) }
        if (!request.valid()) dismiss()
    }
    override fun onStop() { main.removeCallbacks(expiry); super.onStop() }
    private fun dp(value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
}
