package com.yichen.android

import org.json.JSONObject

internal enum class MobileChannelOwner(val owner: String, val module: String, val draftKey: String) {
    BEICHEN("beichen", "beichen_channels", "beichen_channels"),
    WORKBENCH("workbench", "workbench_channels", "workbench_channels");

    val roles: Set<String> get() = if (this == BEICHEN)
        setOf("primary_chat", "vision", "embedding", "rerank", "tts", "stt") else setOf("parent")

    fun validateSnapshot(value: JSONObject) {
        require(value.getString("owner") == owner) { "channels.owner_mismatch" }
        val bindings = value.getJSONObject("bindings")
        require(bindings.has(owner) && !bindings.has(if (this == BEICHEN) "workbench" else "beichen")) {
            "channels.owner_mismatch"
        }
        require(value.getLong("catalog_revision") >= 0L)
        value.getJSONArray("channels")
        value.getJSONObject("model_permissions")
        if (this == WORKBENCH) require((value.optJSONArray("builtin_speech_channels")?.length() ?: 0) == 0) {
            "channels.owner_mismatch"
        }
    }
}

/** Defaults apply only to untouched new forms, never to saved authentication. */
internal class ChannelAuthenticationDraft(
    adapter: String,
    existingAuth: String? = null,
    restoredAuth: String? = null,
    restoredExplicit: Boolean? = null,
) {
    private val existing = existingAuth != null
    var authKind: String = existingAuth ?: restoredAuth ?: defaultAuth(adapter)
        private set
    var explicitlySelected: Boolean = existing || (restoredExplicit ?: (restoredAuth != null))
        private set

    fun markExplicitSelection() { if (!existing) explicitlySelected = true }

    fun selected(value: String) {
        require(value in setOf("bearer", "none"))
        if (!existing && value != authKind) {
            authKind = value
            explicitlySelected = true
        }
    }

    fun adapterChanged(adapter: String, credentialSupplied: Boolean): String {
        if (!existing && !explicitlySelected)
            authKind = if (credentialSupplied) "bearer" else defaultAuth(adapter)
        return authKind
    }

    private fun defaultAuth(adapter: String): String = if (adapter == "ollama") "none" else "bearer"
}

/** Only untouched automatic values follow provider changes; edits stay verbatim. */
internal class ChannelEndpointDraft(
    defaults: JSONObject?,
    adapter: String,
    initialEndpoint: String? = null,
    existingMarker: JSONObject? = null,
    restoredManaged: Boolean? = null,
) {
    private val version = versionOf(defaults?.opt("version"))
    private val providers = defaults?.optJSONObject("providers") ?: JSONObject()
    private var adapter = adapter
    var value: String = initialEndpoint ?: defaultFor(adapter).orEmpty()
        private set
    var managed: Boolean = restoredManaged ?: (initialEndpoint == null || version != null &&
        existingMarker?.keys()?.asSequence()?.toSet() == setOf("version", "adapter", "base_url") &&
        versionOf(existingMarker?.opt("version")) == version && existingMarker?.optString("adapter") == adapter &&
        existingMarker?.optString("base_url") == initialEndpoint && initialEndpoint == defaultFor(adapter))
        private set

    private fun defaultFor(provider: String): String? =
        (providers.opt(provider) as? String)?.takeIf { version != null && it.isNotBlank() }

    fun edited(endpoint: String) { value = endpoint; managed = false }

    fun providerChanged(provider: String): String {
        if (provider != adapter) {
            adapter = provider
            if (managed) value = defaultFor(provider).orEmpty()
        }
        return value
    }

    fun marker(): JSONObject? = if (!managed || version == null || value != defaultFor(adapter)) null else
        JSONObject().put("version", version).put("adapter", adapter).put("base_url", value)

    companion object {
        const val MANAGED_OPTION = "android_managed_endpoint"
        private fun versionOf(value: Any?): Int? = if ((value is Int || value is Long) &&
            (value as Number).toLong() in 1L..Int.MAX_VALUE.toLong()) (value as Number).toInt() else null
    }
}

internal object ChannelModelProbeUi {
    private val safeCode = Regex("(?:[A-Z][A-Z0-9_]*-[0-9]{3}|(?:llm|mobile)\\.[a-z0-9_.-]{1,160})")

