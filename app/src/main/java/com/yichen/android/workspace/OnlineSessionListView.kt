package com.yichen.android.workspace

import android.app.AlertDialog
import android.content.Context
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.TextView
import com.yichen.android.ChatChrome
import com.yichen.android.Palette
import com.yichen.android.R
import com.yichen.android.SettingsLayout
import com.yichen.android.UiDisplayProfile
import java.text.DateFormat
import java.util.Date

/** Native projection only. Selection and writes use the source-bound owner callbacks. */
internal class OnlineSessionListView(private val context: Context, private val profile: UiDisplayProfile,
    private val sourceKey: () -> String, private val durableSourceKey: () -> String, private val changed: () -> Unit,
    private val list: (OnlineSessionTarget, String?, (Result<OnlineSessionPage>) -> Unit) -> Unit,
    private val mutate: (OnlineSessionMutation, (Result<OnlineSession>) -> Unit) -> Unit,
    private val select: (OnlineSession) -> Unit,
    private val overview: () -> OnlineSessionPage?) {
    val view = column()
    private data class Scope(val source: String, val durableSource: String, val target: OnlineSessionTarget)
    private var scope: Scope? = null
    private var version = 0L
    private var directory = OnlineSessionDirectory()
    private var next: String? = null
    private var loading = false
    private var error: String? = null
    private val journal = context.getSharedPreferences("online_session_mutation_v1", Context.MODE_PRIVATE)
    private var dialog: AlertDialog? = null
    private val reads = OnlineSessionReads(sourceKey, overview, list)
    val overviewError get() = reads.error?.let { failure ->
        sessionErrorCode(failure) !in setOf("remote.unsupported_operation", "remote.capability_forbidden",
            "workspace.operation_unsupported", "workspace.incompatible", "conversation.forbidden",
            "workspace.access_denied", "workspace.permission_denied", "workspace.device_revoked")
    } == true
    fun ensureOverview(target: OnlineSessionTarget, revisit: Boolean = false) =
        reads.ensure(target, revisit, changed)
    fun loadMoreOverview(target: OnlineSessionTarget) {
        overview()?.next?.let { cursor -> reads.read(target, cursor) { changed() } }
    }
    fun retryOverview(target: OnlineSessionTarget) {
        if (overviewError) reads.read(target, null) { changed() }
    }
    var title: String? = null
        private set

    fun active(): Boolean = scope?.source == sourceKey()
    fun targets(target: OnlineSessionTarget) = active() && scope?.target == target
    fun open(target: OnlineSessionTarget, name: String) {
        reset()
        scope = Scope(sourceKey(), durableSourceKey(), target)
        title = name
        val cached = reads.recent()
        if (cached == null) refresh() else {
            directory.applyPage(cached.sessions.filter { it.target == target }, append = false)
            next = cached.next
            render()
        }
    }
    fun reset() {
        version++
        dialog?.dismiss(); dialog = null
        scope = null; title = null; directory = OnlineSessionDirectory(); next = null; loading = false; error = null
        view.removeAllViews()
    }
    fun release() { reads.invalidate(); reset() }
    private fun pendingKey(scope: Scope) = workspaceHash("${scope.durableSource}\u0000${scope.target.kind}\u0000${scope.target.id}")
    private fun pending(scope: Scope): OnlineSessionPendingWrite? = journal.getString(pendingKey(scope), null)
        ?.let { OnlineSessionPendingWrite.read(it, scope.target) }
    fun refresh() = load(null)
    fun showMenu(anchor: View, session: OnlineSession) {
        val current = scope?.takeIf { active() } ?: return
        if (loading || pending(current) != null) return
        val menu = PopupMenu(context, anchor)
        if (session.rename) menu.menu.add("重命名").setOnMenuItemClickListener {
            if (scope == current && active()) editTitle(session)
            true
        }
        if (session.close) menu.menu.add("关闭会话").setOnMenuItemClickListener {
            if (scope == current && active()) {
                dialog = AlertDialog.Builder(context).setTitle("关闭会话")
                    .setMessage("“${session.title}”将从会话列表移除。已发送的任务不会取消。")
                    .setNegativeButton("取消", null).setPositiveButton("关闭会话") { _, _ ->
                        if (scope == current && active()) submit(OnlineSessionMutation.edit(session, null))
                    }.show().also { SettingsLayout.dialog(it, profile) }
            }
            true
        }
        if (menu.menu.size() > 0) menu.show()
    }
    fun create() { if (active() && !loading && scope?.let(::pending) == null) editTitle(null) }

    private fun editTitle(session: OnlineSession?) {
        val current = scope ?: return
        val field = EditText(context).apply {
            isSingleLine = true
            hint = "会话名称"
            contentDescription = "会话名称"
            setText(session?.title.orEmpty())
            setSelection(length())
        }
        val form = column().apply { setPadding(dp(20), 0, dp(20), 0); addView(field) }
        val popup = AlertDialog.Builder(context).setTitle(if (session == null) "新建会话" else "重命名")
            .setView(form).setNegativeButton("取消", null).setPositiveButton("保存", null).show()
        dialog = popup; SettingsLayout.dialog(popup, profile)
        popup.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            if (!active() || scope != current) { popup.dismiss(); return@setOnClickListener }
            val title = runCatching { OnlineSessionProtocol.title(field.text.toString()) }.getOrElse {
                field.error = "请输入 1 至 128 个字符"; return@setOnClickListener
            }
            popup.dismiss()
            submit(if (session == null) OnlineSessionMutation.create(current.target, title)
                else OnlineSessionMutation.edit(session, title))
        }
    }
    private fun load(cursor: String?) {
        val current = scope?.takeIf { active() && !loading } ?: return
        val requested = ++version
        loading = true; error = null; render()
        reads.read(current.target, cursor) { result ->
            if (scope != current || !active() || version != requested) return@read
            loading = false
            result.onSuccess { page ->
                val incoming = page.sessions.filter { it.target == current.target }
                directory.applyPage(incoming, append = false)
                next = page.next
            }.onFailure { error = sessionNotice(it) }
            render(); changed()
        }
    }
    private fun submit(mutation: OnlineSessionMutation) {
        val current = scope?.takeIf { active() && !loading && it.target == mutation.target } ?: return
        val attempt = OnlineSessionWriteAttempt.start(mutation, pending(current)) ?: return
        val requested = ++version
        val key = pendingKey(current)
        if (!journal.edit().putString(key, attempt.entry.json()).commit()) {
            error = "无法保存待确认的操作"; render(); return
        }
        loading = true; error = null; render()
        mutate(mutation) { result ->
            val failure = result.exceptionOrNull()
            val outcome = when (failure) {
                null -> OnlineSessionAttemptOutcome.VERIFIED_RECEIPT
                is WorkspaceException -> if (failure.outcomeUnknown) OnlineSessionAttemptOutcome.UNKNOWN else OnlineSessionAttemptOutcome.NO_EFFECT_THIS_ATTEMPT
                is com.yichen.android.workspace.server.ServerMemberException ->
                    if (failure.outcomeUnknown) OnlineSessionAttemptOutcome.UNKNOWN else OnlineSessionAttemptOutcome.NO_EFFECT_THIS_ATTEMPT
                else -> OnlineSessionAttemptOutcome.UNKNOWN
            }
            if (attempt.resolves(pending(current), outcome)) journal.edit().remove(key).commit()
            if (scope != current || !active()) return@mutate
            // A verified write remains authoritative even if the subsequent directory read fails.
            result.getOrNull()?.let {
                reads.invalidate()
                directory.applyReceipt(it)
            }
            if (version != requested) { render(); changed(); return@mutate }
            loading = false
            if (failure != null) {
                error = if (pending(current) != null) "提交结果待确认" else sessionNotice(failure)
                render(); changed()
            } else refresh()
        }
    }
    private fun render() {
        view.removeAllViews()
        val current = scope ?: return
        val retry = pending(current)?.mutation
        val rows = directory.rows
        error?.let { view.addView(label(it, 13, Palette.error)) }
        if (retry != null && !loading) view.addView(action("按原操作号核对并补交") { submit(retry) })
        if (loading && rows.isEmpty()) view.addView(label("正在加载", 14, Palette.muted))
        if (!loading && rows.isEmpty() && error == null) view.addView(label(if (next == null) "暂无会话" else "此页没有该目标的会话", 14, Palette.muted))
        val time = DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT)
        rows.forEach { session ->
            view.addView(onlineDirectoryRow(context, profile, R.drawable.ic_ui_message, session.title,
                time.format(Date(session.updated)),
                if (session.rename || session.close) ({ anchor: View -> showMenu(anchor, session) }) else null) {
                if (active() && !loading && session in directory.rows) select(session)
            })
        }
        if (next != null && !loading) view.addView(action("更多会话") { load(next) })
        if (error != null && retry == null && !loading) view.addView(action("重新加载") { refresh() })
    }
    private fun action(value: String, click: () -> Unit) = label(value, 14, Palette.accent).apply {
        minimumHeight = dp(48); gravity = Gravity.CENTER_VERTICAL; isFocusable = true
        setOnClickListener { click() }
    }
    private fun label(value: String, size: Int, color: Int) = TextView(context).apply {
        text = value; textSize = profile.font(size); setTextColor(color); setPadding(dp(12), dp(8), dp(12), dp(8))
    }
    private fun column() = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
    private fun dp(value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
}

