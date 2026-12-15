package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Rect
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.widget.*
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

/** One domain's catalog projection; secrets are submitted only by explicit saves. */
internal class SharedChannelsPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val connected: () -> Boolean,
    private val onSaved: () -> Unit = {},
    private val channelOwner: MobileChannelOwner = MobileChannelOwner.BEICHEN,
    embedded: Boolean = false,
) : LinearLayout(context), SettingsPageHeaderProvider {
    private var snapshot: JSONObject? = null
    private var detail: String? = null
    private var detailNavigation = 0L
    private var requestPending = false
    private var generation = 0
    private var lastConnected = connected()
    private var released = false
    private var foreground = !embedded
    private var errorText: String? = null
    private val modelTests = mutableMapOf<Pair<String, String>, String>()
    private data class SaveFailure(val message: String, val detail: String?, val navigation: Long)
    private var saveFailure: SaveFailure? = null
    private var conflictRereadNotice: String? = null
    private var publication: ChannelConfigurationPublication? = null
    private var draft: JSONObject? = null
    private var readDraft: (() -> JSONObject)? = null
    private val controls = mutableListOf<Pair<View, Boolean>>()
    private val secrets = mutableListOf<EditText>()
    private val credentialDraft = ChannelCredentialDraft()
    private var clearingSecretViews = false
    private var activeDialog: AlertDialog? = null
    private var modelDraft: JSONObject? = null
    private var readModelDraft: (() -> JSONObject)? = null
    private var rebuilding = false
    private var notice: TextView? = null
    private val adapterNames = listOf("openai", "volcengine", "qwen", "deepseek", "glm", "ollama")
    private val roleNames = linkedMapOf(
        "primary_chat" to "人格主模型", "vision" to "视觉辅助模型", "embedding" to "向量模型",
        "rerank" to "重排模型", "tts" to "语音合成", "stt" to "语音识别")
    private val operations = if (channelOwner == MobileChannelOwner.BEICHEN)
        listOf("chat", "embedding", "rerank", "text_to_speech", "speech_to_text") else listOf("chat")
    private var refreshInHeader = false
    private val pageRefresh by lazy {
        button(context.getString(R.string.ui_persona_refresh), null, "channels:refresh", true) { refresh() }
            .apply { tag = controlTag("channels:refresh") }
    }

    init {
        orientation = VERTICAL
        tag = if (channelOwner == MobileChannelOwner.BEICHEN) "channels:page" else "workbench_channels:page"
        render()
        if (foreground) refresh()
    }

    override fun takeHeaderRefresh(): View {
        refreshInHeader = true
        return pageRefresh.also { (it.parent as? ViewGroup)?.removeView(it) }
    }

    fun captureDraft(): JSONObject? = if (detail == null) null else
        (readDraft?.invoke() ?: draft)?.let { value -> JSONObject(value.toString()).put("detail", detail)
            .put("owner", channelOwner.owner).apply {
            val model = readModelDraft?.invoke() ?: modelDraft
            if (model != null) put("model_editor", JSONObject(model.toString())) else remove("model_editor")
        } }

    fun restoreDraft(value: JSONObject) {
        if (released) return
        require(value.opt("detail") is String && value.opt("base_revision") is Number &&
            value.optJSONObject("form") != null)
        require(value.optString("owner", channelOwner.owner) == channelOwner.owner) { "channels.owner_mismatch" }
        val stale = snapshot?.optLong("catalog_revision")?.let { it != value.getLong("base_revision") } == true
        draft = if (stale) null else JSONObject(value.toString())
        modelDraft = if (stale) null else value.optJSONObject("model_editor")?.let { JSONObject(it.toString()) }
        detailNavigation++
        detail = value.getString("detail")
        if (snapshot != null) render()
    }

    fun release() {
        released = true; generation++; requestPending = false
        saveFailure = null; conflictRereadNotice = null
        modelTests.clear()
        readDraft = null; draft = null
        modelDraft = null; readModelDraft = null
        activeDialog?.dismiss(); activeDialog = null
        clearSecrets()
        secrets.clear()
        updateControls()
        controls.clear()
    }

    fun goBack(): Boolean {
        if (detail == null) return false
        detailNavigation++
        saveFailure = null; errorText = null
        clearSecrets()
        draft = null; readDraft = null
        modelDraft = null; readModelDraft = null
        activeDialog?.dismiss(); activeDialog = null
        detail = null
        render()
        return true
    }

    fun clearSecrets() { credentialDraft.clear(); clearSecretViews() }

    private fun clearSecretViews() {
        clearingSecretViews = true
        try { secrets.forEach { it.text?.clear() } }
        finally { clearingSecretViews = false }
    }

    fun setForeground(value: Boolean) {
        if (released || foreground == value) return
        foreground = value
        if (value) refresh()
        else {
            draft = captureDraft()
            modelDraft = draft?.optJSONObject("model_editor")
            rebuilding = true
            activeDialog?.dismiss(); activeDialog = null
            rebuilding = false
        }
        updateControls()
    }

    fun connectionChanged() {
        if (released) return
        val value = connected()
        if (value != lastConnected) {
            lastConnected = value
            if (foreground) refresh()
        }
    }

    fun refresh() {
        if (requestPending || released || !foreground) return
        request("catalog.snapshot", JSONObject()) { value ->
            channelOwner.validateSnapshot(value)
            val projected = ChannelConfigurationPublication.snapshot(channelOwner, value)
            val previous = snapshot
            val previousPublication = publication
            if (previous?.optLong("catalog_revision") != value.getLong("catalog_revision")) modelTests.clear()
            if (draft?.optLong("base_revision")?.let { it != value.getLong("catalog_revision") } == true) {
                // A form draft must not pin the page to an obsolete catalog revision.
                draft = null; readDraft = null
                modelDraft = null; readModelDraft = null
            }
            snapshot = value
            publication = projected
            try { render() } catch (error: Exception) {
                snapshot = previous; publication = previousPublication; throw error
            }
        }
    }

    private fun request(operation: String, payload: JSONObject, done: (JSONObject) -> Unit) {
        if (requestPending || released || !foreground) {
            if (operation == "search.apply") payload.remove("api_key")
            return
        }
        val navigation = detailNavigation
        val requestedDetail = detail
        val rereadNotice = if (operation == "catalog.snapshot") conflictRereadNotice else null
        conflictRereadNotice = null
        saveFailure = null
        draft = captureDraft()
        modelDraft = draft?.optJSONObject("model_editor")
        requestPending = true
        val expected = ++generation
        errorText = null
        notice?.setText(R.string.ui_b_processing)
        rebuilding = true; activeDialog?.dismiss(); rebuilding = false
        updateControls()
        var settled = false
        try { invoke(operation, payload) { result, failure ->
            if (operation == "search.apply") payload.remove("api_key")
            if (settled || released || expected != generation) return@invoke
            settled = true
            requestPending = false
            val hostError = result?.optJSONObject("_host_error")
            val error = if (hostError?.optBoolean("outcome_unknown") == true) "mobile.channels.outcome_unknown"
                else failure ?: hostError?.optString("code")
            if (error != null || result == null) {
                errorText = requestError(operation, error, hostError?.optJSONObject("details"))
                if (operation == "catalog.apply" && navigation == detailNavigation && requestedDetail == detail)
                    saveFailure = SaveFailure(errorText!!, detail, navigation)
                render()
                if (operation != "catalog.snapshot" && error?.contains("revision_conflict") == true) {
                    conflictRereadNotice = if (operation == "model.test") "渠道配置已变化，已重新读取最新设置；请确认后测试"
                        else "本次修改未保存，已重新读取最新渠道设置；旧编辑没有提交"
                    refresh()
                }
            } else {
                try {
                    if (rereadNotice != null) errorText = rereadNotice
                    done(result)
                }
                catch (_: Exception) {
                    errorText = requestError(operation, "channels.invalid_response")
                    if (operation == "catalog.apply" && navigation == detailNavigation && requestedDetail == detail)
                        saveFailure = SaveFailure(errorText!!, detail, navigation)
                    render()
                }
            }
            updateControls()
        } } catch (_: Exception) {
            if (operation == "search.apply") payload.remove("api_key")
            if (settled || released || expected != generation) return
            settled = true
            requestPending = false
            errorText = requestError(operation, "channels.operation_failed")
            if (operation == "catalog.apply" && navigation == detailNavigation && requestedDetail == detail)
                saveFailure = SaveFailure(errorText!!, detail, navigation)
            render()
        }
    }

    private fun mutate(operation: String, payload: JSONObject) {
        request(operation, payload) { value ->
            publication = ChannelConfigurationPublication.receipt(channelOwner, value)
            onSaved(); refresh()
        }
    }

    private fun apply(mutation: JSONObject, remember: Boolean? = null, expectedRevision: Long? = null) {
        val navigation = detailNavigation
        val request = JSONObject().put("schema_version", "2.0").put("operation", "llm.management.providers.apply")
            .put("caller_idempotency_key", "android-ui-" + UUID.randomUUID())
            .put("expected_revision", expectedRevision ?: snapshot!!.getLong("catalog_revision")).put("mutation", mutation)
        if (remember != null) request.put("remember_credential", remember)
        this.request("catalog.apply", request) { value ->
            publication = ChannelConfigurationPublication.receipt(channelOwner, value)
            onSaved()
            if (mutation.getString("mutation_kind") in setOf("put_channel", "remove_channel")) {
                if (navigation == detailNavigation) {
                    clearSecrets()
                    draft = null; readDraft = null
                    modelDraft = null; readModelDraft = null
                    detail = if (mutation.getString("mutation_kind") == "put_channel")
                        mutation.getJSONObject("channel").getString("channel_id") else null
                }
            }
            if (mutation.getString("mutation_kind") == "clear_credential" && navigation == detailNavigation) clearSecrets()
            refresh()
        }
    }

    private fun render() {
        if (released) return
        draft = captureDraft()
        modelDraft = draft?.optJSONObject("model_editor")
        readDraft = null
        rebuilding = true
        try {
            activeDialog?.dismiss()
            readModelDraft = null
            clearSecretViews()
            secrets.clear()
            if (!refreshInHeader) (pageRefresh.parent as? ViewGroup)?.removeView(pageRefresh)
            controls.clear()
            removeAllViews()
            val inlineFailure = saveFailure?.takeIf { it.detail == detail && it.navigation == detailNavigation }
            val header = SettingsActionRow(context, profile)
            notice = text(errorText?.takeUnless { inlineFailure != null } ?: if (requestPending) context.getString(R.string.ui_b_processing)
                else publicationText().orEmpty(), 13).also {
                it.tag = controlTag("channels:status")
                it.setTextColor(if (errorText != null && inlineFailure == null) Palette.error else Palette.muted)
                it.visibility = if (it.text.isBlank()) View.GONE else View.VISIBLE
                it.addTextChangedListener(object : TextWatcher {
                    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                        it.visibility = if (s.isNullOrBlank()) View.GONE else View.VISIBLE
                    }
                    override fun afterTextChanged(s: Editable?) {}
                })
                header.addView(it, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            }
            val refresh = pageRefresh
            if (controls.none { it.first === refresh }) controls.add(refresh to true)
            if (!refreshInHeader) header.addView(refresh)
            addView(header)
            updateControls()
            val state = snapshot ?: return
            val channels = state.getJSONArray("channels")
            val selected = detail?.let { id -> (0 until channels.length()).map { channels.getJSONObject(it) }
                .firstOrNull { it.getJSONObject("channel").getString("channel_id") == id } }
            if (detail != null && detail != "new" && selected == null && draft == null) detail = null
            if (detail != null) renderChannel(selected) else renderCatalog(state, channels)
            updateControls()
        } finally {
            rebuilding = false
        }
    }

    private fun renderCatalog(state: JSONObject, channels: JSONArray) {
        val heading = SettingsActionRow(context, profile).apply { setPadding(0, space(12), 0, space(6)) }
        heading.addView(text("${channels.length()} 个渠道", 16, true),
            LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        heading.addView(button("新建渠道", R.drawable.ic_ui_plus, "channels:new", true, UiSemantics.CommandRole.PRIMARY) {
            draft = null; readDraft = null
            detailNavigation++
            detail = "new"; render()
        })
        addView(heading)
        for (index in 0 until channels.length()) {
            val row = channels.getJSONObject(index)
            val definition = row.getJSONObject("channel")
            val id = definition.getString("channel_id")
            val reason = if (row.optBoolean("available")) "可用" else when (row.optString("unavailable_reason")) {
                "channel_disabled" -> "已停用"
                "credential_required" -> "需要密钥"
                "nonlocal_permission_required" -> "未授权非本地模型"
                else -> "不可用"
            }
            val models = definition.getJSONArray("models")
            val modelNames = (0 until models.length()).take(2).map { models.getJSONObject(it).getString("provider_model") }
            val summary = definition.getString("adapter") + " · " + models.length() + " 个模型" +
                if (modelNames.isEmpty()) "" else "\n" + modelNames.joinToString(" / ")
            setting(channelName(definition), summary, "channels:item:$id", stateLabel = reason,
                tone = if (row.optBoolean("available")) UiSemantics.Tone.SUCCESS
                    else if (row.optString("unavailable_reason") == "channel_disabled") UiSemantics.Tone.NEUTRAL
                    else UiSemantics.Tone.ATTENTION,
                testOptions = definition) {
                draft = null; readDraft = null
                detailNavigation++
                detail = id; render()
            }
            for (modelIndex in 0 until models.length()) {
                modelTestFeedback(id, models.getJSONObject(modelIndex).getString("model_id"))?.let { addView(it) }
            }
        }
        if (channels.length() == 0) addView(text("暂无渠道", 14))
        state.optJSONObject("search_settings")?.let { search ->
            section("搜索渠道")
            setting("搜索引擎", if (search.optString("provider") == "deepseek_search") "DeepSeek" else "360（默认）",
                "channels:search") { showSearchSettings(search) }
        }
        section("当前模型")
        if (channelOwner == MobileChannelOwner.BEICHEN)
            roleNames.forEach { (role, title) -> roleSetting(state, "beichen", role, title) }
        else roleSetting(state, "workbench", "parent", "父智能体模型")
    }

    private fun showSearchSettings(state: JSONObject) {
        if (requestPending || released || !foreground || !connected()) return
        var selected = if (state.optString("provider") == "deepseek_search") 1 else 0
        val form = LinearLayout(context).apply {
            orientation = VERTICAL
            setPadding(space(20), space(8), space(20), space(8))
        }
        val key = EditText(context).apply {
            hint = if (state.optBoolean("credential_configured")) "DeepSeek API Key（已配置）" else "DeepSeek API Key"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            isSingleLine = true
            isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
            filters = arrayOf(android.text.InputFilter.LengthFilter(4096))
            textSize = profile.font(16)
            minimumHeight = px(profile.touchTarget)
            SettingsLayout.input(this, profile)
            setTextColor(Palette.ink)
        }
        form.addView(key, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        val dialog = AlertDialog.Builder(context).setTitle("搜索渠道")
            .setSingleChoiceItems(arrayOf("360（默认）", "DeepSeek"), selected) { _, which -> selected = which }
            .setView(form)
            .setPositiveButton("保存", null)
            .setNegativeButton("取消", null)
            .apply { if (state.optBoolean("credential_configured")) setNeutralButton("清除 Key", null) }
            .create()
        activeDialog?.dismiss()
        activeDialog = dialog
        secrets.add(key)
        dialog.setOnDismissListener { key.text?.clear(); secrets.remove(key); if (activeDialog === dialog) activeDialog = null }
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                if (requestPending || released || !foreground || !connected()) return@setOnClickListener
                val value = key.text.toString().trim()
                if (selected == 1 && value.isEmpty() && !state.optBoolean("credential_configured")) {
                    key.error = "请填写 DeepSeek API Key"
                    return@setOnClickListener
                }
                val payload = JSONObject().put("expected_revision", state.getLong("revision"))
                    .put("provider", if (selected == 1) "deepseek_search" else "so360_html")
                    .put("credential_action", if (value.isEmpty()) "keep" else "set")
                if (value.isNotEmpty()) payload.put("api_key", value)
                key.text?.clear()
                request("search.apply", payload) { onSaved(); refresh() }
            }
            dialog.getButton(AlertDialog.BUTTON_NEUTRAL)?.setOnClickListener {
                if (requestPending || released || !foreground || !connected()) return@setOnClickListener
                key.text?.clear()
                request("search.apply", JSONObject().put("expected_revision", state.getLong("revision"))
                    .put("provider", "so360_html").put("credential_action", "clear")) { onSaved(); refresh() }
            }
        }
        dialog.show()
    }

    private fun roleSetting(state: JSONObject, owner: String, role: String, title: String) {
        require(owner == channelOwner.owner && role in channelOwner.roles) { "channels.owner_mismatch" }
        val binding = state.getJSONObject("bindings").getJSONObject(owner).optJSONObject(role)
        val value = binding?.let { selected ->
            val rows = state.getJSONArray("channels")
            val channel = (0 until rows.length()).map { rows.getJSONObject(it).getJSONObject("channel") }
                .firstOrNull { it.getString("channel_id") == selected.getString("channel_id") }
            (channel?.let(::channelName) ?: selected.getString("channel_id")) + " / " + selected.getString("model_id")
        } ?: "未选择"
        setting(title, value, "channels:role:$owner:$role",
            testTarget = binding?.let { it.getString("channel_id") to it.getString("model_id") }) {
            val labels = mutableListOf<String>()
            val choices = mutableListOf<Pair<String, String>?>()
            if (owner == "beichen" && role != "primary_chat") {
                labels.add("不使用"); choices.add(null)
            }
            val rows = JSONArray().apply {
                val editable = state.getJSONArray("channels")
                for (index in 0 until editable.length()) put(editable.getJSONObject(index))
                if (owner == "beichen" && role in setOf("stt", "tts")) {
                    val builtin = state.optJSONArray("builtin_speech_channels") ?: JSONArray()
                    for (index in 0 until builtin.length()) put(builtin.getJSONObject(index))
                }
            }
            for (i in 0 until rows.length()) {
                val row = rows.getJSONObject(i)
                val channel = row.getJSONObject("channel")
                val models = channel.getJSONArray("models")
                for (j in 0 until models.length()) {
                    val model = models.getJSONObject(j)
                    val supported = model.getJSONArray("operations").strings()
                    val required = when (role) {
                        "vision" -> "chat"; "tts" -> "text_to_speech"; "stt" -> "speech_to_text"
                        "embedding" -> "embedding"; "rerank" -> "rerank"; else -> "chat"
                    }
                    if (required !in supported || (owner == "workbench" && channel.getString("channel_role") != "chat")) continue
                    labels.add(channelName(channel) + " / " + model.getString("model_id"))
                    choices.add(channel.getString("channel_id") to model.getString("model_id"))
                }
            }
            if (choices.isEmpty()) { notice?.text = "没有符合能力要求的模型"; return@setting }
            AlertDialog.Builder(context).setTitle(title).setItems(labels.toTypedArray()) { _, index ->
                val selected = choices[index]
                mutate("model.bind", JSONObject().put("owner", owner).put("role", role)
                    .put("channel_id", selected?.first ?: JSONObject.NULL)
                    .put("model_id", selected?.second ?: JSONObject.NULL)
                    .put("expected_revision", state.getLong("catalog_revision")))
            }.setNegativeButton("取消", null).show()
        }
    }

    private fun renderChannel(row: JSONObject?) {
        val saveFeedback = text("", 14).apply {
            tag = controlTag("channels:save-feedback")
            setTextColor(Palette.error)
            visibility = View.GONE
            isSaveEnabled = false
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        var feedbackRevision = 0L
        fun clearSaveFeedback() {
            feedbackRevision++
            saveFeedback.text = ""
            saveFeedback.visibility = View.GONE
            if (!rebuilding && !requestPending) { saveFailure = null; errorText = null }
        }
        fun showSaveError(message: String) {
            val revision = ++feedbackRevision
            val expectedGeneration = generation
            val navigation = detailNavigation
            saveFeedback.visibility = View.VISIBLE
            saveFeedback.text = message
            // Reveal the inline error once, after its wrapped text is measured.
            val observer = saveFeedback.viewTreeObserver
            observer.addOnPreDrawListener(object : ViewTreeObserver.OnPreDrawListener {
                override fun onPreDraw(): Boolean {
                    if (observer.isAlive) observer.removeOnPreDrawListener(this)
                    if (!released && generation == expectedGeneration && detailNavigation == navigation &&
                        feedbackRevision == revision && saveFeedback.parent === this@SharedChannelsPage &&
                        saveFeedback.isShown && saveFeedback.visibility == View.VISIBLE) {
                        saveFeedback.requestRectangleOnScreen(Rect(0, 0, saveFeedback.width, saveFeedback.height), false)
                    }
                    return true
                }
            })
        }
        val old = row?.getJSONObject("channel")
        val saved = draft?.takeIf { it.optString("detail") == detail }
        val form = saved?.getJSONObject("form")
        section(if (old == null) "新建渠道" else channelName(old))
        val editable = true
        val channelId = old?.getString("channel_id") ?: form?.optString("channel_id")?.takeIf { it.isNotBlank() }
            ?: "android-" + UUID.randomUUID()
        val id = field("渠道名称", form?.optString("channel_name", form.optString("channel_id"))
            ?: old?.let(::channelName) ?: "", "channels:id").apply {
            isEnabled = editable; controls.add(this to editable) }
        val routeChoices = LinearLayout(context).apply { orientation = HORIZONTAL; setBaselineAligned(false) }
        val adapterCell = LinearLayout(context).apply { orientation = VERTICAL }
        val roleCell = LinearLayout(context).apply { orientation = VERTICAL }
        routeChoices.addView(adapterCell, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        routeChoices.addView(roleCell, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = space(8) })
        addView(routeChoices, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = space(8) })
        val adapter = choice("渠道类型", adapterNames, form?.getString("adapter") ?: old?.getString("adapter") ?: "openai", "channels:adapter", editable, adapterCell)
        val channelRoles = if (channelOwner == MobileChannelOwner.BEICHEN)
            listOf("chat", "vision", "embedding", "rerank", "text_to_speech", "speech_to_text") else listOf("chat")
        val channelRole = choice("渠道用途", channelRoles, form?.getString("channel_role") ?: old?.getString("channel_role") ?: "chat", "channels:channel-role", editable, roleCell)
        val apiVariantValue = form?.takeIf { it.has("openai_api_variant") }?.getString("openai_api_variant")
            ?: OpenAIChannelSettings.apiVariant(old?.optJSONObject("options"))
        val apiVariantValues = (OpenAIChannelSettings.apiVariants + apiVariantValue).distinct()
        val apiVariantLabels = apiVariantValues.map { value -> when (value) {
            "" -> context.getString(R.string.ui_openai_api_auto)
            "responses" -> "Responses"
            "openai_chat_completions" -> "Chat Completions"
            else -> context.getString(R.string.ui_openai_preserved_value, value)
        } }
        var apiVariantChanged = form?.optBoolean("openai_api_variant_changed") ?: false
        val openAIContainer = LinearLayout(context).apply { orientation = VERTICAL }
        addView(openAIContainer)
        val apiVariant = choice(context.getString(R.string.ui_openai_api_type), apiVariantLabels,
            apiVariantLabels[apiVariantValues.indexOf(apiVariantValue)], "channels:openai-api-variant", editable, openAIContainer)
        val apiVariantFeedback = text("", 13).apply {
            setTextColor(Palette.error); accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        openAIContainer.addView(apiVariantFeedback)
        fun updateOpenAIVisibility() {
            openAIContainer.visibility = if (OpenAIChannelSettings.appliesTo(
                adapter.selectedItem.toString(), channelRole.selectedItem.toString())) View.VISIBLE else View.GONE
            apiVariantFeedback.text = if (apiVariantValues[apiVariant.selectedItemPosition] in OpenAIChannelSettings.apiVariants) ""
                else context.getString(R.string.ui_openai_api_invalid)
            apiVariantFeedback.visibility = if (apiVariantFeedback.text.isBlank()) View.GONE else View.VISIBLE
        }
        updateOpenAIVisibility()
        val thinkingValues = listOf("default", "enabled", "disabled")
        val thinkingLabels = listOf("跟随接口默认", "开启", "关闭")
        val thinkingContainer = LinearLayout(context).apply { orientation = VERTICAL }
        addView(thinkingContainer)
        val thinkingValue = form?.optString("deepseek_thinking_mode")
            ?: old?.optJSONObject("options")?.optString("android_deepseek_thinking_mode", "default") ?: "default"
        val thinking = choice("DeepSeek 思考模式", thinkingLabels,
            thinkingLabels[thinkingValues.indexOf(thinkingValue).coerceAtLeast(0)],
            "channels:deepseek-thinking", editable, thinkingContainer)
        fun updateThinkingVisibility() {
            thinkingContainer.visibility = if (adapter.selectedItem.toString() == "deepseek") View.VISIBLE else View.GONE
        }
        updateThinkingVisibility()
        val endpointDraft = ChannelEndpointDraft(snapshot?.optJSONObject("endpoint_defaults"), adapter.selectedItem.toString(),
            initialEndpoint = form?.getString("base_url") ?: old?.getString("base_url"),
            existingMarker = old?.optJSONObject("options")?.optJSONObject(ChannelEndpointDraft.MANAGED_OPTION),
            restoredManaged = if (form?.has("endpoint_managed") == true) form.getBoolean("endpoint_managed") else null)
        var applyingEndpointDefault = false
        val endpoint = field("接口地址", endpointDraft.value, "channels:endpoint").apply {
            isEnabled = editable; controls.add(this to editable) }
        endpoint.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) {
                if (!applyingEndpointDefault) endpointDraft.edited(s?.toString().orEmpty())
            }
        })
        val endpointExample = text(context.getString(R.string.ui_ollama_endpoint_example), 14).apply {
            tag = controlTag("channels:ollama-endpoint-example")
            setTextIsSelectable(true)
        }
        addView(endpointExample)
        fun updateEndpointExample() {
            endpointExample.visibility = if (adapter.selectedItem.toString() == "ollama") View.VISIBLE else View.GONE
        }
        updateEndpointExample()
        val authentication = ChannelAuthenticationDraft(adapter.selectedItem.toString(),
            existingAuth = old?.getString("auth_kind"), restoredAuth = form?.getString("auth_kind"),
            restoredExplicit = if (form?.has("auth_explicit") == true) form.getBoolean("auth_explicit") else null)
        val auth = choice("验证方式", listOf("bearer", "none"), authentication.authKind, "channels:auth", editable && old == null)
        auth.setOnTouchListener { _, event ->
            if (auth.isEnabled && event.actionMasked == MotionEvent.ACTION_DOWN) authentication.markExplicitSelection()
            false
        }
        auth.setOnKeyListener { _, code, event ->
            if (auth.isEnabled && event.action == KeyEvent.ACTION_DOWN && code in setOf(
                    KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_SPACE,
                    KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN)) authentication.markExplicitSelection()
            false
        }
        if (old != null) addView(text("已有渠道的验证方式不能修改", 14))
        val credential = row?.optJSONObject("credential")
        val present = credential?.optBoolean("credential_present") == true
        val retained = credential?.optBoolean("remembered") == true
        val vaultAvailable = snapshot?.optBoolean("vault_available") == true
        var secret: EditText? = null
        if (old == null || old.getString("auth_kind") == "bearer") {
            section("密钥")
            addView(text(when {
                credential?.opt("restore_error") is String -> "本机密钥读取失败，请重新输入后保存"
                retained && present -> "已在本机加密保存"
                present -> "密钥尚未在本机保存"
                else -> "未配置"
            }, 14))
            secret = field("API 密钥", credentialDraft.read(channelId), "channels:secret", secret = true).apply {
                controls.add(this to editable)
                addTextChangedListener(object : TextWatcher {
                    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                    override fun afterTextChanged(s: Editable?) {
                        if (!clearingSecretViews) credentialDraft.edit(channelId, s ?: "")
                    }
                })
            }
            addView(text(if (!vaultAvailable) "本机加密存储不可用，不能保存长期密钥"
                else "密钥自动保存在本机", 14).apply {
                tag = controlTag("channels:credential-scope")
            })
        }
        val models = JSONArray(form?.getJSONArray("models")?.toString() ?: old?.getJSONArray("models")?.toString() ?: "[]")
        val baseRevision = saved?.getLong("base_revision") ?: snapshot!!.getLong("catalog_revision")
        readDraft = { JSONObject().put("detail", detail).put("base_revision", baseRevision).put("form", JSONObject()
            .put("channel_id", channelId).put("channel_name", id.text.toString()).put("adapter", adapter.selectedItem.toString())
            .put("base_url", endpoint.text.toString()).put("channel_role", channelRole.selectedItem.toString())
            .put("endpoint_managed", endpointDraft.managed)
            .put("deepseek_thinking_mode", thinkingValues[thinking.selectedItemPosition])
            .put("openai_api_variant", apiVariantValues[apiVariant.selectedItemPosition])
            .put("openai_api_variant_changed", apiVariantChanged)
            .put("auth_kind", auth.selectedItem.toString()).put("auth_explicit", authentication.explicitlySelected)
            .put("enabled", true).put("models", JSONArray(models.toString()))) }
        if (baseRevision != snapshot!!.getLong("catalog_revision"))
            addView(text(context.getString(R.string.ui_b_stale_draft), 14).apply { setTextColor(Palette.error) })
        val modelContainer = LinearLayout(context).apply { orientation = VERTICAL }
        section("模型目录")
        addView(modelContainer)
        val modelControls = mutableListOf<View>()
        fun supportsNativeStream() = channelOwner == MobileChannelOwner.BEICHEN &&
            channelRole.selectedItem.toString() == "chat" &&
            adapter.selectedItem.toString() in setOf("openai", "volcengine", "qwen", "deepseek", "glm")
        fun drawModels() {
            clearSaveFeedback()
            controls.removeAll { (view, _) -> view in modelControls }
            modelControls.clear()
            modelContainer.removeAllViews()
            for (i in 0 until models.length()) {
                val model = models.getJSONObject(i)
                val capabilities = model.getJSONArray("operations").strings().map { operation -> when (operation) {
                    "chat" -> "对话"; "embedding" -> "向量"; "rerank" -> "重排"
                    "text_to_speech" -> "语音合成"; "speech_to_text" -> "语音识别"; else -> operation
                } }.joinToString(" · ")
                val modelSummary = if (model.getString("model_id") == model.getString("provider_model")) capabilities
                    else model.getString("model_id") + "\n" + capabilities
                val modelRow = settingRow(model.getString("provider_model"),
                    modelSummary, "channels:model:$i", editable,
                    glyph = R.drawable.ic_ui_pencil) {
                    editModel(model, allowDelete = models.length() > 1, save = { value -> models.put(i, value); drawModels() },
                        delete = { models.remove(i); drawModels() }, modelIndex = i,
                        nativeStreaming = supportsNativeStream(),
                        openAIReasoning = OpenAIChannelSettings.appliesTo(adapter.selectedItem.toString(), channelRole.selectedItem.toString()),
                        existingIds = (0 until models.length()).filter { it != i }.map { models.getJSONObject(it).getString("model_id") }.toSet())
                }
                val line = LinearLayout(context).apply { orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                line.addView(modelRow, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                modelControls.add(modelRow)
                val modelId = model.getString("model_id")
                val savedModel = old?.getJSONArray("models")?.let { savedModels ->
                    (0 until savedModels.length()).map { savedModels.getJSONObject(it) }
                        .firstOrNull { it.getString("model_id") == modelId }
                }
                val test = modelTestButton(channelId, modelId, savedModel != null) {
                    val unchanged = old != null && baseRevision == snapshot!!.getLong("catalog_revision") &&
                        id.text.toString() == channelName(old) && endpoint.text.toString().trim() == old.getString("base_url") &&
                        adapter.selectedItem.toString() == old.getString("adapter") &&
                        channelRole.selectedItem.toString() == old.getString("channel_role") &&
                        auth.selectedItem.toString() == old.getString("auth_kind") &&
                        thinkingValues[thinking.selectedItemPosition] == thinkingValue &&
                        apiVariantValues[apiVariant.selectedItemPosition] == OpenAIChannelSettings.apiVariant(old.optJSONObject("options")) &&
                        models.toString() == old.getJSONArray("models").toString() && secret?.text.isNullOrBlank()
                    if (!unchanged) {
                        showSaveError("请先保存渠道后测试"); return@modelTestButton
                    }
                    testModel(channelId, modelId)
                }
                line.addView(test)
                modelControls.add(test)
                modelContainer.addView(line)
                modelTestFeedback(channelId, modelId)?.let { modelContainer.addView(it) }
            }
        }
        drawModels()
        command("添加模型", R.drawable.ic_ui_pencil, "channels:model-new", editable) {
            editModel(null, false, save = { models.put(it); drawModels() }, delete = {},
                nativeStreaming = supportsNativeStream(),
                openAIReasoning = OpenAIChannelSettings.appliesTo(adapter.selectedItem.toString(), channelRole.selectedItem.toString()),
                existingIds = (0 until models.length()).map { models.getJSONObject(it).getString("model_id") }.toSet())
        }
        modelDraft?.let { retained ->
            val expected = generation
            post {
                if (released || !foreground || requestPending || expected != generation || activeDialog != null || !editable) return@post
                val index = retained.optInt("index", -1)
                if (index < -1 || index >= models.length()) { modelDraft = null; return@post }
                editModel(if (index < 0) null else models.getJSONObject(index), index >= 0 && models.length() > 1,
                    save = { value -> if (index < 0) models.put(value) else models.put(index, value); drawModels() },
                    delete = { if (index >= 0) { models.remove(index); drawModels() } },
                    modelIndex = index, checkpoint = retained,
                    nativeStreaming = supportsNativeStream(),
                    openAIReasoning = OpenAIChannelSettings.appliesTo(adapter.selectedItem.toString(), channelRole.selectedItem.toString()),
                    existingIds = (0 until models.length()).filter { it != index }.map { models.getJSONObject(it).getString("model_id") }.toSet())
            }
        }
        listOfNotNull(id, endpoint, secret).forEach { field ->
            field.addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                override fun afterTextChanged(s: Editable?) { clearSaveFeedback() }
            })
        }
        listOf(adapter, channelRole, auth, thinking).forEach { field ->
            var selected = field.selectedItemPosition
            field.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, itemId: Long) {
                    if (field === auth) authentication.selected(auth.selectedItem.toString())
                    if (field === adapter) {
                        updateThinkingVisibility()
                        updateOpenAIVisibility()
                        updateEndpointExample()
                        if (position != selected) {
                            val nextEndpoint = endpointDraft.providerChanged(adapter.selectedItem.toString())
                            if (nextEndpoint != endpoint.text.toString()) {
                                applyingEndpointDefault = true
                                try { endpoint.setText(nextEndpoint) } finally { applyingEndpointDefault = false }
                            }
                            val selectedAuth = authentication.adapterChanged(adapter.selectedItem.toString(),
                                credentialSupplied = secret?.text?.toString().orEmpty().trim().isNotEmpty())
                            auth.setSelection(listOf("bearer", "none").indexOf(selectedAuth))
                        }
                    }
                    if (field === channelRole) updateOpenAIVisibility()
                    if (position != selected) { selected = position; clearSaveFeedback() }
                }
                override fun onNothingSelected(parent: AdapterView<*>?) {}
            }
        }
        var selectedApiVariant = apiVariant.selectedItemPosition
        apiVariant.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, itemId: Long) {
                if (position != selectedApiVariant) {
                    selectedApiVariant = position; apiVariantChanged = true
                    clearSaveFeedback(); updateOpenAIVisibility()
                }
            }
            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }
        command("保存渠道", R.drawable.ic_ui_check, "channels:save", editable, UiSemantics.CommandRole.PRIMARY) {
            if (id.text.isBlank() || endpoint.text.isBlank() || models.length() == 0) {
                showSaveError("请填写渠道、接口和模型"); return@command
            }
            val isOpenAI = OpenAIChannelSettings.appliesTo(adapter.selectedItem.toString(), channelRole.selectedItem.toString())
            val selectedVariant = apiVariantValues[apiVariant.selectedItemPosition]
            if (isOpenAI && selectedVariant !in OpenAIChannelSettings.apiVariants) {
                showSaveError(context.getString(R.string.ui_openai_api_invalid)); return@command
            }
            if (isOpenAI) for (index in 0 until models.length()) {
                val model = models.getJSONObject(index)
                val problem = OpenAIChannelSettings.validateReasoning(model.getString("provider_model"),
                    model.optJSONObject("default_parameters")?.toString() ?: "{}").problem
                if (problem != null) {
                    showSaveError(context.getString(R.string.ui_openai_model_invalid,
                        model.getString("provider_model"), openAIProblem(problem))); return@command
                }
            }
            val draft = JSONObject(old?.toString() ?: "{}")
                .put("channel_id", channelId)
                .put("provider_id", old?.getString("provider_id") ?: adapter.selectedItem.toString())
                .put("adapter", adapter.selectedItem.toString()).put("base_url", endpoint.text.toString().trim())
                .put("channel_role", channelRole.selectedItem.toString()).put("auth_kind", auth.selectedItem.toString())
                .put("enabled", true).put("max_concurrent", 1).put("native_web_search_enabled", false)
                .put("models", models)
            var options = JSONObject(old?.optJSONObject("options")?.toString() ?: "{}")
                .put("android_display_name", id.text.toString().trim())
            if (isOpenAI) options = OpenAIChannelSettings.saveApiVariant(options, selectedVariant, apiVariantChanged)
            val endpointMarker = endpointDraft.marker()
            if (endpointMarker == null) options.remove(ChannelEndpointDraft.MANAGED_OPTION)
            else options.put(ChannelEndpointDraft.MANAGED_OPTION, endpointMarker)
            if (adapter.selectedItem.toString() == "deepseek") {
                val mode = thinkingValues[thinking.selectedItemPosition]
                if (mode == "default") options.remove("android_deepseek_thinking_mode")
                else options.put("android_deepseek_thinking_mode", mode)
            }
            draft.put("options", options)
            val bearer = auth.selectedItem.toString() == "bearer"
            if (!bearer && secret?.text?.toString().orEmpty().trim().isNotEmpty()) {
                showSaveError("当前验证方式为 none，不能保存密钥；请选择 bearer 或清空新输入的密钥"); return@command
            }
            val value = if (bearer) secret?.text?.toString().orEmpty().trim() else ""
            if (bearer && (value.isNotEmpty() || present) && !vaultAvailable) {
                showSaveError("本机加密存储不可用，保存未完成"); return@command
            }
            val mutation = JSONObject().put("mutation_kind", "put_channel").put("channel", draft)
                .put("credential_action", if (value.isEmpty()) "keep" else "set")
            if (value.isNotEmpty()) mutation.put("credential_value", value)
                .put("expected_credential_generation", credential?.getLong("generation") ?: 0L)
            clearSaveFeedback()
            apply(mutation, remember = if (bearer && (value.isNotEmpty() || present)) true else null, expectedRevision = baseRevision)
        }
        addView(saveFeedback, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            bottomMargin = space(8)
        })
        saveFailure?.takeIf { it.detail == detail && it.navigation == detailNavigation }?.let { showSaveError(it.message) }
        if (old == null) return
        if (old.getString("auth_kind") == "bearer") {
            command("清除密钥", R.drawable.ic_ui_trash, "channels:secret-clear", editable && present, UiSemantics.CommandRole.DANGER) {
                confirm("清除密钥及其本机加密保存副本？") {
                    apply(JSONObject().put("mutation_kind", "clear_credential").put("channel_id", old.getString("channel_id"))
                        .put("expected_credential_generation", row.getJSONObject("credential").getLong("generation")))
                }
            }
            if (!present) addView(text("当前没有可清除的密钥", 14))
        }
        section("管理")
        command("删除渠道", R.drawable.ic_ui_trash, "channels:remove", editable, UiSemantics.CommandRole.DANGER) {
            confirm("删除此渠道和对应模型选择？") {
                apply(JSONObject().put("mutation_kind", "remove_channel").put("channel_id", old.getString("channel_id")))
            }
        }
    }

    private fun modelTestButton(channelId: String, modelId: String, enabled: Boolean, action: () -> Unit) =
        Button(context).apply {
            tag = controlTag("channels:model-test:$channelId:$modelId")
            text = "连接测试"
            contentDescription = "测试模型连接：$modelId"
            SettingsLayout.command(this, profile, null, UiSemantics.CommandRole.SECONDARY)
            minHeight = px(maxOf(48, profile.touchTarget))
            minimumHeight = minHeight
            background = null
            setTextColor(Palette.accent)
            setPadding(space(8), space(3), space(8), space(3))
            layoutParams = LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT).apply { marginStart = space(6) }
            isEnabled = enabled
            controls.add(this to enabled)
            setOnClickListener { if (!requestPending && !released && this@SharedChannelsPage.foreground && enabled) runAction(action) }
        }

    private fun modelTestFeedback(channelId: String, modelId: String): TextView? =
        modelTests[channelId to modelId]?.let { message -> text(message, 14).apply {
            tag = controlTag("channels:model-test-result:$channelId:$modelId")
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            setPadding(space(10), 0, 0, space(8))
        } }

    private fun testModel(channelId: String, modelId: String) {
        val revision = snapshot!!.getLong("catalog_revision")
        request("model.test", JSONObject().put("channel_id", channelId).put("model_id", modelId)
            .put("expected_revision", revision)) { result ->
            modelTests[channelId to modelId] = ChannelModelProbeUi.read(channelOwner, channelId, modelId, revision, result)
            render()
        }
    }

    private fun editModel(old: JSONObject?, allowDelete: Boolean, save: (JSONObject) -> Unit, delete: () -> Unit,
                          modelIndex: Int = -1, checkpoint: JSONObject? = null, existingIds: Set<String> = emptySet(),
                          openAIReasoning: Boolean = false, nativeStreaming: Boolean = false) {
        val contents = LinearLayout(context).apply {
            orientation = VERTICAL; setPadding(space(16), space(8), space(16), space(16))
        }
        val id = input(checkpoint?.getString("model_id") ?: old?.getString("model_id") ?: "", "模型标识")
        val provider = input(checkpoint?.getString("provider_model") ?: old?.getString("provider_model") ?: "", "模型名称／Endpoint ID")
        val modelIdentifierView = id.apply { this.id = View.generateViewId() }
        val modelNameView = provider.apply { this.id = View.generateViewId() }
        contents.addView(text("模型标识", 13).apply { labelFor = modelIdentifierView.id })
        contents.addView(id)
        contents.addView(text("模型名称／Endpoint ID", 13).apply { labelFor = modelNameView.id })
        contents.addView(provider)
        val checks = linkedMapOf<String, CheckBox>()
        operations.forEach { operation ->
            val check = CheckBox(context).apply {
                text = operation; textSize = profile.font(14); minimumHeight = px(profile.touchTarget)
                isSaveEnabled = false
                isChecked = operation in (checkpoint?.getJSONArray("operations")?.strings() ?: old?.getJSONArray("operations")?.strings() ?: setOf("chat"))
            }
            checks[operation] = check; contents.addView(check)
        }
        val capabilities = old?.getJSONArray("capabilities")?.strings() ?: emptySet()
        val tools = CheckBox(context).apply { text = "工具调用"; isChecked = checkpoint?.getBoolean("tools") ?: ("tool_calling" in capabilities); textSize = profile.font(14); minimumHeight = px(profile.touchTarget); isSaveEnabled = false }
        val vision = CheckBox(context).apply { text = "图片输入"; isChecked = checkpoint?.getBoolean("vision") ?: ("vision_input" in capabilities); textSize = profile.font(14); minimumHeight = px(profile.touchTarget); isSaveEnabled = false }
        contents.addView(tools); contents.addView(vision)
        val streaming = if (nativeStreaming) CheckBox(context).apply {
            text = context.getString(R.string.ui_native_chat_stream)
            tag = controlTag("channels:model-streaming")
            textSize = profile.font(14)
            minimumHeight = px(profile.touchTarget)
            isSaveEnabled = false
            isChecked = checkpoint?.optBoolean("streaming", "streaming" in capabilities)
                ?: ("streaming" in capabilities)
            isEnabled = checks["chat"]?.isChecked == true
            checks["chat"]?.setOnCheckedChangeListener { _, checked -> isEnabled = checked }
            contents.addView(this)
        } else null
        val defaults = input(checkpoint?.getString("default_parameters") ?: old?.optJSONObject("default_parameters")?.toString() ?: "{}", "默认参数 JSON")
        defaults.isSingleLine = false; defaults.minLines = 2
        defaults.tag = controlTag("channels:model-default-parameters")
        val dialogControls = mutableListOf<View>()
        var advancedExpanded = checkpoint?.optBoolean("advanced_expanded") ?: false
        var revealParameters: () -> Unit = {}
        if (openAIReasoning) {
            val specifyEffort = Switch(context).apply {
                text = context.getString(R.string.ui_openai_specify_reasoning)
                SettingsLayout.text(this, profile, 14)
                minimumHeight = px(profile.touchTarget); isSaveEnabled = false
                tag = controlTag("channels:model-reasoning-enabled")
            }
            contents.addView(specifyEffort)
            contents.addView(text(context.getString(R.string.ui_openai_reasoning_default), 13))
            val initial = OpenAIChannelSettings.readReasoning(defaults.text.toString())
            var effortValues = (OpenAIChannelSettings.efforts(provider.text.toString()) + initial.effort).distinct()
            var displayedEffort = initial.effort
            fun effortLabels(values: List<String>) = values.map { value ->
                if (value in OpenAIChannelSettings.efforts(provider.text.toString())) value
                else context.getString(R.string.ui_openai_preserved_value, value)
            }
            val effort = choice(context.getString(R.string.ui_openai_reasoning_effort), effortLabels(effortValues),
                effortLabels(effortValues)[effortValues.indexOf(initial.effort)], "channels:model-reasoning-effort", true, contents)
            dialogControls.add(effort)
            val reasoningFeedback = text("", 13).apply {
                tag = controlTag("channels:model-reasoning-feedback"); setTextColor(Palette.error)
                accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            }
            contents.addView(reasoningFeedback)
            val advanced = LinearLayout(context).apply { orientation = VERTICAL }
            val fieldLabel = text(context.getString(R.string.ui_openai_default_parameters), 13)
            defaults.id = View.generateViewId(); fieldLabel.labelFor = defaults.id
            advanced.addView(fieldLabel); advanced.addView(defaults)
            val advancedToggle = button(context.getString(R.string.ui_openai_advanced_parameters),
                R.drawable.ic_ui_chevron_right, "channels:model-advanced", true) {}
            dialogControls.add(advancedToggle)
            fun showAdvanced(value: Boolean) {
                advancedExpanded = value
                advanced.visibility = if (value) View.VISIBLE else View.GONE
                advancedToggle.stateDescription = context.getString(if (value)
                    R.string.ui_openai_expanded else R.string.ui_openai_collapsed)
                SettingsLayout.command(advancedToggle, profile,
                    if (value) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right,
                    UiSemantics.CommandRole.SECONDARY)
            }
            advancedToggle.setOnClickListener { showAdvanced(!advancedExpanded) }
            contents.addView(advancedToggle); contents.addView(advanced)
            revealParameters = { showAdvanced(true) }
            showAdvanced(advancedExpanded)
            var synchronizing = false
            fun synchronizeReasoning() {
                val state = OpenAIChannelSettings.validateReasoning(provider.text.toString(), defaults.text.toString())
                synchronizing = true
                try {
                    specifyEffort.isChecked = state.enabled
                    specifyEffort.isEnabled = state.parameters != null
                    val values = (OpenAIChannelSettings.efforts(provider.text.toString()) +
                        if (state.enabled) listOf(state.effort) else emptyList()).distinct()
                    displayedEffort = state.effort
                    if (values != effortValues) {
                        effortValues = values
                        @Suppress("UNCHECKED_CAST")
                        (effort.adapter as ArrayAdapter<String>).apply { clear(); addAll(effortLabels(values)) }
                    }
                    effort.setSelection(effortValues.indexOf(state.effort).coerceAtLeast(0))
                    effort.isEnabled = state.parameters != null && state.enabled
                    reasoningFeedback.text = state.problem?.let(::openAIProblem).orEmpty()
                    reasoningFeedback.visibility = if (reasoningFeedback.text.isBlank()) View.GONE else View.VISIBLE
                } finally { synchronizing = false }
            }
            specifyEffort.setOnCheckedChangeListener { _, checked ->
                if (!synchronizing) {
                    val state = OpenAIChannelSettings.readReasoning(defaults.text.toString())
                    if (state.parameters != null)
                        defaults.setText(OpenAIChannelSettings.writeReasoning(defaults.text.toString(), checked, state.effort))
                    else synchronizeReasoning()
                }
            }
            effort.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, itemId: Long) {
                    val value = effortValues.getOrNull(position) ?: return
                    if (!synchronizing && specifyEffort.isChecked && position == effort.selectedItemPosition && value != displayedEffort)
                        defaults.setText(OpenAIChannelSettings.writeReasoning(defaults.text.toString(), true, value))
                }
                override fun onNothingSelected(parent: AdapterView<*>?) {}
            }
            listOf(defaults, provider).forEach { field ->
                field.addTextChangedListener(object : TextWatcher {
                    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                    override fun afterTextChanged(s: Editable?) { defaults.error = null; synchronizeReasoning() }
                })
            }
            synchronizeReasoning()
        } else contents.addView(defaults)
        val feedback = text("", 14).apply {
            visibility = View.GONE; setTextColor(Palette.error)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        contents.addView(feedback)
        val dialog = AlertDialog.Builder(context).setTitle(if (old == null) "添加模型" else "编辑模型")
            .setView(SettingsLayout.dialogContent(context, contents)).setPositiveButton("保存", null)
            .setNegativeButton("取消", null)
        if (allowDelete) dialog.setNeutralButton("删除") { _, _ -> confirm("删除模型？") { delete() } }
        else if (old != null) contents.addView(text("仅剩一个模型，不能删除", 14))
        val visible = dialog.create()
        activeDialog?.dismiss(); activeDialog = visible
        readModelDraft = { JSONObject().put("index", modelIndex).put("model_id", id.text.toString())
            .put("provider_model", provider.text.toString()).put("operations", JSONArray(checks.filterValues { it.isChecked }.keys.toList()))
            .put("tools", tools.isChecked).put("vision", vision.isChecked).put("default_parameters", defaults.text.toString())
            .put("streaming", streaming?.isChecked)
            .put("advanced_expanded", advancedExpanded) }
        visible.setOnDismissListener {
            controls.removeAll { (view, _) -> view in dialogControls }
            if (activeDialog === visible) { activeDialog = null; readModelDraft = null; if (!rebuilding) modelDraft = null }
        }
        visible.setOnShowListener {
            SettingsLayout.dialog(visible, profile)
            visible.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                id.error = null; provider.error = null; defaults.error = null
                feedback.text = ""; feedback.visibility = View.GONE
                val modelId = id.text.toString().trim()
                val providerModel = provider.text.toString().trim()
                if (modelId.isEmpty()) { id.error = "请填写模型标识"; return@setOnClickListener }
                if (!Regex("[!-~]{1,128}").matches(modelId)) {
                    id.error = "模型标识请使用 1 至 128 个英文、数字或符号，不含空格"; return@setOnClickListener
                }
                if (modelId in existingIds) { id.error = "同一渠道内的模型标识不能重复"; return@setOnClickListener }
                if (providerModel.isEmpty() || providerModel.codePointCount(0, providerModel.length) > 256) {
                    provider.error = "模型名称或 Endpoint ID 不能为空，最长 256 字符"; return@setOnClickListener
                }
                val selected = checks.filterValues { it.isChecked }.keys
                if (selected.isEmpty()) {
                    feedback.text = "至少选择一种模型操作能力"; feedback.visibility = View.VISIBLE
                    return@setOnClickListener
                }
                val parameters = if (openAIReasoning) {
                    val state = OpenAIChannelSettings.validateReasoning(providerModel, defaults.text.toString())
                    if (state.problem != null) {
                        revealParameters(); defaults.error = openAIProblem(state.problem); return@setOnClickListener
                    }
                    state.parameters!!
                } else try { JSONObject(defaults.text.toString()) }
                    catch (_: Exception) { defaults.error = "默认参数必须是 JSON 对象"; return@setOnClickListener }
                try {
                    val caps = capabilities.toMutableSet().apply {
                        remove("tool_calling"); remove("vision_input")
                        if (tools.isChecked) add("tool_calling")
                        if (vision.isChecked) add("vision_input")
                        if (streaming != null) {
                            if (streaming.isChecked && streaming.isEnabled) add("streaming") else remove("streaming")
                        }
                    }
                    save(JSONObject(old?.toString() ?: "{}").put("model_id", modelId)
                        .put("provider_model", providerModel).put("operations", JSONArray(selected.toList()))
                        .put("capabilities", JSONArray(caps.sorted())).put("default_parameters", parameters))
                    visible.dismiss()
                } catch (_: Exception) {
                    feedback.text = "模型修改未完成，请核对模型目录"; feedback.visibility = View.VISIBLE
                }
            }
        }
        visible.show()
    }

    private fun openAIProblem(problem: OpenAIChannelSettings.Problem): String = context.getString(when (problem) {
        OpenAIChannelSettings.Problem.JSON_OBJECT -> R.string.ui_openai_parameters_invalid
        OpenAIChannelSettings.Problem.REASONING_OBJECT -> R.string.ui_openai_reasoning_object_invalid
        OpenAIChannelSettings.Problem.CONFLICTING_EFFORTS -> R.string.ui_openai_reasoning_conflict
        OpenAIChannelSettings.Problem.INVALID_EFFORT -> R.string.ui_openai_reasoning_invalid
        OpenAIChannelSettings.Problem.UNSUPPORTED_EFFORT -> R.string.ui_openai_reasoning_unsupported
    })

    private fun section(title: String) { addView(text(title, 16, true).apply { setPadding(0, space(16), 0, space(6)); setAccessibilityHeading(true) }) }
    private fun channelName(channel: JSONObject): String = channel.optJSONObject("options")
        ?.optString("android_display_name")?.takeIf { it.isNotBlank() } ?: channel.getString("channel_id")
    private fun setting(title: String, summary: String, key: String, enabled: Boolean = true,
                        stateLabel: String? = null, tone: UiSemantics.Tone = UiSemantics.Tone.NEUTRAL,
                        testTarget: Pair<String, String>? = null,
                        testOptions: JSONObject? = null,
                        action: () -> Unit) {
        val row = settingRow(title, summary, key, enabled, stateLabel, tone, action = action)
        if (testTarget == null && testOptions == null) addView(row) else {
            val line = LinearLayout(context).apply { orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            line.addView(row, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            val models = testOptions?.getJSONArray("models")
            val channelId = testTarget?.first ?: testOptions!!.getString("channel_id")
            line.addView(modelTestButton(channelId, testTarget?.second ?: "select", enabled && (models == null || models.length() > 0)) {
                if (testTarget != null) testModel(testTarget.first, testTarget.second)
                else if (models!!.length() == 1) testModel(channelId, models.getJSONObject(0).getString("model_id"))
                else {
                    val ids = (0 until models!!.length()).map { models.getJSONObject(it).getString("model_id") }
                    val dialog = AlertDialog.Builder(context).setTitle("选择一个模型进行连接测试")
                        .setItems(ids.toTypedArray()) { _, index ->
                            if (!released && foreground && !requestPending) testModel(channelId, ids[index])
                        }.setNegativeButton("取消", null).create()
                    activeDialog?.dismiss(); activeDialog = dialog
                    dialog.setOnDismissListener { if (activeDialog === dialog) activeDialog = null }
                    dialog.show()
                }
            }.apply { if (testOptions != null) { tag = controlTag("channels:channel-test:$channelId"); contentDescription = "连接测试：$title" } })
            addView(line)
            testTarget?.let { target -> modelTestFeedback(target.first, target.second)?.let { addView(it) } }
        }
    }
    private fun settingRow(title: String, summary: String, key: String, enabled: Boolean = true,
                           stateLabel: String? = null, tone: UiSemantics.Tone = UiSemantics.Tone.NEUTRAL,
                           glyph: Int = R.drawable.ic_ui_chevron_right, action: () -> Unit): LinearLayout {
        val row = LinearLayout(context).apply {
            orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            tag = controlTag(key); isEnabled = enabled; alpha = if (enabled) 1f else 0.55f
            minimumHeight = px(profile.settingsRowMin); setPadding(space(10), space(8), space(8), space(8))
            setBackgroundColor(Palette.surface)
            val copy = LinearLayout(context).apply { orientation = VERTICAL }
            val headline = SettingsActionRow(context, profile)
            headline.addView(text(title, 16), LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            if (stateLabel != null) headline.addView(UiSemantics.status(text("", 13), profile, stateLabel, tone))
            copy.addView(headline)
            copy.addView(text(summary, 12).apply { setPadding(0, space(4), 0, 0) })
            addView(copy, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(ImageView(context).apply {
                setImageResource(glyph); imageTintList = ColorStateList.valueOf(Palette.muted)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LayoutParams(px(20), px(20)).apply { marginStart = space(6) })
            setOnClickListener { if (!released && !requestPending && enabled) runAction(action) }
            contentDescription = listOfNotNull(title, stateLabel, summary).joinToString("，"); isFocusable = true
            layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = px(1) }
        }
        controls.add(row to enabled)
        return row
    }
    private fun command(title: String, icon: Int?, key: String, enabled: Boolean = true,
        role: UiSemantics.CommandRole = UiSemantics.CommandRole.SECONDARY, action: () -> Unit) {
        addView(button(title, icon, key, enabled, role, action))
    }
    private fun button(title: String, icon: Int?, key: String, enabled: Boolean,
        role: UiSemantics.CommandRole = UiSemantics.CommandRole.SECONDARY, action: () -> Unit) = Button(context).apply {
        text = title; tag = controlTag(key); textSize = profile.font(14); isAllCaps = false; minimumHeight = px(profile.touchTarget)
        setTextColor(Palette.accent); backgroundTintList = ColorStateList.valueOf(Palette.accentSoft)
        SettingsLayout.command(this, profile, icon, role)
        isEnabled = enabled; setOnClickListener { if (!requestPending && !released) runAction(action) }
        controls.add(this to enabled)
        layoutParams = LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = space(8) }
    }
    private fun choice(title: String, options: List<String>, value: String, key: String, enabled: Boolean,
        container: LinearLayout = this): Spinner {
        val fieldLabel = text(title, 13)
        container.addView(fieldLabel)
        return Spinner(context).apply {
            id = View.generateViewId(); fieldLabel.labelFor = id
            tag = controlTag(key); minimumHeight = px(profile.touchTarget); isEnabled = enabled
            adapter = object : ArrayAdapter<String>(context, android.R.layout.simple_spinner_dropdown_item, options) {
                private fun styled(view: View): View = view.apply {
                    (this as? TextView)?.let { label ->
                        SettingsLayout.choiceItem(label, profile)
                        label.textSize = profile.font(14); label.setTextColor(Palette.ink)
                        label.minHeight = px(profile.touchTarget); label.isSingleLine = false
                        label.maxLines = Int.MAX_VALUE; label.ellipsize = null; label.letterSpacing = 0f
                        label.setPadding(space(12), space(8), space(12), space(8))
                    }
                }
                override fun getView(position: Int, convertView: View?, parent: ViewGroup): View = styled(super.getView(position, convertView, parent))
                override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View = styled(super.getDropDownView(position, convertView, parent))
            }
            isSaveEnabled = false
            controls.add(this to enabled)
            setSelection(options.indexOf(value).coerceAtLeast(0))
            container.addView(this, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
    }
    private fun field(title: String, value: String, key: String, secret: Boolean = false): EditText {
        val fieldLabel = text(title, 13).apply { setPadding(0, space(12), 0, space(6)) }
        addView(fieldLabel)
        return input(value, title).apply {
            id = View.generateViewId(); fieldLabel.labelFor = id
            tag = controlTag(key)
            if (secret) { inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD; secrets.add(this) }
            this@SharedChannelsPage.addView(this, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
    }
    private fun input(value: String, hintText: String) = EditText(context).apply {
        setText(value); hint = hintText; textSize = profile.font(16); isSingleLine = true; minimumHeight = px(profile.touchTarget)
        isSaveEnabled = false; importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO; setTextColor(Palette.ink)
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
        SettingsLayout.input(this, profile); background = background()
    }
    private fun text(value: String, size: Int, bold: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, if (size == 14) 16 else size)
        setTextColor(if (size < 14) Palette.muted else Palette.ink)
        if (bold) setTypeface(typeface, Typeface.BOLD)
    }
    private fun background() = GradientDrawable().apply {
        setColor(Palette.surface); cornerRadius = px(profile.corner).toFloat(); setStroke(px(1), Palette.divider)
    }
    private fun px(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun updateControls() {
        controls.forEach { (control, allowed) -> control.isEnabled = allowed && !requestPending && !released && foreground }
    }
    private fun space(value: Int) = px(profile.spacing(value))
    private fun controlTag(value: String) = if (channelOwner == MobileChannelOwner.WORKBENCH)
        value.replaceFirst("channels:", "workbench_channels:") else value
    private fun JSONArray.strings(): Set<String> = (0 until length()).map { getString(it) }.toSet()
    private fun confirm(title: String, action: () -> Unit) {
        val dialog = AlertDialog.Builder(context).setTitle(title).setNegativeButton("取消", null)
            .setPositiveButton("确认") { _, _ -> if (!released && foreground && !requestPending) runAction(action) }.create()
        activeDialog?.dismiss(); activeDialog = dialog
        dialog.setOnDismissListener { if (activeDialog === dialog) activeDialog = null }
        dialog.show()
    }
    private fun runAction(action: () -> Unit) {
        try { action() } catch (_: Exception) {
            errorText = readableError("channels.operation_failed")
            notice?.text = errorText
            updateControls()
        }
    }
    private fun readableError(code: String?, details: JSONObject? = null): String =
        ChannelConfigurationErrors.message(channelOwner, code, details)
    private fun publicationText(): String? = publication?.let {
        context.getString(it.messageResource, it.publicationError.orEmpty())
    }
    private fun requestError(operation: String, code: String?, details: JSONObject? = null): String {
        if (operation == "model.test") return ChannelModelProbeUi.failure(code)
        if (code?.startsWith("mobile.search.") == true) return when (code.substringAfter("mobile.search.")) {
            "revision_conflict" -> "搜索设置已更新，请重新选择后保存"
            "credential_required", "credential_invalid" -> "请填写有效的 DeepSeek API Key"
            "credential_store_failed", "credential_vault_unavailable" -> "密钥未能安全保存，原设置保持不变"
            "credential_cleanup_pending" -> "旧密钥清理未完成，请稍后重试"
            else -> "搜索设置未能完成，请刷新确认当前状态"
        }
        val saved = if (operation == "catalog.snapshot") publicationText() else null
        return if (saved == null) readableError(code, details) else saved + "\n" + readableError(code, details)
    }
}