    fun read(owner: MobileChannelOwner, channelId: String, modelId: String, revision: Long, value: JSONObject): String {
        fun integer(key: String): Long {
            val item = value.opt(key)
            require(item is Int || item is Long)
            return (item as Number).toLong()
        }
        require(value.getString("owner") == owner.owner && value.getString("channel_id") == channelId &&
            value.getString("model_id") == modelId && integer("catalog_revision") == revision)
        require(value.opt("success") is Boolean)
        val duration = integer("duration_ms")
        require(duration >= 0L)
        require(value.has("error_code") && value.has("http_status"))
        require(value.isNull("error_code") || value.opt("error_code") is String)
        val code = value.opt("error_code") as? String
        val status = if (value.isNull("http_status")) null else integer("http_status")
        require(code == null || code.matches(safeCode))
        require(status == null || status in 100L..599L)
        if (value.getBoolean("success")) {
            require(code == null && status == null)
            return "连接通过 · $duration ms"
        }
        require(code != null)
        return if (status != null) "连接测试失败 · HTTP $status" else failure(code)
    }

    fun failure(code: String?): String = when {
        code?.endsWith("credential_required") == true -> "连接测试未执行：请先保存密钥"
        code?.endsWith("revision_conflict") == true || code?.endsWith("probe_configuration_changed") == true ->
            "渠道配置已变化，请重新读取后测试"
        code?.endsWith("probe_operation_unsupported") == true -> "连接测试未执行：模型能力与渠道用途不匹配"
        code?.endsWith("probe_operation_unavailable") == true -> "连接测试未执行：此用途尚无独立测试接口"
        code?.endsWith("probe_response_invalid") == true -> "连接测试失败：接口未返回有效的模型结果"
        code?.contains("timeout") == true || code == "QUEUE-003" -> "连接测试超时"
        code?.endsWith("native_port_unavailable") == true -> "连接测试未执行：本地推理服务不可用"
        code?.endsWith("probe_arguments_invalid") == true -> "连接测试请求无效"
        else -> "连接测试未通过" + (code?.takeIf { it.matches(safeCode) }?.let { "（$it）" } ?: "")
    }
}

internal object ChannelConfigurationErrors {
    private val roleNames = mapOf("primary_chat" to "人格主模型", "vision" to "视觉辅助模型",
        "embedding" to "向量模型", "rerank" to "重排模型", "tts" to "语音合成",
        "stt" to "语音识别", "parent" to "父智能体模型")
    private val operationNames = mapOf("chat" to "对话", "image_understanding" to "视觉识别",
        "embedding" to "向量", "rerank" to "重排", "text_to_speech" to "语音合成",
        "speech_to_text" to "语音识别")

