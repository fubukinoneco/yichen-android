package com.yichen.android

import android.content.Context
import android.text.InputFilter
import android.text.InputType
import android.util.JsonReader
import android.util.JsonToken
import android.util.JsonWriter
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.Spinner
import android.widget.Switch
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.StringReader
import java.io.StringWriter
import java.math.BigDecimal

/** Native input projection only. The original frozen schema remains the final validator. */
internal class SequenceFrontendForm(
    context: Context,
    private val profile: UiDisplayProfile,
    expectedSchema: JSONObject,
) : LinearLayout(context) {
    private val rootIsString = expectedSchema.opt("type") == "string"
    private val schemaText = expectedSchema.toString()
    private val schema = if (schemaText.length <= MAX_SCHEMA_CHARS) JSONObject(schemaText) else null
    private val fields = mutableListOf<Field>()
    private val notice = label("").apply {
        tag = "sequence:form-error"
        setTextColor(Palette.error)
        accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        visibility = View.GONE
    }
    private val nativeBody = LinearLayout(context).apply { orientation = VERTICAL }
    private val rawBody = LinearLayout(context).apply { orientation = VERTICAL }
    private val rawInput = editor("sequence:json", multiline = true)
    private var root: Field? = null
    private var rawMode = true

    init {
        orientation = VERTICAL
        tag = "sequence:frontend-form"
        setPadding(dp(profile.modulePadding), dp(profile.spacing(8)), dp(profile.modulePadding), dp(profile.spacing(8)))
        addView(notice, wide())
        val count = intArrayOf(0)
        val supported = schema?.let { simple(it, 0, count) } == true
        if (supported) {
            root = Field(schema!!, "", context.getString(R.string.ui_sequence_form_reply), required = true)
            nativeBody.addView(root!!.view, wide())
        }
        if (supported && !rootIsString) {
            addView(Switch(context).apply {
                tag = "sequence:json-mode"
                text = context.getString(R.string.ui_sequence_form_json)
                textSize = profile.font(14)
                setTextColor(Palette.ink)
                minHeight = dp(profile.touchTarget)
                setOnCheckedChangeListener { _, enabled -> projectMode(enabled) }
            }, wide())
        }
        rawBody.addView(label(context.getString(if (rootIsString) R.string.ui_sequence_form_reply
            else R.string.ui_sequence_form_json)), wide())
        rawBody.addView(rawInput, wide())
        addView(nativeBody, wide())
        addView(rawBody, wide())
        projectMode(!supported)
    }

    fun replyText(): String {
        check(android.os.Looper.myLooper() == android.os.Looper.getMainLooper())
        notice.visibility = View.GONE
        fields.forEach { it.error.visibility = View.GONE }
        return try { collectReply() }
        catch (error: Exception) {
            if (notice.visibility == View.VISIBLE) throw error
            invalid(null, R.string.ui_sequence_form_invalid_json)
        }
    }

    private fun collectReply(): String {
        val reply = if (rawMode) {
            val value = rawInput.text.toString()
            if (value.length > MAX_REPLY_CHARS) invalid(null, R.string.ui_sequence_form_too_large)
            if (rootIsString) value else {
                try { validateJson(value) }
                catch (_: Exception) { invalid(null, R.string.ui_sequence_form_invalid_json) }
                value.trim()
            }
        } else {
            val answer = root!!.answer()
            if (rootIsString) answer as? String ?: invalid(root, R.string.ui_sequence_form_invalid_field)
            else StringWriter().also { output ->
                JsonWriter(output).use { writer ->
                    writer.beginArray()
                    writeValue(writer, answer)
                    writer.endArray()
                }
            }.toString().let { it.substring(1, it.length - 1) }
        }
        if (reply.length > MAX_REPLY_CHARS) invalid(null, R.string.ui_sequence_form_too_large)
        return reply
    }

    private fun projectMode(raw: Boolean) {
        rawMode = raw
        notice.visibility = View.GONE
        nativeBody.visibility = if (raw) View.GONE else View.VISIBLE
        rawBody.visibility = if (raw) View.VISIBLE else View.GONE
    }

    private inner class Field(val spec: JSONObject, val path: String, val name: String, required: Boolean) {
        val view = LinearLayout(context).apply { orientation = VERTICAL; tag = "sequence:field:$path" }
        val error = label("").apply { tag = "sequence:error:$path"; setTextColor(Palette.error); visibility = View.GONE }
        private val body = LinearLayout(context).apply { orientation = VERTICAL }
        private val kind = kind(spec)
        private val choices = spec.optJSONArray("enum")
        private val members = linkedMapOf<String, Field>()
        private var input: EditText? = null
        private var booleans: RadioGroup? = null
        private var booleanTrue: RadioButton? = null
        private var selection: Spinner? = null
        private val include = if (required) null else CheckBox(context).apply {
            tag = "sequence:include:$path"
            text = context.getString(R.string.ui_sequence_form_optional, name)
            textSize = profile.font(14)
            setTextColor(Palette.ink)
            minHeight = dp(profile.touchTarget)
        }
        private var parentActive = true

        init {
            fields.add(this)
            val title = if (required) context.getString(R.string.ui_sequence_form_required, name) else name
            view.addView(include ?: label(title), wide())
            view.addView(body, wide())
            when {
                choices != null -> {
                    val labels = mutableListOf(context.getString(R.string.ui_sequence_form_unselected))
                    for (index in 0 until choices.length()) labels.add(enumLabel(choices.get(index)))
                    selection = Spinner(context).apply {
                        tag = "sequence:enum:$path"
                        minimumHeight = dp(profile.touchTarget)
                        adapter = ArrayAdapter(context, android.R.layout.simple_spinner_item, labels).apply {
                            setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
                        }
                    }.also { body.addView(it, wide()) }
                }
                kind == "object" -> {
                    body.setPadding(dp(profile.spacing(8)), 0, 0, 0)
                    val properties = spec.getJSONObject("properties")
                    val requiredKeys = names(spec.optJSONArray("required"))
                    for (key in properties.keys()) {
                        val child = properties.getJSONObject(key)
                        val titleText = child.optString("title").takeIf { it.isNotBlank() } ?: key
                        members[key] = Field(child, path + "/" + key.replace("~", "~0").replace("/", "~1"),
                            titleText.take(160), key in requiredKeys).also { body.addView(it.view, wide()) }
                    }
                }
                kind == "boolean" -> {
                    booleans = RadioGroup(context).apply {
                        tag = "sequence:boolean:$path"
                        orientation = HORIZONTAL
                        for ((value, titleId) in listOf(true to R.string.ui_sequence_form_yes, false to R.string.ui_sequence_form_no)) {
                            val button = RadioButton(context).apply {
                                id = View.generateViewId()
                                tag = "sequence:boolean:$path:$value"
                                text = context.getString(titleId)
                                textSize = profile.font(14)
                                setTextColor(Palette.ink)
                                minHeight = dp(profile.touchTarget)
                            }
                            if (value) booleanTrue = button
                            addView(button, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                        }
                    }.also { body.addView(it, wide()) }
                }
                else -> {
                    input = editor("sequence:input:$path", multiline = kind == "string").apply {
                        if (kind in setOf("number", "integer")) setRawInputType(InputType.TYPE_CLASS_NUMBER or
                            InputType.TYPE_NUMBER_FLAG_SIGNED or (if (kind == "number") InputType.TYPE_NUMBER_FLAG_DECIMAL else 0))
                    }.also { body.addView(it, wide()) }
                }
            }
            view.addView(error, wide())
            include?.setOnCheckedChangeListener { _, _ -> setActive(parentActive) }
            setActive(true)
        }

        fun setActive(parent: Boolean) {
            parentActive = parent
            include?.isEnabled = parent
            val active = parent && (include?.isChecked != false)
            enableTree(body, active)
            members.values.forEach { it.setActive(active) }
        }

        fun answer(): Any {
            val value: Any = when {
                choices != null -> {
                    val index = selection!!.selectedItemPosition - 1
                    if (index !in 0 until choices.length()) invalid(this, R.string.ui_sequence_form_missing_field)
                    choices.get(index)
                }
                kind == "object" -> linkedMapOf<String, Any>().also { result ->
                    members.forEach { (key, child) ->
                        if (child.include?.isChecked != false) result[key] = child.answer()
                    }
                }
                kind == "boolean" -> {
                    val selected = booleans!!.checkedRadioButtonId
                    if (selected == -1) invalid(this, R.string.ui_sequence_form_missing_field)
                    selected == booleanTrue!!.id
                }
                kind == "string" -> input!!.text.toString()
                else -> {
                    val raw = input!!.text.toString().trim()
                    if (raw.isEmpty()) invalid(this, R.string.ui_sequence_form_missing_field)
                    if (raw.length > MAX_NUMBER_CHARS || !JSON_NUMBER.matches(raw)) invalid(this, R.string.ui_sequence_form_invalid_field)
                    try {
                        val decimal = BigDecimal(raw)
                        if (kotlin.math.abs(decimal.scale().toLong()) > 4096) invalid(this, R.string.ui_sequence_form_too_large)
                        if (kind == "integer") decimal.toBigIntegerExact() else decimal
                    } catch (_: ArithmeticException) { invalid(this, R.string.ui_sequence_form_invalid_field) }
                    catch (_: NumberFormatException) { invalid(this, R.string.ui_sequence_form_invalid_field) }
                }
            }
            validateValue(value)
            return value
        }

        private fun validateValue(value: Any) {
            val matches = when (kind) {
                "string" -> value is String
                "boolean" -> value is Boolean
                "object" -> value is Map<*, *>
                "number", "integer" -> value is Number
                else -> true
            }
            if (!matches) invalid(this, R.string.ui_sequence_form_invalid_field)
            if (value is String) {
                val length = value.codePointCount(0, value.length)
                if (value.length > MAX_REPLY_CHARS || violatesSize(length, "minLength", "maxLength"))
                    invalid(this, R.string.ui_sequence_form_invalid_field)
            }
            if (value is Number) {
                val number = try { BigDecimal(value.toString()) }
                    catch (_: NumberFormatException) { invalid(this, R.string.ui_sequence_form_invalid_field) }
                if (kind == "integer" && number.stripTrailingZeros().scale() > 0) invalid(this, R.string.ui_sequence_form_invalid_field)
                for ((key, rejected) in listOf<Pair<String, (Int) -> Boolean>>(
                    "minimum" to { it < 0 }, "maximum" to { it > 0 },
                    "exclusiveMinimum" to { it <= 0 }, "exclusiveMaximum" to { it >= 0 })) {
                    val bound = spec.opt(key)
                    if (bound is Number && rejected(number.compareTo(BigDecimal(bound.toString()))))
                        invalid(this, R.string.ui_sequence_form_invalid_field)
                }
            }
            if (value is Map<*, *> && violatesSize(value.size, "minProperties", "maxProperties"))
                invalid(this, R.string.ui_sequence_form_invalid_field)
        }

        private fun violatesSize(size: Int, minimum: String, maximum: String): Boolean {
            val actual = BigDecimal(size)
            val lower = spec.opt(minimum)
            val upper = spec.opt(maximum)
            return (lower is Number && actual < BigDecimal(lower.toString())) ||
                (upper is Number && actual > BigDecimal(upper.toString()))
        }
    }

    private fun invalid(field: Field?, resource: Int): Nothing {
        val message = if (field == null) context.getString(resource) else context.getString(resource, field.name)
        notice.text = message
        notice.visibility = View.VISIBLE
        field?.error?.apply { text = message; visibility = View.VISIBLE }
        throw IllegalArgumentException(message)
    }

    private fun simple(spec: JSONObject, depth: Int, count: IntArray): Boolean {
        if (depth > MAX_OBJECT_DEPTH || spec.keys().asSequence().any { it in COMBINATIONS }) return false
        val type = spec.opt("type")
        if (type != null && type !is String) return false
        val choices = spec.opt("enum")
        if (choices != null) {
            if (choices !is JSONArray || choices.length() !in 1..MAX_FIELDS) return false
            for (index in 0 until choices.length()) {
                val value = choices.get(index)
                if (!(value is String || value is Number || value is Boolean || value === JSONObject.NULL) ||
                    value.toString().length > 256) return false
            }
            return type == null || type in setOf("string", "number", "integer", "boolean")
        }
        return when (kind(spec)) {
            "string", "number", "integer", "boolean" -> true
            "object" -> {
                val properties = spec.optJSONObject("properties") ?: return false
                count[0] += properties.length()
                if (count[0] > MAX_FIELDS) return false
                val required = spec.opt("required")
                if (required != null && (required !is JSONArray || names(required).size != required.length())) return false
                if (names(required as? JSONArray).any { !properties.has(it) }) return false
                properties.keys().asSequence().all { key ->
                    val child = properties.optJSONObject(key)
                    key.length <= 128 && child != null && simple(child, depth + 1, count)
                }
            }
            else -> false
        }
    }

    private fun validateJson(text: String) {
        val tokens = intArrayOf(0)
        fun value(reader: JsonReader, depth: Int) {
            require(depth <= MAX_JSON_DEPTH && ++tokens[0] <= MAX_JSON_TOKENS)
            when (reader.peek()) {
                JsonToken.BEGIN_OBJECT -> {
                    reader.beginObject()
                    while (reader.hasNext()) { reader.nextName(); value(reader, depth + 1) }
                    reader.endObject()
                }
                JsonToken.BEGIN_ARRAY -> {
                    reader.beginArray()
                    while (reader.hasNext()) value(reader, depth + 1)
                    reader.endArray()
                }
                JsonToken.STRING, JsonToken.NUMBER -> reader.nextString()
                JsonToken.BOOLEAN -> reader.nextBoolean()
                JsonToken.NULL -> reader.nextNull()
                else -> throw IllegalArgumentException()
            }
        }
        // Android's strict document mode requires an object/array; frame one RFC JSON value.
        JsonReader(StringReader("[$text]")).use { reader ->
            reader.isLenient = false
            reader.beginArray()
            value(reader, 0)
            require(!reader.hasNext())
            reader.endArray()
            require(reader.peek() == JsonToken.END_DOCUMENT)
        }
    }

    private fun writeValue(writer: JsonWriter, value: Any) {
        when (value) {
            is String -> writer.value(value)
            is Number -> {
                require(JSON_NUMBER.matches(value.toString()))
                writer.value(value)
            }
            is Boolean -> writer.value(value)
            is Map<*, *> -> {
                writer.beginObject()
                value.forEach { (key, member) -> writer.name(key as String); writeValue(writer, member!!) }
                writer.endObject()
            }
            JSONObject.NULL -> writer.nullValue()
            else -> throw IllegalArgumentException()
        }
    }

    private fun kind(spec: JSONObject): String = spec.optString("type").takeIf { it.isNotEmpty() }
        ?: if (spec.has("properties")) "object" else "enum"

    private fun names(array: JSONArray?): Set<String> = buildSet {
        if (array != null) for (index in 0 until array.length()) (array.opt(index) as? String)?.let { add(it) }
    }

    private fun enumLabel(value: Any): String = when (value) {
        is Boolean -> context.getString(if (value) R.string.ui_sequence_form_yes else R.string.ui_sequence_form_no)
        is String -> if (value.isEmpty()) "\"\"" else value.replace('\n', ' ').replace('\r', ' ')
        else -> value.toString()
    }

    private fun editor(name: String, multiline: Boolean) = EditText(context).apply {
        tag = name
        textSize = profile.font(14)
        setTextColor(Palette.ink)
        setHintTextColor(Palette.muted)
        isSaveEnabled = false
        minHeight = dp(profile.touchTarget)
        inputType = InputType.TYPE_CLASS_TEXT or if (multiline) InputType.TYPE_TEXT_FLAG_MULTI_LINE else 0
        if (multiline) { minLines = 2; maxLines = 8 } else isSingleLine = true
        filters = arrayOf(InputFilter.LengthFilter(MAX_REPLY_CHARS + 1))
    }

    private fun label(value: String) = TextView(context).apply {
        text = value
        textSize = profile.font(14)
        setTextColor(Palette.ink)
        setPadding(0, dp(profile.spacing(4)), 0, dp(profile.spacing(4)))
    }

    private fun enableTree(view: View, enabled: Boolean) {
        view.isEnabled = enabled
        if (view is ViewGroup) for (index in 0 until view.childCount) enableTree(view.getChildAt(index), enabled)
    }

    private fun wide() = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    private companion object {
        const val MAX_FIELDS = 64
        const val MAX_OBJECT_DEPTH = 4
        const val MAX_SCHEMA_CHARS = 65_536
        const val MAX_REPLY_CHARS = 32_768
        const val MAX_NUMBER_CHARS = 1024
        const val MAX_JSON_DEPTH = 32
        const val MAX_JSON_TOKENS = 4096
        val JSON_NUMBER = Regex("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
        val COMBINATIONS = setOf("allOf", "anyOf", "oneOf", "not", "$" + "ref", "$" + "dynamicRef",
            "if", "then", "else", "dependentSchemas", "dependentRequired", "patternProperties", "unevaluatedProperties")
    }
}
