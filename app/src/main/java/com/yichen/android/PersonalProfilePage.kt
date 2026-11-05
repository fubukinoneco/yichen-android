package com.yichen.android

import android.app.AlertDialog
import android.app.DatePickerDialog
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Typeface
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import java.time.LocalDate
import java.util.Calendar

internal class PersonalProfilePage(context: Context, private val profile: UiDisplayProfile,
    private val model: MobilePersonalProfile, private val identity: () -> org.json.JSONObject,
    private val selectAvatar: ((String?, Int?) -> Unit) -> Unit,
    private val weather: MobileWeather, private val initialDraft: org.json.JSONObject? = null) : LinearLayout(context) {
    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
    private var loadedScope: String? = null
    private var baseline: PersonalProfileValues? = null
    private var retainedDraft = initialDraft
    private var birthday: String? = null
    private var avatar: String? = null
    private var preview: Bitmap? = null
    private var dialog: AlertDialog? = null
    private var closed = false
    private val controls = mutableListOf<View>()
    private val avatarView = CircularAvatarView(context).apply {
        tag = "profile:avatar"; contentDescription = "个人头像"; scaleType = ImageView.ScaleType.CENTER_CROP
    }
    private fun label(value: String, heading: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, if (heading) 17 else 13)
        setTextColor(if (heading) Palette.ink else Palette.muted)
        if (heading) { setTypeface(typeface, Typeface.BOLD); setAccessibilityHeading(true) }
        setPadding(0, dp(profile.spacing(if (heading) 18 else 8)), 0, dp(profile.spacing(4)))
    }
    private fun input(key: String, max: Int, multi: Boolean = false) = EditText(context).apply {
        id = View.generateViewId()
        tag = "profile:$key"; isSaveEnabled = false; SettingsLayout.input(this, profile)
        filters = arrayOf(InputFilter.LengthFilter(max)); setTextColor(Palette.ink)
        inputType = InputType.TYPE_CLASS_TEXT or if (multi) InputType.TYPE_TEXT_FLAG_MULTI_LINE else 0
        if (multi) { minLines = 3; maxLines = 8; gravity = Gravity.TOP } else isSingleLine = true
        controls.add(this)
    }
    private val nickname = input("nickname", 80)
    private val introduction = input("introduction", 2000, true)
    private val account = label("").apply { tag = "profile:account"; setTextIsSelectable(true); setTextColor(Palette.ink) }
    private val birthdayButton = Button(context).apply {
        tag = "profile:birthday"; text = "未填写"; isAllCaps = false; contentDescription = "公历生日"
        SettingsLayout.command(this, profile)
        setOnClickListener { pickBirthday() }
        controls.add(this)
    }
    private val status = label("").apply { tag = "profile:status" }
    private val reload = ImageButton(context).apply {
        tag = "profile:reload"; setImageResource(R.drawable.ic_ui_refresh)
        contentDescription = "重新读取资料"; tooltipText = contentDescription
        SettingsLayout.icon(this, profile)
        setOnClickListener { model.refresh(force = true) }
    }
    private val save = Button(context).apply {
        tag = "profile:save"; text = "保存资料"; isAllCaps = false
        SettingsLayout.command(this, profile, role = UiSemantics.CommandRole.PRIMARY)
        setOnClickListener { persist() }; controls.add(this)
    }
    private val weatherStatus = label("")
    private val weatherRefresh = ImageButton(context).apply {
        tag = "profile:weather-refresh"; setImageResource(R.drawable.ic_ui_refresh)
        contentDescription = "刷新天气"; tooltipText = contentDescription
        SettingsLayout.icon(this, profile, UiSemantics.CommandRole.SECONDARY)
        setOnClickListener { weather.refreshExplicit() }
    }
    private val weatherAction = Button(context).apply {
        tag = "profile:weather"; text = "开启天气"; isAllCaps = false; SettingsLayout.command(this, profile)
        setOnClickListener { weather.configure() }
    }

    init {
        orientation = VERTICAL; tag = "profile:page"
        isSaveEnabled = false; isSaveFromParentEnabled = false
        addView(label("基本资料", true))
        val avatarAction = ImageButton(context).apply {
                tag = "profile:select-avatar"; setImageResource(R.drawable.ic_ui_pencil)
                contentDescription = "更换头像"; tooltipText = contentDescription
                setBackgroundColor(android.graphics.Color.TRANSPARENT)
                SettingsLayout.icon(this, profile, UiSemantics.CommandRole.SECONDARY); controls.add(this)
                setOnClickListener {
                    val source = loadedScope
                    selectAvatar { value, error ->
                        if (closed || source == null || source != model.scopeKey()) return@selectAvatar
                        if (value != null) { avatar = value; displayAvatar() }
                        if (error != null) { status.setText(error); status.visibility = VISIBLE }
                    }
                }
        }
        val identityDetails = LinearLayout(context).apply {
            orientation = VERTICAL
            addView(label("昵称").apply { labelFor = nickname.id; setPadding(0, 0, 0, dp(profile.spacing(4))) })
            nickname.contentDescription = "昵称"; addView(nickname)
            addView(label("账号 ID")); addView(account)
        }
        addView(IdentityEditorGroup(context, profile, avatarView, listOf(avatarAction), identityDetails))
        addView(label("个人介绍").apply { labelFor = introduction.id })
        introduction.contentDescription = "个人介绍"; addView(introduction)
        addView(label("公历生日"))
        addView(LinearLayout(context).apply {
            orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            addView(birthdayButton, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(ImageButton(context).apply {
                tag = "profile:clear-birthday"; contentDescription = "清除生日"; tooltipText = contentDescription
                setImageResource(R.drawable.ic_ui_x); SettingsLayout.icon(this, profile); controls.add(this)
                setOnClickListener { birthday = null; birthdayButton.text = "未填写" }
            }, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        })
        addView(status)
        addView(SettingsActionRow(context, profile).apply {
            addView(save, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            addView(reload, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        })
        addView(label("天气", true))
        addView(LinearLayout(context).apply {
            orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            addView(weatherStatus, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(weatherRefresh, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        })
        addView(weatherAction)
        addView(label("Open-Meteo").apply {
            tag = "profile:weather-source"; contentDescription = "天气数据来源 Open-Meteo"
            isFocusable = true; minimumHeight = dp(profile.touchTarget)
            setOnClickListener {
                context.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse("https://open-meteo.com/")))
            }
        })
        project()
    }

    fun project() {
        if (closed) return
        val scope = model.scopeKey()
        if (scope != loadedScope) {
            dialog?.dismiss(); loadedScope = scope; baseline = null
            nickname.setText(""); introduction.setText(""); birthday = null; avatar = null; displayAvatar()
        }
        val values = model.values()
        if (baseline == null && values != null) {
            baseline = values
            val draft = retainedDraft?.let { runCatching { PersonalProfileValues.fromJson(it) }.getOrNull() } ?: values
            retainedDraft = null
            nickname.setText(draft.nickname); introduction.setText(draft.introduction)
            birthday = draft.birthday; birthdayButton.text = birthday ?: "未填写"; avatar = draft.avatar; displayAvatar()
        }
        account.text = identity().optString("account_name").takeIf { it.isNotBlank() && it != "null" } ?: "未登录"
        controls.forEach { it.isEnabled = scope != null && baseline != null && !model.loading && !model.saving }
        status.text = model.error ?: when {
            model.loading -> "正在读取资料…"
            model.saving -> "正在保存…"
            scope == null -> "请先登录身份。"
            else -> ""
        }
        status.visibility = if (status.text.isEmpty()) GONE else VISIBLE
        reload.visibility = if (model.error != null && !model.loading && !model.saving) VISIBLE else GONE
        nickname.hint = identity().optString("display_name").takeIf { it.isNotBlank() && it != "null" }.orEmpty()
        val snapshot = weather.snapshot(); val state = snapshot.optString("status")
        weatherStatus.text = when (state) {
            "off" -> if (weather.isEnabled()) "天气当前不可用。" else "天气未开启。"
            "permission_required" -> "天气需要前台定位许可，支持大致位置。"
            "loading" -> "正在获取天气…"
            "ready" -> {
                val summary = weather.summary().ifBlank { "暂无当日天气" }
                when (snapshot.optString("refreshStatus")) {
                    "loading" -> "$summary · 正在刷新"
                    "failed" -> "$summary · 刷新未成功"
                    else -> summary
                }
            }
            else -> "未能获取天气信息。"
        }
        weatherRefresh.isEnabled = weather.canRefreshExplicit()
        weatherAction.text = if (weather.isEnabled()) "天气选项" else "开启天气"
    }

    private fun displayAvatar() {
        val image = MobilePersonaAvatarPicker.preview(avatar)
        avatarView.setImageBitmap(null); preview?.recycle(); preview = image
        if (image == null) { avatarView.setImageResource(R.drawable.ic_ui_user); avatarView.setPadding(dp(16), dp(16), dp(16), dp(16)) }
        else { avatarView.setPadding(0, 0, 0, 0); avatarView.setImageBitmap(image) }
    }

    private fun pickBirthday() {
        val scope = loadedScope ?: return
        val day = birthday?.let { runCatching { LocalDate.parse(it) }.getOrNull() } ?: LocalDate.now()
        val picker = DatePickerDialog(context, { _, year, month, date ->
            if (!closed && scope == model.scopeKey()) {
                birthday = LocalDate.of(year, month + 1, date).toString(); birthdayButton.text = birthday
            }
        }, day.year, day.monthValue - 1, day.dayOfMonth)
        picker.datePicker.maxDate = System.currentTimeMillis(); dialog = picker
        picker.show()
    }

    private fun draft() = PersonalProfileValues(nickname.text.toString().trim(), birthday, introduction.text.toString(), avatar)
    fun checkpoint(): org.json.JSONObject? = if (baseline == null || closed) null else draft().toJson()
    fun dirty() = baseline != null && draft() != baseline
    private fun persist() {
        val value = try { draft().validate() } catch (_: Exception) {
            status.text = "请检查昵称、生日和介绍。"; status.visibility = VISIBLE; return
        }
        model.save(value) { success ->
            if (!closed && success) { baseline = value; status.text = "已保存"; status.visibility = VISIBLE }
        }
    }
    fun confirmLeave(leave: () -> Unit): Boolean {
        if (!dirty()) return false
        if (model.saving) return true
        dialog?.dismiss()
        dialog = AlertDialog.Builder(context).setMessage("资料尚未保存，是否放弃修改？")
            .setNegativeButton("继续编辑", null).setPositiveButton("放弃修改") { _, _ ->
                baseline = null; project(); leave()
            }.create().also { it.show() }
        return true
    }
    fun release() { closed = true; dialog?.dismiss(); avatarView.setImageBitmap(null); preview?.recycle(); preview = null }
}
