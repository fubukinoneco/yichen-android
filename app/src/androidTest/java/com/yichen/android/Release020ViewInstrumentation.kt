package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Bundle
import android.view.ContextThemeWrapper
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference
import java.util.zip.ZipInputStream

/** Real Android layout/scroll/export code with synthetic views; no identity or model admission. */
class Release020ViewInstrumentation : Instrumentation() {
    override fun onCreate(arguments: Bundle?) { super.onCreate(arguments); start() }

    override fun onStart() {
        val report = JSONObject().put("passed", false).put("paid_model_calls", 0)
            .put("synthetic_views", true).put("identity_created", false)
        val failure = AtomicReference<Throwable?>()
        val checks = JSONArray()
        try {
            val info = targetContext.packageManager.getPackageInfo(targetContext.packageName, 0)
            check(info.versionName == "0.2.0" && info.longVersionCode == 83L)
            runOnMainSync {
                try {
                    val context = ContextThemeWrapper(targetContext, android.R.style.Theme_Material_Light_NoActionBar)
                    val scroll = LocalChatScrollView(context)
                    val content = TextView(context).apply { text = "SYNTHETIC Android scroll validation" }
                    scroll.addView(content, ViewGroup.LayoutParams(320, 1600))
                    fun layout(height: Int, contentHeight: Int) {
                        content.layoutParams.height = contentHeight
                        // ScrollView measures its child with UNSPECIFIED height.
                        content.minimumHeight = contentHeight
                        content.requestLayout()
                        scroll.requestLayout()
                        scroll.measure(View.MeasureSpec.makeMeasureSpec(320, View.MeasureSpec.EXACTLY),
                            View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY))
                        scroll.layout(0, 0, 320, height)
                    }
                    scroll.bindConversation("synthetic-a", 0, true)
                    scroll.setViewportActive(true)
                    layout(480, 1600)
                    check(scroll.scrollY == 1120 && scroll.viewport().followBottom) {
                        "initial child=${content.height} viewport=${scroll.height} scroll=${scroll.scrollY} follow=${scroll.viewport().followBottom}"
                    }
                    layout(480, 1900)
                    check(scroll.scrollY == 1420 && scroll.viewport().followBottom)
                    layout(320, 1900)
                    check(scroll.scrollY == 1580 && scroll.viewport().followBottom)
                    checks.put("bottom_follows_message_growth_and_keyboard_resize")
                    scroll.onNestedScroll(content, 0, 0, 0, -240)
                    check(!scroll.viewport().followBottom && scroll.scrollY < 1580)
                    val reading = scroll.scrollY
                    layout(320, 2200)
                    check(scroll.scrollY == reading && !scroll.viewport().followBottom)
                    checks.put("user_scroll_up_keeps_reading_position_on_append")
                    scroll.onNestedScroll(content, 0, 0, 0, 5000)
                    check(scroll.viewport().followBottom && scroll.scrollY == 1880)
                    layout(320, 2400)
                    check(scroll.scrollY == 2080)
                    checks.put("user_return_to_bottom_restores_follow")
                    scroll.preserveForHistoryPrepend { content.measuredHeight }
                    layout(320, 2700)
                    check(scroll.scrollY == 2380 && !scroll.viewport().followBottom)
                    checks.put("history_prepend_preserves_anchor")
                    scroll.bindConversation("synthetic-b", 40, false)
                    layout(480, 2700)
                    check(scroll.scrollY == 40 && !scroll.viewport().followBottom)
                    checks.put("conversation_switch_does_not_reuse_prior_scroll")

                    val profile = UiDisplayProfile.resolve(100)
                    val panel = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
                    fun labels(view: View): String = (if (view is TextView) view.text.toString() else "") +
                        if (view is ViewGroup) (0 until view.childCount).joinToString { labels(view.getChildAt(it)) } else ""
                    for ((name, mime) in listOf("SYNTHETIC-image.png" to "image/png", "SYNTHETIC-sticker.gif" to "image/gif")) {
                        val descriptor = ChatMediaDescriptor(name, name, mime, 10, compactImage = mime == "image/gif")
                        val card = ChatMediaFileCard(context, profile, descriptor) {}
                        check(!labels(card).contains(name) && !card.contentDescription.contains(name))
                        check(descriptor.displayName == name)
                        panel.addView(card)
                    }
                    val document = ChatMediaFileCard(context, profile,
                        ChatMediaDescriptor("doc", "SYNTHETIC-document.txt", "text/plain", 10)) {}
                    check(labels(document).contains("SYNTHETIC-document.txt"))
                    panel.addView(document)
                    for (compact in listOf(false, true)) {
                        val normal = chatMediaImageSize(900, 900, 1080, 2400, 1400, 0.8, compact, false)
                        val quick = chatMediaImageSize(900, 900, 1080, 2400, 1400, 0.8, compact, true)
                        check(quick.first == normal.first / 3 && quick.second == normal.second / 3)
                    }
                    checks.put("image_names_hidden_document_name_retained_quick_size_one_third")
                    panel.measure(View.MeasureSpec.makeMeasureSpec(600, View.MeasureSpec.EXACTLY),
                        View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
                    panel.layout(0, 0, 600, panel.measuredHeight)
                    val directory = File(targetContext.getExternalFilesDir(null), "release-020-views-${UUID.randomUUID()}")
                    check(directory.mkdirs())
                    val bitmap = Bitmap.createBitmap(600, panel.height, Bitmap.Config.ARGB_8888)
                    panel.draw(Canvas(bitmap))
                    File(directory, "media-labels.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
                    bitmap.recycle()
                    report.put("evidence_directory", directory.absolutePath)
                } catch (error: Throwable) { failure.set(error) }
            }
            failure.get()?.let { throw it }
            val output = ByteArrayOutputStream()
            val diagnostic = MobileStartupDiagnostic.capture(JSONObject().put("state", "initializing")
                .put("formal_ready", false).put("account_name", "NEVER-EXPORT-PRIVATE")
                .put("formal_error_code", "mobile.user_data.retention.marker_write_unknown"))
            // Kotlin internal names differ between the debug test and signed release target.
            val writeArchive = diagnostic.javaClass.declaredMethods.single {
                it.name.startsWith("writeArchive\$") && it.parameterTypes.size == 7
            }
            writeArchive.isAccessible = true
            writeArchive.invoke(diagnostic, output, info.versionName, info.longVersionCode,
                android.os.Build.VERSION.SDK_INT, targetContext.packageName,
                emptyList<MobileExitReasons.Record>(), System.currentTimeMillis())
            ZipInputStream(output.toByteArray().inputStream()).use { zip ->
                check(zip.nextEntry.name == "startup-diagnostic.json")
                val text = zip.readBytes().toString(Charsets.UTF_8)
                check(!text.contains("NEVER-EXPORT-PRIVATE") && JSONObject(text).getString("app_version") == "0.2.0")
                check(zip.nextEntry == null)
            }
            checks.put("startup_diagnostic_exports_without_python_or_identity_and_excludes_private_fields")
            report.put("passed", true)
        } catch (error: Throwable) {
            report.put("error", "${error.javaClass.simpleName}: ${error.message}")
                .put("stack", error.stackTraceToString())
        }
        report.put("checks", checks)
        finish(if (report.getBoolean("passed")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
            Bundle().apply { putString("report_json", report.toString()); putString("passed", report.getBoolean("passed").toString()) })
    }
}
