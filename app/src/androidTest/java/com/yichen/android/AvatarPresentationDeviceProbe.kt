package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.app.Instrumentation
import android.app.UiAutomation
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Rect
import android.graphics.RectF
import android.os.SystemClock
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Real crop windows and message-header Views, synthetic pixels only. No owner, identity or model. */
internal object AvatarPresentationDeviceProbe {
    fun verifyApplicationOnly(instrumentation: Instrumentation, evidence: File): JSONObject {
        fun <T> main(action: () -> T): T {
            var value: T? = null; var failure: Throwable? = null
            instrumentation.runOnMainSync { try { value = action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
            @Suppress("UNCHECKED_CAST") return value as T
        }
        fun tap(view: View) {
            val point = main { IntArray(2).also(view::getLocationOnScreen).let {
                floatArrayOf(it[0] + view.width / 2f, it[1] + view.height / 2f) } }
            val now = SystemClock.uptimeMillis()
            for (action in listOf(MotionEvent.ACTION_DOWN, MotionEvent.ACTION_UP)) {
                val event = MotionEvent.obtain(now, now + if (action == MotionEvent.ACTION_UP) 40 else 0,
                    action, point[0], point[1], 0)
                try { instrumentation.sendPointerSync(event) } finally { event.recycle() }
            }
        }
        fun capture(name: String) {
            val image = checkNotNull(instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).takeScreenshot())
            try { File(evidence, "$name.png").outputStream().use { check(image.compress(Bitmap.CompressFormat.PNG, 100, it)) } }
            finally { image.recycle() }
        }
        main { MaintenanceFixtureActivity.setFixtureFontScale(null) }
        val host = instrumentation.startActivitySync(Intent(instrumentation.targetContext, MaintenanceFixtureActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) as MaintenanceFixtureActivity
        val source = Bitmap.createBitmap(320, 240, Bitmap.Config.ARGB_8888).apply {
            eraseColor(Color.rgb(190, 55, 80))
            Canvas(this).drawRect(160f, 0f, 320f, 240f, android.graphics.Paint().apply { color = Color.rgb(25, 115, 180) })
        }
        return try {
            main { host.showFixture(TextView(host).apply { text = "Synthetic avatar save fixture" }) }
            MaintenanceNativeFrames.await(instrumentation, main { host.window.decorView }, "avatar-save-host")
            val application = verifyPageApplication(host, instrumentation, source, evidence, ::tap, ::capture)
            JSONObject().put("passed", true).put("verification_scope", "focused_original_page_save_and_reopen")
                .put("geometry_matrix_executed", false).put("registered_identity", false)
                .put("user_content_read", false).put("paid_calls", 0).put("page_application", application)
        } finally {
            main { host.finish(); MaintenanceFixtureActivity.setFixtureFontScale(null) }
            source.recycle()
        }
    }

    fun verify(instrumentation: Instrumentation, evidence: File): JSONObject {
        fun <T> main(action: () -> T): T {
            var value: T? = null; var failure: Throwable? = null
            instrumentation.runOnMainSync { try { value = action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
            @Suppress("UNCHECKED_CAST") return value as T
        }
        fun await(code: String, condition: () -> Boolean) {
            val end = SystemClock.elapsedRealtime() + 10_000
            while (SystemClock.elapsedRealtime() < end) { if (condition()) return; SystemClock.sleep(50) }
            error("avatar_fixture_timeout:$code")
        }
        fun capture(name: String) {
            val image = checkNotNull(instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).takeScreenshot())
            try { File(evidence, "$name.png").outputStream().use { check(image.compress(Bitmap.CompressFormat.PNG, 100, it)) } }
            finally { image.recycle() }
        }
        fun tap(view: View) {
            val point = main { IntArray(2).also(view::getLocationOnScreen).let { floatArrayOf(it[0] + view.width / 2f, it[1] + view.height / 2f) } }
            val now = SystemClock.uptimeMillis()
            listOf(MotionEvent.ACTION_DOWN, MotionEvent.ACTION_UP).forEach { action ->
                MotionEvent.obtain(now, now + if (action == MotionEvent.ACTION_UP) 40 else 0, action, point[0], point[1], 0).let {
                    try { instrumentation.sendPointerSync(it) } finally { it.recycle() }
                }
            }
        }
        val cases = JSONArray()
        val diagnostics = JSONObject().put("schema_version", 1).put("synthetic_fixture_only", true)
        val diagnosticFile = File(evidence, "avatar-window-diagnostics.json")
        fun rect(value: Rect) = JSONObject().put("left", value.left).put("top", value.top)
            .put("right", value.right).put("bottom", value.bottom)
        fun writeDiagnostics() { diagnosticFile.writeText(diagnostics.toString(), Charsets.UTF_8) }
        var pageEvidence = JSONObject()
        val monitor = instrumentation.addMonitor(MaintenanceFixtureActivity::class.java.name, null, false)
        var activity: MaintenanceFixtureActivity? = null
        var dialog: AlertDialog? = null
        val source = Bitmap.createBitmap(320, 240, Bitmap.Config.ARGB_8888).apply {
            eraseColor(Color.rgb(190, 55, 80))
            Canvas(this).drawRect(160f, 0f, 320f, 240f, android.graphics.Paint().apply { color = Color.rgb(25, 115, 180) })
        }
        try {
            for ((fontScale, percent) in listOf(1f to 100, 1.3f to 150)) {
                main { MaintenanceFixtureActivity.setFixtureFontScale(fontScale) }
                instrumentation.targetContext.startActivity(Intent(instrumentation.targetContext, MaintenanceFixtureActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                await("activity_$fontScale") {
                    val candidate = monitor.lastActivity as? MaintenanceFixtureActivity
                    if (candidate != null && main { !candidate.isDestroyed && !candidate.isFinishing &&
                            candidate.resources.configuration.fontScale == fontScale }) { activity = candidate; true } else false
                }
                for ((orientation, label) in listOf(ActivityInfo.SCREEN_ORIENTATION_PORTRAIT to "portrait",
                        ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE to "landscape")) {
                    main { checkNotNull(activity).requestedOrientation = orientation }
                    val expected = if (label == "portrait") Configuration.ORIENTATION_PORTRAIT else Configuration.ORIENTATION_LANDSCAPE
                    await("orientation_$label") {
                        val candidate = monitor.lastActivity as? MaintenanceFixtureActivity
                        if (candidate != null && main { !candidate.isDestroyed && !candidate.isFinishing &&
                                candidate.resources.configuration.orientation == expected }) { activity = candidate; true } else false
                    }
                    val host = checkNotNull(activity)
                    val profile = UiDisplayProfile.resolve(percent)
                    val input = main { EditText(host).apply { hint = "Synthetic keyboard fixture" }.also(host::showFixture) }
                    MaintenanceNativeFrames.await(instrumentation, main { host.window.decorView }, "avatar-host-$label-$percent")
                    var imeBefore = false
                    if (fontScale == 1.3f && label == "portrait") {
                        main { input.requestFocus(); host.getSystemService(InputMethodManager::class.java).showSoftInput(input, InputMethodManager.SHOW_IMPLICIT) }
                        await("actual_ime_before_crop") { main { input.rootWindowInsets?.isVisible(WindowInsets.Type.ime()) == true } }
                        imeBefore = true
                    }
                    for (role in listOf("personal", "persona")) for (confirm in listOf(false, true)) {
                        val done = CountDownLatch(1)
                        var delivered = 0; var result: AvatarCrop? = null
                        dialog = main { MobileAvatarCropper.show(host, profile, source, { true }) {
                            result = it; delivered++; done.countDown()
                        } }
                        val current = checkNotNull(dialog)
                        val decor = main { checkNotNull(current.window).decorView }
                        MaintenanceNativeFrames.await(instrumentation, decor, "avatar-$role-$label-$percent-$confirm")
                        val positive = main { current.getButton(AlertDialog.BUTTON_POSITIVE) }
                        val negative = main { current.getButton(AlertDialog.BUTTON_NEGATIVE) }
                        val geometry = main {
                            val viewport = Rect().also(decor::getWindowVisibleDisplayFrame)
                            val buttons = listOf(positive, negative).map { button ->
                                val visible = Rect(); val hasVisible = button.getGlobalVisibleRect(visible)
                                val origin = IntArray(2).also(button::getLocationOnScreen)
                                val inWindow = IntArray(2).also(button::getLocationInWindow)
                                val screen = Rect(origin[0], origin[1], origin[0] + button.width, origin[1] + button.height)
                                val observation = JSONObject().put("action", if (button === positive) "confirm" else "cancel")
                                    .put("screen", rect(screen)).put("global_visible", rect(visible)).put("has_global_visible", hasVisible)
                                    .put("in_window_x", inWindow[0]).put("in_window_y", inWindow[1])
                                    .put("width", button.width).put("height", button.height)
                                    .put("scale_x", button.scaleX).put("scale_y", button.scaleY).put("alpha", button.alpha)
                                    .put("translation_x", button.translationX).put("translation_y", button.translationY)
                                    .put("text_line_count", button.layout?.lineCount ?: 0)
                                    .put("ancestor_clipping", ancestorClipping(button))
                                Triple(button, visible, screen) to observation
                            }
                            val metrics = host.windowManager.currentWindowMetrics
                            val system = metrics.windowInsets.getInsetsIgnoringVisibility(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                            diagnostics.put("latest", JSONObject().put("role_entry", role).put("orientation", label)
                                .put("percent", percent).put("font_scale", fontScale).put("confirmed", confirm)
                                .put("viewport", rect(viewport)).put("window_metrics", rect(metrics.bounds))
                                .put("system_insets", JSONObject().put("left", system.left).put("top", system.top)
                                    .put("right", system.right).put("bottom", system.bottom))
                                .put("decor_width", decor.width).put("decor_height", decor.height)
                                .put("ime_visible", decor.rootWindowInsets?.isVisible(WindowInsets.Type.ime()) == true)
                                .put("buttons", JSONArray(buttons.map { it.second })))
                                .put("completed_cases", cases.length())
                            writeDiagnostics()
                            for ((bounds, observation) in buttons) {
                                val (button, visible, screen) = bounds
                                check(button.getGlobalVisibleRect(Rect())) { "avatar_button_not_visible" }
                                // getGlobalVisibleRect rounds transformed root coordinates to Ints;
                                // compare clipping in each ancestor's own float coordinate space.
                                check(viewport.contains(screen) && observation.getJSONObject("ancestor_clipping").getBoolean("fully_visible")) { "avatar_button_clipped" }
                                check(button.text.isNotEmpty() && button.layout != null && button.layout.lineCount > 0)
                                check(button.layout.getLineBottom(button.layout.lineCount - 1) <= button.height - button.compoundPaddingTop - button.compoundPaddingBottom) { "avatar_button_label_clipped" }
                                check(button.width >= dp(host, profile.touchTarget) && button.height >= dp(host, profile.touchTarget)) { "avatar_button_touch_target" }
                            }
                            val pixels = Bitmap.createBitmap(positive.width, positive.height, Bitmap.Config.ARGB_8888)
                            var white = 0; var filled = 0
                            try {
                                positive.draw(Canvas(pixels))
                                val baseline = positive.baseline; val metrics = positive.paint.fontMetricsInt
                                val top = (baseline + metrics.ascent).coerceAtLeast(0)
                                val bottom = (baseline + metrics.descent).coerceAtMost(pixels.height)
                                for (y in top until bottom) for (x in positive.compoundPaddingLeft until pixels.width - positive.compoundPaddingRight) {
                                    val color = pixels.getPixel(x, y)
                                    if (Color.alpha(color) > 240 && Color.red(color) > 245 && Color.green(color) > 245 && Color.blue(color) > 245) white++
                                    if (color == Palette.accent) filled++
                                }
                                check(white > 3 && filled > 20) { "avatar_positive_label_or_solid_fill_not_rendered" }
                            } finally { pixels.recycle() }
                            JSONObject().put("confirm_width", positive.width).put("confirm_height", positive.height)
                                .put("cancel_width", negative.width).put("cancel_height", negative.height)
                                .put("visible_white_label_pixels", white).put("solid_accent_pixels", filled)
                        }
                        if (confirm && role == "persona") capture("avatar-crop-$label-$percent")
                        tap(if (confirm) positive else negative)
                        check(done.await(5, TimeUnit.SECONDS) && delivered == 1) { "avatar_click_callback_not_once" }
                        check((result != null) == confirm) { "avatar_confirm_cancel_result_mismatch" }
                        if (confirm) {
                            val crop = checkNotNull(result); check(crop.left >= 0 && crop.top >= 0 && crop.side > 0)
                            val image = crop.render(source)
                            try { check(image.width == 256 && image.height == 256 && image.getPixel(128, 128) != Color.TRANSPARENT) }
                            finally { image.recycle() }
                        }
                        check(!source.isRecycled && source.getPixel(10, 10) == Color.rgb(190, 55, 80))
                        cases.put(geometry.put("role_entry", role).put("orientation", label).put("percent", percent)
                            .put("font_scale", fontScale).put("actual_ime_before_crop", imeBefore)
                            .put("physical_tap", true).put("confirmed", confirm).put("passed", true))
                        dialog = null
                    }
                    if (label == "portrait") {
                        main { verifyHeaders(host, profile, evidence, fontScale) }
                        if (percent == 100) pageEvidence = verifyPageApplication(host, instrumentation, source, evidence, ::tap, ::capture)
                    }
                }
                main { checkNotNull(activity).finish() }; activity = null
            }
            main { MaintenanceFixtureActivity.setFixtureFontScale(null) }
            val hostIntent = Intent(instrumentation.targetContext, MaintenanceFixtureActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            instrumentation.targetContext.startActivity(hostIntent)
            await("late_scope_fixture") {
                val candidate = monitor.lastActivity as? MaintenanceFixtureActivity
                if (candidate != null && main { !candidate.isDestroyed && !candidate.isFinishing }) { activity = candidate; true } else false
            }
            var late: AvatarCrop? = AvatarCrop(0f, 0f, 1f); var callbacks = 0
            dialog = main { MobileAvatarCropper.show(checkNotNull(activity), UiDisplayProfile.resolve(100), source, { false }) { late = it; callbacks++ } }
            MaintenanceNativeFrames.await(instrumentation, main { checkNotNull(dialog?.window).decorView }, "avatar-stale")
            tap(main { checkNotNull(dialog).getButton(AlertDialog.BUTTON_POSITIVE) })
            await("stale_dismiss") { main { callbacks == 1 } }
            check(late == null) { "avatar_stale_scope_accepted" }
            dialog = null
            return JSONObject().put("passed", true).put("cases", cases).put("registered_identity", false)
                .put("user_content_read", false).put("paid_calls", 0).put("source_bitmap_unchanged", true)
                .put("scope_late_confirm_refused", true).put("mask_only_no_image_migration", true)
                .put("chat_header_cache_scope_source_size_and_round_mask", true).put("page_application", pageEvidence)
        } catch (error: Throwable) {
            diagnostics.put("failure", JSONObject().put("type", error.javaClass.simpleName)
                .put("message", error.message.orEmpty())).put("completed_cases", cases.length())
            runCatching { writeDiagnostics() }
            // Preserve the failing window before the cleanup below dismisses it.
            runCatching { capture("avatar-crop-failure") }
            throw error
        } finally {
            main { dialog?.dismiss(); activity?.finish(); MaintenanceFixtureActivity.setFixtureFontScale(null) }
            instrumentation.removeMonitor(monitor); source.recycle()
        }
    }

    private fun verifyHeaders(context: Activity, profile: UiDisplayProfile, evidence: File, fontScale: Float) {
        val source = Bitmap.createBitmap(80, 80, Bitmap.Config.ARGB_8888).apply { eraseColor(Color.MAGENTA) }
        val bytes = ByteArrayOutputStream().also { check(source.compress(Bitmap.CompressFormat.PNG, 100, it)) }.toByteArray()
        source.recycle()
        val url = "data:image/png;base64," + android.util.Base64.encodeToString(bytes, android.util.Base64.NO_WRAP)
        var decodes = 0
        val presentation = ChatIdentityPresentation { value ->
            if (value != null) decodes++
            MobilePersonaAvatarPicker.preview(value)
        }
        val scope = MobileBridgeScopeFence.Scope("SYNTHETIC_AVATAR_SCOPE", 1)
        val bodySp = profile.font(16)
        val group = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Color.WHITE) }
        try {
            for (role in listOf(MessageRole.USER, MessageRole.HUB)) {
                presentation.project(context, scope, role, if (role == MessageRole.USER) "用户昵称与同行头像" else "北辰姓名与圆形头像", url, bodySp, 500)
                repeat(16) { group.addView(ChatIdentityHeader(context, role, false, false, false).also(presentation::attach)) }
            }
            check(decodes == 2) { "avatar_per_message_decode" }
            repeat(8) { presentation.project(context, scope, MessageRole.USER, "用户昵称与同行头像", url, bodySp, 500) }
            check(decodes == 2) { "avatar_unchanged_projection_decode" }
            val width = dp(context, 320)
            group.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
            group.layout(0, 0, group.measuredWidth, group.measuredHeight)
            val header = group.getChildAt(0) as ChatIdentityHeader
            val name = header.findViewWithTag<TextView>("chat:user-name")
            val avatar = header.findViewWithTag<CircularAvatarView>("chat:avatar:user")
            check(avatar.right < name.left && name.right <= header.width && header.avatarEdge in
                (name.lineHeight * 1.5f).toInt()..(name.lineHeight * 2f).toInt()) { "avatar_header_geometry" }
            val image = Bitmap.createBitmap(header.width, header.height, Bitmap.Config.ARGB_8888)
            try {
                header.draw(Canvas(image))
                check(Color.alpha(image.getPixel(avatar.left, avatar.top)) == 0) { "avatar_square_corner_not_masked" }
                check(image.getPixel(avatar.left + avatar.width / 2, avatar.top + avatar.height / 2) == Color.MAGENTA)
                File(evidence, "chat-identity-${profile.percent}-font$fontScale.png").outputStream()
                    .use { check(image.compress(Bitmap.CompressFormat.PNG, 100, it)) }
            } finally { image.recycle() }
            presentation.project(context, scope, MessageRole.USER, "用户昵称与同行头像", url, bodySp * 1.5f, 500)
            check(decodes == 3) { "avatar_size_cache_not_refreshed" }
            presentation.project(context, scope.copy(generation = 2), MessageRole.USER, "新身份", null, bodySp, 500)
            check(decodes == 3) { "avatar_locked_scope_decoded_old_image" }
            presentation.project(context, scope.copy(generation = 2), MessageRole.HUB, "读取失败", "invalid-image", bodySp, 500)
            check(group.findViewWithTag<CircularAvatarView>("chat:avatar:hub").drawable != null) { "avatar_failure_fallback_missing" }
        } finally { presentation.release() }
    }

    private fun dp(context: android.content.Context, value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()

    private fun ancestorClipping(view: View): JSONObject {
        fun rect(value: RectF) = JSONObject().put("left", value.left).put("top", value.top)
            .put("right", value.right).put("bottom", value.bottom)
        val projected = RectF(0f, 0f, view.width.toFloat(), view.height.toFloat())
        val parents = JSONArray()
        var child = view
        var fullyVisible = true
        while (child.parent is ViewGroup) {
            val parent = child.parent as ViewGroup
            child.matrix.mapRect(projected)
            projected.offset((child.left - parent.scrollX).toFloat(), (child.top - parent.scrollY).toFloat())
            val bounds = RectF(0f, 0f, parent.width.toFloat(), parent.height.toFloat())
            val padded = RectF(parent.paddingLeft.toFloat(), parent.paddingTop.toFloat(),
                (parent.width - parent.paddingRight).toFloat(), (parent.height - parent.paddingBottom).toFloat())
            val explicit = parent.clipBounds?.let(::RectF)
            val visible = (!parent.clipChildren || bounds.contains(projected)) &&
                (!parent.clipToPadding || padded.contains(projected)) && (explicit == null || explicit.contains(projected))
            fullyVisible = fullyVisible && visible
            parents.put(JSONObject().put("class", parent.javaClass.simpleName).put("projected", rect(projected))
                .put("bounds", rect(bounds)).put("padded_bounds", rect(padded)).put("clip_children", parent.clipChildren)
                .put("clip_to_padding", parent.clipToPadding).put("explicit_clip", explicit?.let(::rect) ?: JSONObject.NULL)
                .put("fully_visible", visible))
            child = parent
        }
        return JSONObject().put("fully_visible", fullyVisible).put("parents", parents)
    }

    private fun verifyPageApplication(host: MaintenanceFixtureActivity, instrumentation: Instrumentation,
        source: Bitmap, evidence: File, tap: (View) -> Unit, capture: (String) -> Unit): JSONObject {
        fun <T> main(action: () -> T): T {
            var value: T? = null; var failure: Throwable? = null
            instrumentation.runOnMainSync { try { value = action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
            @Suppress("UNCHECKED_CAST") return value as T
        }
        fun await(code: String, condition: () -> Boolean) {
            val end = SystemClock.elapsedRealtime() + 10_000
            while (SystemClock.elapsedRealtime() < end) { if (condition()) return; SystemClock.sleep(50) }
            error("avatar_page_timeout:$code")
        }
        fun encode(crop: AvatarCrop): String {
            val image = crop.render(source)
            try {
                val bytes = ByteArrayOutputStream().also { check(image.compress(Bitmap.CompressFormat.PNG, 100, it)) }.toByteArray()
                return "data:image/png;base64," + android.util.Base64.encodeToString(bytes, android.util.Base64.NO_WRAP)
            } finally { image.recycle() }
        }
        fun displayed(view: View, value: String) {
            val drawable = (view as android.widget.ImageView).drawable as? android.graphics.drawable.BitmapDrawable
                ?: error("avatar_page_bitmap_not_applied")
            val expected = checkNotNull(MobilePersonaAvatarPicker.preview(value))
            try { check(drawable.bitmap.sameAs(expected)) { "avatar_page_display_not_crop_output" } }
            finally { expected.recycle() }
            check(view is CircularAvatarView) { "avatar_page_not_circular" }
        }
        var chosen: String? = null
        var cropDialog: AlertDialog? = null
        val profile = UiDisplayProfile.resolve(100)
        val workspace = File(evidence, "isolated-personal-profile").canonicalFile.apply { check(mkdirs()) }
        var current = true
        val binding = ChatBackgroundBinding(workspace, "SYNTHETIC_AVATAR_PAGE", 1) { current }
        var personalPage: PersonalProfilePage? = null
        var model: MobilePersonalProfile? = null
        var personaPage: PersonaPage? = null
        val weather = main { MobileWeather(host, { null }, changed = {}) }
        fun picker(reply: (String?, Int?) -> Unit) {
            cropDialog = MobileAvatarCropper.show(host, profile, source, { current }) { crop ->
                val value = crop?.let(::encode)
                if (value != null) chosen = value
                reply(value, null)
            }
        }
        fun finishCrop(confirm: Boolean) {
            val dialog = main { checkNotNull(cropDialog) }
            MaintenanceNativeFrames.await(instrumentation, main { checkNotNull(dialog.window).decorView }, "avatar-page-crop")
            tap(main { dialog.getButton(if (confirm) AlertDialog.BUTTON_POSITIVE else AlertDialog.BUTTON_NEGATIVE) })
            await("crop_callback") { main { !dialog.isShowing } }
            cropDialog = null
        }
        try {
            model = main { MobilePersonalProfile(host, { binding }) { personalPage?.project() }.also { it.refresh() } }
            await("personal_read") { main { model?.values() != null } }
            fun buildPersonal(): PersonalProfilePage = PersonalProfilePage(host, profile, checkNotNull(model),
                { JSONObject().put("authenticated", true).put("account_name", "synthetic-account").put("display_name", "合成用户") },
                ::picker, weather).also { personalPage = it; host.showFixture(it) }
            val personal = main { buildPersonal() }
            MaintenanceNativeFrames.await(instrumentation, personal, "personal-identity-layout")
            main {
                val nickname = personal.findViewWithTag<View>("profile:nickname")
                val account = personal.findViewWithTag<View>("profile:account")
                val introduction = personal.findViewWithTag<View>("profile:introduction")
                check(nickname.parent === account.parent) { "personal_identity_fields_separated" }
                check(introduction.parent === personal) { "personal_introduction_not_full_width" }
                val identity = (nickname.parent as View).parent as View
                check(identity.parent === personal && identity.bottom <= introduction.top) {
                    "personal_introduction_overlaps_identity"
                }
                check(introduction.width == personal.width - personal.paddingLeft - personal.paddingRight)
            }
            val originalPersonal = main { checkNotNull(personal.checkpoint()).toString() }
            main { check(personal.findViewWithTag<View>("profile:select-avatar").performClick()) }
            finishCrop(false)
            check(main { personal.checkpoint().toString() } == originalPersonal) { "personal_cancel_changed_draft" }
            main { check(personal.findViewWithTag<View>("profile:select-avatar").performClick()) }
            finishCrop(true)
            val output = checkNotNull(chosen)
            main {
                check(personal.checkpoint()!!.getString("avatar") == output && personal.dirty())
                displayed(personal.findViewWithTag("profile:avatar"), output)
                check(model!!.values()!!.avatar == null) { "personal_crop_saved_before_page_save" }
                check(personal.findViewWithTag<View>("profile:save").performClick())
            }
            await("personal_unified_save") { main { model?.values()?.avatar == output && model?.saving == false } }
            check(main { PersonalProfileStore(host, workspace).snapshot().values.avatar == output }) { "personal_native_store_readback_mismatch" }
            main { personal.release(); model?.release(); personalPage = null
                model = MobilePersonalProfile(host, { binding }) { personalPage?.project() }.also { it.refresh() } }
            await("personal_reopen") { main { model?.values()?.avatar == output } }
            val reopened = main { buildPersonal() }
            MaintenanceNativeFrames.await(instrumentation, main { host.window.decorView }, "personal-avatar-reopened")
            main { check(reopened.checkpoint()!!.getString("avatar") == output); displayed(reopened.findViewWithTag("profile:avatar"), output) }
            capture("personal-avatar-confirm-save-reopen")
            File(evidence, "confirmed-avatar.png").writeBytes(android.util.Base64.decode(output.substringAfter(";base64,"), android.util.Base64.DEFAULT))

            val scope = "SYNTHETIC_PERSONA_AVATAR_PAGE"
            val initial = JSONObject().put("appearance", JSONObject().put("ai_name", "合成北辰").put("avatar_data_url", JSONObject.NULL))
                .put("personality", "只用于头像界面测试，不调用模型。")
                .put("work_modes", JSONArray().put(JSONObject().put("mode_id", 1).put("title", "日常").put("prompt", "合成状态")))
                .put("work_mode_selection", JSONObject().put("scope_key", scope).put("mode_id", 1)).put("expected_base_revision", "fixture-revision")
            var submitted: JSONObject? = null; var creates = 0
            val persona = main { PersonaPage(host, profile, { operation, payload, reply ->
                when (operation) {
                    "snapshot" -> reply(JSONObject(initial.toString()), null)
                    "proposals" -> reply(JSONObject().put("records", JSONArray()).put("total", 0), null)
                    "create" -> { submitted = JSONObject(payload.toString()); creates++
                        reply(JSONObject().put("proposal_id", "SYNTHETIC_AVATAR_PENDING").put("state", "pending"), null) }
                    else -> error("avatar_fixture_unrequested_persona_operation:$operation")
                }
            }, { scope }, selectAvatar = ::picker).also { personaPage = it; host.showFixture(it); it.project(scope) } }
            val originalPersona = main { checkNotNull(persona.checkpoint()).toString() }
            main { check(persona.findViewWithTag<View>("persona:avatar-choose").performClick()) }
            finishCrop(false)
            check(main { persona.checkpoint().toString() } == originalPersona) { "persona_cancel_changed_draft" }
            main { check(persona.findViewWithTag<View>("persona:avatar-choose").performClick()) }
            finishCrop(true)
            val personaOutput = checkNotNull(chosen)
            main {
                check(persona.checkpoint()!!.getJSONObject("basic_persona").getJSONObject("appearance").getString("avatar_data_url") == personaOutput)
                displayed(persona.findViewWithTag("persona:avatar-preview"), personaOutput)
                check(creates == 0 && initial.getJSONObject("appearance").isNull("avatar_data_url")) { "persona_crop_bypassed_governance" }
                persona.findViewWithTag<EditText>("persona:reason").setText("合成头像裁剪统一保存验证")
                check(persona.findViewWithTag<View>("persona:create").performClick())
                check(creates == 1 && submitted?.getJSONObject("basic_persona")?.getJSONObject("appearance")?.getString("avatar_data_url") == personaOutput)
                check(initial.getJSONObject("appearance").isNull("avatar_data_url")) { "persona_pending_proposal_claimed_applied" }
            }
            return JSONObject().put("passed", true).put("personal_actual_crop_to_draft_to_unique_save", true)
                .put("personal_actual_atomic_store_readback_and_reopened_page", true)
                .put("persona_actual_crop_to_draft_and_unique_save_payload", true)
                .put("persona_transport", "labelled_pending_proposal_port_only_not_persistence")
                .put("persona_durable_governance_adoption", "separate_real_host_fixture_required")
                .put("both_cancelled_drafts_unchanged", true).put("user_data_written", false)
        } finally {
            current = false
            main { cropDialog?.dismiss(); personalPage?.release(); model?.release(); personaPage?.release(); weather.release() }
        }
    }
}