    fun message(owner: MobileChannelOwner, code: String?, details: JSONObject? = null): String {
        if (code in setOf("mobile.channels.binding_model_invalid", "mobile.channels.channel_bound")) {
            bindingMessage(owner, details)?.let { return it }
        }
        return when (code?.substringAfterLast('.')) {
            "revision_conflict" -> "本次修改未保存：渠道设置已变化，正在重新读取最新设置"
            "credential_generation_conflict" -> "本次修改未保存：密钥已被更新，请重新读取后再填写"
            "runtime_must_be_closed" -> "本域运行状态暂不允许变更配置，请重新读取查看；当前修改未保存"
            "microphone_busy" -> "当前正在录音，修改未保存；请停止录音后再保存"
            "voice_input_busy" -> "当前正在处理语音输入，修改未保存；请等待输入处理结束后再保存"
            "runtime_busy" -> "本域正在处理输入或切换运行状态，修改未保存；请待当前操作结束后重试"
            "identity_unavailable", "identity_required", "authenticated_scope_unavailable", "host_unavailable" ->
                "当前身份未就绪，不能读取或保存渠道；请先解锁身份并确认工作区可用"
            "configuration_permission_denied", "permission_denied", "authorization_failed" ->
                "当前身份或渠道配置权限校验未通过；请检查授权并重新读取，核对保存结果"
            "scope_changed", "scope_mismatch", "owner_mismatch", "owner_invalid", "legacy_import_owner_invalid" ->
                "身份、工作区或渠道所属域已变化，不能沿用此页面保存；请重新打开对应渠道页"
            "invalid_response" -> "渠道状态尚未确认，请重新读取查看"
            "outcome_unknown" -> "保存结果尚未确认，请重新读取查看，勿重复提交"
            "protected_credential_store_failed" -> "本机加密保存失败，修改未保存，原密钥未更改"
            "credential_vault_unavailable", "credential_vault_invalid" -> "本机加密存储不可用，修改未保存"
            "protected_credential_unavailable", "protected_credential_invalid" ->
                "本机保存的密钥无法读取，请重新填写密钥后保存"
            "credential_required" -> "未配置所需密钥，请填写密钥后保存"
            "credential_invalid" -> "密钥不能为空、不能包含空白且最长 8192 字符，修改未保存"
            "credential_not_supported", "remember_credential_not_supported" ->
                "此渠道验证方式不支持密钥操作，修改未保存"
            "credential_replay_unavailable", "idempotency_receipt_expired" ->
                "旧保存请求已不能重放，请重新读取并核对当前设置"
            "session_credential_not_absent" -> "当前密钥状态不允许载入会话密钥，请重新读取核对"
            "channel_bound" -> "渠道仍有模型角色选择，不能删除；请先更换或取消这些模型选择"
            "binding_model_invalid", "bound_model" ->
                "模型标识或能力与当前角色选择不一致，修改未保存；请保留所选模型与所需能力，或先调整模型选择"
            "binding_role_invalid" -> "当前域不支持此模型角色，修改未保存"
            "auth_kind_immutable" -> "已有渠道的验证方式不能修改，修改未保存；请新建另一渠道"
            "channel_not_found" -> "此渠道已不存在，修改未保存；请重新读取渠道目录"
            "channel_capacity" -> "渠道数量已达到 256 个上限，修改未保存"
            "models_required" -> "至少需要一个模型，修改未保存"
            "models_duplicate" -> "同一渠道内的模型标识不能重复，修改未保存"
            "model_invalid" -> "模型标识、操作能力或默认参数不符合渠道协议，修改未保存；请检查模型目录"
            "base_url_invalid" -> "接口地址须为 HTTP(S) 地址，不能含账号、密码、查询参数或片段，修改未保存"
            "base_url_insecure" -> "当前 Bearer 验证方式要求非本机接口使用 HTTPS，修改未保存"
            "adapter_unsupported" -> "不支持此渠道类型，修改未保存"
            "authentication_invalid" -> "验证方式与渠道类型不匹配，修改未保存"
            "concurrency_invalid", "unsupported_policy" -> "此渠道策略不受安卓端支持，修改未保存"
            "local_permission_required" -> "本地模型尚未授权，不能使用该模型"
            "nonlocal_permission_required" -> "非本地模型尚未授权，不能使用该模型"
            "workbench_parent_binding_required" -> "请先选择工作台父智能体模型"
            "beichen_primary_binding_required" -> "请先选择北辰人格主模型"
            "primary_binding_required" -> "请先选择要使用的模型"
            "selected_route_unavailable" -> "所选模型当前不可用，请核对接口、密钥和模型配置"
            "idempotency_conflict" -> "保存请求标识发生冲突，本次请求未执行；请重新读取核对设置"
            "legacy_import_not_empty" -> "当前目录已有配置，不能重复导入旧渠道"
            "storage_integrity", "schema_version_unsupported" -> "本域渠道存储校验未通过，不能继续保存"
            "closed", "runtime_owner_conflict", "runtime_projection_invalid", "runtime_projection_unavailable" ->
                "本域渠道运行状态不可用，请重新打开渠道页面"
            "queue_full" -> "本机请求队列已满，本次操作未执行；请等待当前请求结束后重试"
            "request_invalid", "request_json_invalid", "channel_invalid", "configuration_invalid",
            "legacy_configuration_invalid", "remember_credential_invalid", "permission_invalid", "invalid_payload" ->
                "渠道配置不符合保存协议，修改未保存；请检查接口、模型和验证方式"
            "operation_unavailable", "component_unavailable" -> "当前渠道操作不可用，请重新打开渠道页面"
            "operation_failed" -> "操作结果尚未确认，请重新读取核对，勿重复提交"
            else -> "操作未完成，请重新读取渠道状态" +
                (code?.takeIf { it.matches(Regex("[A-Za-z0-9_.-]{1,192}")) }?.let { "（$it）" } ?: "")
        }
    }

    private fun bindingMessage(owner: MobileChannelOwner, details: JSONObject?): String? {
        val rows = details?.optJSONArray("binding_restrictions") ?: return null
        val reasons = (0 until rows.length().coerceAtMost(owner.roles.size)).mapNotNull { index ->
            val row = rows.optJSONObject(index) ?: return@mapNotNull null
            val role = row.optString("role")
            val model = row.optString("model_id")
            if (row.optString("owner") != owner.owner || role !in owner.roles ||
                !model.matches(Regex("[!-~]{1,128}"))) return@mapNotNull null
            val selected = "${roleNames.getValue(role)}（$model）"
            when (row.optString("reason")) {
                "channel_bound" -> "$selected 仍选择此渠道，不能删除渠道"
                "model_missing" -> "$selected 仍被选择，不能删除或更改其模型标识"
                "operation_required" -> operationNames[row.optString("required_operation")]?.let {
                    "$selected 必须保留“$it”能力"
                }
                "channel_role_required" -> if (row.optString("required_channel_role") == "chat")
                    "$selected 要求渠道用途为 chat" else null
                "capability_required" -> if (row.optString("required_capability") == "vision_input")
                    "$selected 必须保留图片输入能力" else null
                else -> null
            }
        }
        return reasons.takeIf { it.isNotEmpty() }?.joinToString("；")?.let {
            "修改未保存：$it。请保留当前选择所需的定义，或先调整模型选择"
        }
    }
}

