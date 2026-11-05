package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.graphics.Bitmap
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

internal object UiReleaseLayoutProbe {
    fun verify(host: Activity, test: Instrumentation, report: JSONObject, evidence: File) {
        fun <T> main(action: () -> T): T {
            var value: T? = null; var failure: Throwable? = null
            test.runOnMainSync { try { value = action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
            @Suppress("UNCHECKED_CAST") return value as T
        }
        val profile = UiDisplayProfile.resolve(100)
        val parent = main { host.window.decorView as ViewGroup }
        val overlay = main { ScrollView(host).apply { setBackgroundColor(android.graphics.Color.WHITE) }
            .also { parent.addView(it, ViewGroup.LayoutParams(-1, -1)) } }
        fun show(view: View) = main { overlay.removeAllViews(); overlay.addView(view) }
        fun capture(name: String, view: View) {
            MaintenanceNativeFrames.await(test, view, name)
            val bitmap = checkNotNull(test.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).takeScreenshot())
            try { File(evidence, "$name.png").outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) } }
            finally { bitmap.recycle() }
        }
        val result = JSONObject().put("display_percent", 100).put("settings_writes", 0)
            .put("profile_save_and_crop_not_exercised", true)
        report.put("layout", result)
        try {
            val model = main { MobilePersonalProfile(host, { null }, {}) }
            val weather = main { MobileWeather(host, { null }, changed = {}) }
            val personal = main { PersonalProfilePage(host, profile, model,
                { JSONObject().put("authenticated", true).put("account_name", "synthetic-account").put("display_name", "Synthetic User") },
                { error("profile_picker_not_in_layout_scope") }, weather) }
            try {
                show(personal)
                capture("profile-grouping", personal)
                main {
                    val nickname = personal.findViewWithTag<View>("profile:nickname")
                    val account = personal.findViewWithTag<View>("profile:account")
                    val introduction = personal.findViewWithTag<View>("profile:introduction")
                    check(nickname.parent === account.parent)
                    check(introduction.parent === personal)
                    val identity = (nickname.parent as View).parent as View
                    check(identity.parent === personal && identity.bottom <= introduction.top)
                    check(introduction.width == personal.width - personal.paddingLeft - personal.paddingRight)
                }
                result.put("profile_grouping", "shared_identity_group_and_full_width_introduction_actual_attached_views_no_profile_binding")
            } finally { main { personal.release(); model.release(); weather.release() } }
            val cases = main { AdditionalHeaderFixtures.cases(host, profile) }
            val verified = JSONArray()
            try {
                for (fixture in cases.filter { it.name.startsWith("automatic_tasks") }) {
                    val panel = main {
                        val panel = LinearLayout(host).apply { orientation = LinearLayout.VERTICAL }
                        val header = LinearLayout(host).apply { orientation = LinearLayout.HORIZONTAL }
                        val title = TextView(host).apply { setText(R.string.ui_automation) }
                        header.addView(title, LinearLayout.LayoutParams(0, -2, 1f))
                        panel.addView(header); panel.addView(fixture.page)
                        overlay.removeAllViews(); overlay.addView(panel)
                        fixture.open()
                        SettingsPageHeader.merge(header, title, fixture.page as SettingsPageHeaderProvider, profile)
                        fixture.afterHeader()
                        panel
                    }
                    MaintenanceNativeFrames.await(test, panel, fixture.name)
                    main { fixture.verify() }
                    capture(fixture.name, panel)
                    verified.put(JSONObject().put("case", fixture.name).put("passed", true)
                        .put("buttons", "status_expand_collapse_nested_fields_parameters_title_and_handleBack")
                        .put("transport", "synthetic_snapshot_and_detail_only"))
                    main { fixture.close() }
                }
            } finally { main { cases.forEach { it.close() } } }
            result.put("task_cases", verified).put("passed", true)
        } finally { main { parent.removeView(overlay) } }
    }
}