internal fun onlineDirectoryRow(context: Context, profile: UiDisplayProfile, glyph: Int, name: String, detail: String,
    menu: ((View) -> Unit)? = null, choose: () -> Unit): View {
    val row = ConversationDirectory(context, profile).item(name, glyph, detail, action = choose)
    if (menu == null) return row
    val touch = (profile.touchTarget * context.resources.displayMetrics.density + .5f).toInt()
    return LinearLayout(context).apply {
        gravity = Gravity.CENTER_VERTICAL
        addView(row, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        addView(ChatChrome.icon(context, profile, R.drawable.ic_ui_more_vertical, "会话操作：$name").apply {
            setOnClickListener { menu(it) }
        }, LinearLayout.LayoutParams(touch, touch))
    }
}

private fun sessionErrorCode(failure: Throwable) = when (failure) {
    is WorkspaceException -> failure.code
    is com.yichen.android.workspace.server.ServerMemberException -> failure.code
    else -> ""
}

private fun sessionNotice(failure: Throwable): String {
    val code = sessionErrorCode(failure)
    return when {
        code.endsWith("unsupported_operation") || code.endsWith("operation_unsupported") || code == "workspace.incompatible" ->
            "对端不支持北辰私聊"
        code.endsWith("session_revision_conflict") -> "会话已更新，请重新加载"
        code.endsWith("mutation_conflict") || code.endsWith("idempotency_conflict") -> "提交与既有记录冲突"
        code.endsWith("session_closed") -> "会话已关闭"
        code.endsWith("target_offline") -> "目标北辰未接收新消息，仍可查看已有会话"
        code.endsWith("not_found") -> "会话或目标不存在"
        code.endsWith("forbidden") || code.endsWith("denied") -> "无权操作此会话"
        code.endsWith("invalid_request") -> "会话请求无效"
        else -> "无法读取来源会话"
    }
}
