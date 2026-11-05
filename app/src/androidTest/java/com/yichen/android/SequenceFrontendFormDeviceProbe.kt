package com.yichen.android

import android.app.Instrumentation
import android.view.View
import android.view.ViewGroup
import android.widget.CheckBox
import android.widget.EditText
import android.widget.RadioButton
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.Switch
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Real Android controls with synthetic schemas/input, not a Run or user authorization. */
internal object SequenceFrontendFormDeviceProbe {
    fun run(instrumentation: Instrumentation, activity: MainActivity,
        screenshot: (String) -> Unit = {}): JSONObject {
        val report = JSONObject().put("ui_fixture", true).put("real_android_controls", true)
            .put("business_run", false).put("interaction_submitted", false)
            .put("model_calls", 0).put("user_settings_changed", false)
        val checks = JSONArray()
        fun <T> main(action: () -> T): T {
            val value = AtomicReference<T>()
            val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { value.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }
            return value.get()
        }
        fun assertCase(name: String, action: () -> Unit) { main(action); checks.put(name) }
        fun make(schema: JSONObject) = SequenceFrontendForm(activity, UiDisplayProfile.resolve(100), schema)
        fun text(form: SequenceFrontendForm, path: String, value: String) {
            form.findViewWithTag<EditText>("sequence:input:$path").setText(value)
        }
        fun invalid(form: SequenceFrontendForm) {
            check(runCatching { form.replyText() }.exceptionOrNull() is IllegalArgumentException)
            val notice = form.findViewWithTag<TextView>("sequence:form-error")
            check(notice.visibility == View.VISIBLE && notice.text.isNotBlank())
        }
        fun objectSchema() = JSONObject("""{"type":"object","properties":{
            "name":{"type":"string","minLength":1,"default":"not a user answer"},
            "count":{"type":"integer","minimum":1},"amount":{"type":"number","minimum":0},
            "enabled":{"type":"boolean","default":true},"kind":{"type":"string","enum":["friend","task"]},
            "note":{"type":"string","default":"not an optional answer"},
            "optional_bool":{"type":"boolean","default":true},
            "nested":{"type":"object","properties":{"reason":{"type":"string","minLength":1}},"required":["reason"]}},
            "required":["name","count","amount","enabled","kind"]}""")
        lateinit var form: SequenceFrontendForm
        assertCase("no_schema_default_or_first_enum_false_answer") {
            form = make(objectSchema())
            check(form.findViewWithTag<EditText>("sequence:input:/name").text.isEmpty())
            check(!form.findViewWithTag<CheckBox>("sequence:include:/note").isChecked)
            check(form.findViewWithTag<Spinner>("sequence:enum:/kind").selectedItemPosition == 0)
            invalid(form)
            check(form.findViewWithTag<TextView>("sequence:error:/name").visibility == View.VISIBLE)
        }
        assertCase("native_typed_object_and_optional_omission") {
            text(form, "/name", "原样 \"文字\"\n第二行")
            text(form, "/count", "7")
            text(form, "/amount", "1.25")
            invalid(form)
            form.findViewWithTag<RadioButton>("sequence:boolean:/enabled:false").performClick()
            invalid(form)
            form.findViewWithTag<Spinner>("sequence:enum:/kind").setSelection(2)
            val value = JSONObject(form.replyText())
            check(value.getString("name") == "原样 \"文字\"\n第二行")
            check(value.getInt("count") == 7 && value.getDouble("amount") == 1.25)
            check(!value.getBoolean("enabled") && value.getString("kind") == "task")
            check(!value.has("note") && !value.has("optional_bool") && !value.has("nested"))
        }
        assertCase("explicit_empty_false_and_nested_optional_answers") {
            form.findViewWithTag<CheckBox>("sequence:include:/note").performClick()
            form.findViewWithTag<CheckBox>("sequence:include:/optional_bool").performClick()
            invalid(form)
            form.findViewWithTag<RadioButton>("sequence:boolean:/optional_bool:false").performClick()
            form.findViewWithTag<CheckBox>("sequence:include:/nested").performClick()
            invalid(form)
            text(form, "/nested/reason", "手动输入")
            val value = JSONObject(form.replyText())
            check(value.getString("note").isEmpty() && !value.getBoolean("optional_bool"))
            check(value.getJSONObject("nested").getString("reason") == "手动输入")
        }
        assertCase("native_numeric_type_bounds_and_no_rounding") {
            text(form, "/count", "0"); invalid(form)
            text(form, "/count", "1.5"); invalid(form)
            text(form, "/count", "7")
            text(form, "/amount", "1e2")
            check(JSONObject(form.replyText()).getDouble("amount") == 100.0)
            text(form, "/amount", "+1"); invalid(form)
            text(form, "/amount", "1.25")
            val integer = make(JSONObject("""{"type":"integer"}"""))
            text(integer, "", "9223372036854775808")
            check(integer.replyText() == "9223372036854775808")
            val boolean = make(JSONObject("""{"type":"boolean","default":false}"""))
            invalid(boolean)
            boolean.findViewWithTag<RadioButton>("sequence:boolean::false").performClick()
            check(boolean.replyText() == "false")
        }
        assertCase("root_string_original_text_and_explicit_enum") {
            val string = make(JSONObject("""{"type":"string","default":"must stay blank"}"""))
            check(string.replyText().isEmpty())
            text(string, "", "  原始文本\n\"引号\"  ")
            check(string.replyText() == "  原始文本\n\"引号\"  ")
            val choice = make(JSONObject("""{"enum":["one","two"]}"""))
            invalid(choice)
            choice.findViewWithTag<Spinner>("sequence:enum:").setSelection(2)
            check(choice.replyText() == "\"two\"")
        }
        assertCase("explicit_json_mode_never_generates_answer_or_schema_verdict") {
            form.findViewWithTag<Switch>("sequence:json-mode").performClick()
            val input = form.findViewWithTag<EditText>("sequence:json")
            check(input.text.isEmpty())
            // Valid JSON, intentionally not the fixture's required schema: only the backend judges that.
            input.setText("{\"raw\":[1,true]}")
            check(form.replyText() == "{\"raw\":[1,true]}")
            for (bad in listOf("{\"x\":NaN}", "{'x':1}", "[1,]", "1,2", "/* comment */{}")) {
                input.setText(bad); invalid(form)
            }
        }
        assertCase("array_combination_ref_and_large_schema_json_fallback") {
            val properties = JSONObject()
            repeat(65) { properties.put("field$it", JSONObject().put("type", "string")) }
            var deep = JSONObject().put("type", "string")
            repeat(6) { deep = JSONObject().put("type", "object").put("properties", JSONObject().put("child", deep)) }
            val fixtures = listOf(JSONObject("""{"type":"array","items":{"type":"integer"}}"""),
                JSONObject("""{"anyOf":[{"type":"integer"},{"type":"boolean"}]}"""),
                JSONObject().put("\$ref", "#"),
                JSONObject().put("type", "object").put("properties", properties), deep,
                JSONObject().put("type", "object").put("description", "x".repeat(65_537)))
            fixtures.forEach { spec ->
                val fallback = make(spec)
                val input = fallback.findViewWithTag<EditText>("sequence:json")
                check(input.parent is View && (input.parent as View).visibility == View.VISIBLE)
                check(fallback.findViewWithTag<View>("sequence:field:") == null)
                input.setText("[1,2]")
                check(fallback.replyText() == "[1,2]")
            }
            val scalar = make(JSONObject("""{"anyOf":[{"type":"integer"},{"type":"boolean"}]}"""))
            scalar.findViewWithTag<EditText>("sequence:json").setText("true")
            check(scalar.replyText() == "true")
        }
        assertCase("64_fields_and_bounded_json_and_input") {
            val properties = JSONObject()
            repeat(64) { properties.put("field$it", JSONObject().put("type", "string")) }
            val maximum = make(JSONObject().put("type", "object").put("properties", properties))
            check(maximum.findViewWithTag<View>("sequence:field:/field63") != null)
            check(JSONObject(maximum.replyText()).length() == 0)
            val string = make(JSONObject().put("type", "string"))
            text(string, "", "x".repeat(32_769)); invalid(string)
            val raw = make(JSONObject().put("type", "array"))
            raw.findViewWithTag<EditText>("sequence:json").setText("[".repeat(34) + "0" + "]".repeat(34))
            invalid(raw)
        }
        val parent = main { activity.window.decorView as ViewGroup }
        var overlay: ScrollView? = null
        try {
            main {
                val display = SequenceFrontendForm(activity, UiDisplayProfile.resolve(100), objectSchema())
                overlay = ScrollView(activity).apply { setBackgroundColor(Palette.background); addView(display) }
                parent.addView(overlay, ViewGroup.LayoutParams(-1, -1))
                UiDisplayProfile.supported.forEach { percent ->
                    val candidate = SequenceFrontendForm(activity, UiDisplayProfile.resolve(percent), objectSchema())
                    val width = (320 * activity.resources.displayMetrics.density).toInt()
                    candidate.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                        View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
                    candidate.layout(0, 0, candidate.measuredWidth, candidate.measuredHeight)
                    check(candidate.measuredWidth == width && candidate.measuredHeight > 0)
                    check(candidate.findViewWithTag<EditText>("sequence:input:/name").measuredWidth > 0)
                }
            }
            instrumentation.waitForIdleSync()
            screenshot("sequence-frontend-form-ui-fixture")
            checks.put("five_profiles_small_width_real_view_fixture")
        } finally { main { overlay?.let { parent.removeView(it) } } }
        return report.put("checks", checks).put("passed", true)
    }
}