/** A view of original catalog publication receipts, never another catalog. */
internal data class ChannelConfigurationPublication(
    val owner: MobileChannelOwner,
    val catalogRevision: Long,
    val publicationPending: Boolean,
    val publishedCatalogRevision: Long?,
    val publicationError: String?,
) {
    enum class State { ON_DEMAND, PENDING, NOT_APPLIED, APPLIED }

    val state: State get() = when {
        publicationError != null -> State.NOT_APPLIED
        publicationPending -> State.PENDING
        publishedCatalogRevision != null && publishedCatalogRevision >= catalogRevision -> State.APPLIED
        else -> State.ON_DEMAND
    }
    val messageResource: Int get() = when (state) {
        State.ON_DEMAND -> R.string.ui_channel_configuration_on_demand
        State.PENDING -> R.string.ui_channel_configuration_pending
        State.NOT_APPLIED -> R.string.ui_channel_configuration_not_applied
        State.APPLIED -> R.string.ui_channel_configuration_applied
    }

    companion object {
        fun mutationOwner(module: String, operation: String): MobileChannelOwner? {
            if (operation !in setOf("catalog.apply", "model.bind", "model.permissions", "catalog.import_legacy")) return null
            return when (module) {
                "channels", "beichen_channels" -> MobileChannelOwner.BEICHEN
                "workbench_channels" -> MobileChannelOwner.WORKBENCH
                else -> null
            }
        }

        fun snapshot(owner: MobileChannelOwner, value: JSONObject): ChannelConfigurationPublication {
            owner.validateSnapshot(value)
            return read(owner, value)
        }

        fun receipt(owner: MobileChannelOwner, value: JSONObject): ChannelConfigurationPublication {
            require(value.opt("saved") == true && !value.has("_host_error") && value.opt("ok") != false) {
                "mobile.channels.invalid_response"
            }
            // A replay keeps its saved revision even after newer publication.
            return read(owner, value, allowNewerPublished = true)
        }

        fun currentReceipt(owner: MobileChannelOwner, value: JSONObject,
                           fence: MobileBridgeScopeFence, ticket: MobileBridgeScopeFence.Ticket?): ChannelConfigurationPublication? {
            if (!fence.accepts(ticket) || value.has("_host_error")) return null
            return receipt(owner, value)
        }

        private fun read(owner: MobileChannelOwner, value: JSONObject,
                         allowNewerPublished: Boolean = false): ChannelConfigurationPublication {
            require(value.getString("configuration_owner") == owner.owner &&
                (!value.has("owner") || value.getString("owner") == owner.owner)) { "channels.owner_mismatch" }
            val revision = value.opt("catalog_revision")
            require((revision is Int || revision is Long) && (revision as Number).toLong() >= 0L) {
                "mobile.channels.invalid_response"
            }
            val catalogRevision = (revision as Number).toLong()
            require(value.opt("publication_pending") is Boolean && value.has("published_catalog_revision") &&
                value.has("publication_error")) { "mobile.channels.invalid_response" }
            val published = value.opt("published_catalog_revision")
            require(published == JSONObject.NULL || ((published is Int || published is Long) &&
                (published as Number).toLong() >= 0L &&
                (allowNewerPublished || (published as Number).toLong() <= catalogRevision))) {
                "mobile.channels.invalid_response"
            }
            val error = value.opt("publication_error")
            require(error == JSONObject.NULL || (error is String && error.matches(Regex("[A-Za-z0-9_.-]{1,192}")))) {
                "mobile.channels.invalid_response"
            }
            return ChannelConfigurationPublication(owner, catalogRevision, value.getBoolean("publication_pending"),
                if (published == JSONObject.NULL) null else (published as Number).toLong(), error as? String)
        }
    }
}

internal object WorkbenchRuntimeUiContract {
    fun validate(value: JSONObject): JSONObject {
        require(value.opt("enabled") is Boolean && value.opt("accepting_new_tasks") is Boolean &&
            value.opt("cancellation_pending") is Boolean && value.opt("cleanup_unknown") is Boolean &&
            value.opt("revision") is Number && value.getLong("revision") >= 0L && value.getString("phase").isNotBlank()) {
            "workbench.runtime.invalid_response"
        }
        if (!value.getBoolean("enabled")) require(!value.getBoolean("accepting_new_tasks"))
        return JSONObject(value.toString())
    }

    fun acceptsNew(value: JSONObject?) = value?.optString("phase") == "running" &&
        value.optBoolean("accepting_new_tasks") && !value.optBoolean("cleanup_unknown")
        && !value.optBoolean("cancellation_pending") && !value.optBoolean("publication_pending")
}
