package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.text.Layout
import android.text.SpannableString
import android.text.Spanned
import android.text.method.LinkMovementMethod
import android.text.style.ClickableSpan
import android.text.style.StyleSpan
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast

internal class IdentityGuidance(
    private val activity: Activity,
    private val profile: UiDisplayProfile,
    private val command: (Int, Int, Boolean) -> Button,
) {
    private var creationDialog: AlertDialog? = null

    internal class Disclosure(val view: View, private val update: (Boolean) -> Unit) {
        fun collapse() = update(false)
    }

    fun crossDevice(login: Boolean): Disclosure = disclosure(
        R.string.ui_identity_guidance_devices, "identity:guidance-cross-device",
    ) {
        if (login) {
            paragraph(R.string.ui_identity_guidance_login, R.string.ui_identity_login,
                R.string.ui_identity_registration, R.string.ui_identity_existing)
        } else {
            heading(R.string.ui_identity_guidance_shared_credential)
            paragraph(R.string.ui_identity_guidance_new_only, R.string.ui_identity_new_user)
            step(1) { paragraph(R.string.ui_identity_guidance_import_copy) }
            step(2) { paragraph(R.string.ui_identity_guidance_import_select,
                R.string.ui_identity_existing, R.string.ui_identity_select_file) }
            step(3) { paragraph(R.string.ui_identity_guidance_import_fields) }
            paragraph(R.string.ui_identity_guidance_import_note, top = 12)
        }
    }

    fun backup(): Disclosure = disclosure(R.string.ui_identity_guidance_save, "identity:guidance-save") {
        heading(R.string.ui_identity_guidance_save_title)
        paragraph(R.string.ui_identity_guidance_save_intro)
        step(1) { paragraph(R.string.ui_identity_guidance_save_export, R.string.ui_identity_export) }
        step(2) { paragraph(R.string.ui_identity_guidance_save_copy) }
        step(3) { paragraph(R.string.ui_identity_guidance_save_restore,
            R.string.ui_identity_existing, R.string.ui_identity_new_user) }
        paragraph(R.string.ui_identity_guidance_save_note, top = 12)
    }

    fun confirmCreation(anchor: View, onExisting: () -> Unit, onCreate: () -> Unit) {
        if (!anchor.isAttachedToWindow || activity.isFinishing || activity.isDestroyed || creationDialog != null) return
        val contents = column().apply {
            tag = "identity:creation-confirm"
            val inset = gap(20)
            setPaddingRelative(inset, gap(6), inset, gap(16))
            step(1) {
                heading(R.string.ui_identity_guidance_confirm_new)
                paragraph(R.string.ui_identity_guidance_confirm_existing, R.string.ui_identity_existing, top = 4)
            }
            step(2) {
                heading(R.string.ui_identity_guidance_confirm_custody)
                paragraph(R.string.ui_identity_guidance_confirm_custody_body, top = 4)
                paragraph(R.string.ui_identity_guidance_github, top = 8)
                val source = SpannableString(ANDROID_SOURCE_HOST).apply {
                    setSpan(object : ClickableSpan() {
                        override fun onClick(widget: View) = openSource()
                    }, 0, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
                addView(copy(source, 16).apply {
                    tag = "identity:confirm-source"
                    gravity = Gravity.START or Gravity.CENTER_VERTICAL
                    minHeight = dp(profile.touchTarget)
                    setLinkTextColor(Palette.accent)
                    setTextIsSelectable(true)
                    movementMethod = LinkMovementMethod.getInstance()
                }, fullWidth(0))
            }
            step(3) {
                heading(R.string.ui_identity_guidance_confirm_law)
                paragraph(R.string.ui_identity_guidance_confirm_law_body, top = 4)
            }
        }
        val scrolling = ScrollView(activity).apply { addView(contents) }
        val dialog = AlertDialog.Builder(activity).setTitle(R.string.ui_identity_guidance_confirm_title)
            .setView(scrolling).create()
        val detach = object : View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(view: View) = Unit
            override fun onViewDetachedFromWindow(view: View) { dialog.dismiss() }
        }
        dialog.setOnDismissListener {
            anchor.removeOnAttachStateChangeListener(detach)
            if (creationDialog === dialog) creationDialog = null
        }
        fun choose(next: () -> Unit) {
            if (!dialog.isShowing || !anchor.isAttachedToWindow) return
            dialog.dismiss()
            next()
        }
        contents.addView(action(R.string.ui_identity_existing, R.drawable.ic_ui_layers, false).apply {
            tag = "identity:confirm-existing"
            setOnClickListener { choose(onExisting) }
        }, fullWidth(20))
        contents.addView(action(R.string.ui_cancel, R.drawable.ic_ui_x, false).apply {
            tag = "identity:confirm-cancel"
            setOnClickListener { dialog.dismiss() }
        }, fullWidth(6))
        contents.addView(action(R.string.ui_identity_guidance_create, R.drawable.ic_ui_check, true).apply {
            tag = "identity:confirm-create"
            setOnClickListener { choose(onCreate) }
        }, fullWidth(6))
        creationDialog = dialog
        anchor.addOnAttachStateChangeListener(detach)
        dialog.setCanceledOnTouchOutside(true)
        dialog.show()
    }

    private fun openSource() {
        val browser = Intent(Intent.ACTION_VIEW, Uri.parse("https://$ANDROID_SOURCE_HOST"))
            .addCategory(Intent.CATEGORY_BROWSABLE)
        try {
            activity.startActivity(browser)
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(activity, R.string.ui_identity_guidance_source_unavailable, Toast.LENGTH_SHORT).show()
        } catch (_: SecurityException) {
            Toast.makeText(activity, R.string.ui_identity_guidance_source_unavailable, Toast.LENGTH_SHORT).show()
        }
    }

    private fun disclosure(title: Int, tag: String, build: LinearLayout.() -> Unit): Disclosure {
        val body = column().apply {
            visibility = View.GONE
            setPaddingRelative(gap(4), gap(8), gap(4), gap(8))
            build()
        }
        val toggle = action(title, R.drawable.ic_ui_chevron_right, false).apply {
            this.tag = tag
            gravity = Gravity.START or Gravity.CENTER_VERTICAL
        }
        fun expand(show: Boolean) {
            body.visibility = if (show) View.VISIBLE else View.GONE
            toggle.stateDescription = activity.getText(if (show) R.string.ui_identity_guidance_expanded
                else R.string.ui_identity_guidance_collapsed)
            val icon = activity.getDrawable(if (show) R.drawable.ic_ui_chevron_down
                else R.drawable.ic_ui_chevron_right)?.mutate()?.apply {
                val edge = dp(profile.chevron)
                setBounds(0, 0, edge, edge)
            }
            toggle.setCompoundDrawablesRelative(null, null, icon, null)
        }
        toggle.setOnClickListener { expand(body.visibility != View.VISIBLE) }
        expand(false)
        return Disclosure(column().apply { addView(toggle, fullWidth(0)); addView(body, fullWidth(0)) }, ::expand)
    }

    private fun LinearLayout.step(number: Int, build: LinearLayout.() -> Unit) {
        val marker = TextView(activity).apply {
            text = number.toString()
            textSize = profile.font(14)
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Palette.accent)
            gravity = Gravity.CENTER
            minWidth = dp(24)
            minHeight = dp(24)
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Palette.accentSoft)
            }
        }
        addView(LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.TOP
            addView(marker, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT).apply { marginEnd = gap(8) })
            addView(column().apply(build), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        }, fullWidth(12))
    }

    private fun LinearLayout.heading(resource: Int) {
        addView(copy(activity.getText(resource), 16).apply {
            setTypeface(typeface, Typeface.BOLD)
            setAccessibilityHeading(true)
        }, fullWidth(0))
    }

    private fun LinearLayout.paragraph(resource: Int, vararg actions: Int, top: Int = 0) {
        val words = actions.map { activity.getString(it) }
        val text = if (words.isEmpty()) activity.getText(resource) else
            SpannableString(activity.getString(resource, *words.toTypedArray())).apply {
                words.forEach { word ->
                    val at = indexOf(word)
                    if (at >= 0) setSpan(StyleSpan(Typeface.BOLD), at, at + word.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
            }
        addView(copy(text, 16), fullWidth(top))
    }

    private fun copy(value: CharSequence, baseline: Int) = TextView(activity).apply {
        text = value
        textSize = profile.font(baseline)
        letterSpacing = 0f
        setTextColor(Palette.ink)
        breakStrategy = Layout.BREAK_STRATEGY_HIGH_QUALITY
    }

    private fun action(title: Int, icon: Int, primary: Boolean) = command(title, icon, primary).apply {
        setSingleLine(false)
        maxLines = Int.MAX_VALUE
        ellipsize = null
        letterSpacing = 0f
        setTypeface(typeface, Typeface.BOLD)
    }

    private fun column() = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
    private fun fullWidth(top: Int) = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
        ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = gap(top) }
    private fun gap(value: Int) = dp(profile.spacing(value))
    private fun dp(value: Int) = (value * activity.resources.displayMetrics.density + .5f).toInt()

    private companion object {
        const val ANDROID_SOURCE_HOST = "github.com/fubukinoneco/yichen-android"
    }
}
