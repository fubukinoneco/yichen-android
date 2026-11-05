package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.graphics.Typeface
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.provider.DocumentsContract
import android.provider.OpenableColumns
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.TextView
import java.io.InputStream
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.CancellationException
import java.util.concurrent.CompletableFuture
import java.util.concurrent.Future
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Local pixel selection is independent of the desktop-pet library and every remote projection. */
internal class MobilePixelAppearanceController(private val activity: Activity,
    private val appearance: MobilePixelAppearanceOwner, private val settingsVisible: () -> Boolean,
    private val onChanged: () -> Unit = {}) {
    private data class Loaded(val scope: MobilePixelBinding, val store: MobilePixelAppearanceStore,
        val snapshot: PixelAppearanceLibrary.Snapshot, val source: MobilePixelSource)
    private class Pending(val loaded: Loaded) {
        val cancelled = AtomicBoolean()
        val cancellation = CancellationSignal()
        val source = AtomicReference<InputStream?>()
        val replacement = CompletableFuture<Boolean>()
        var received = false
    }

    private val main = Handler(Looper.getMainLooper())
    private val binding = appearance::binding
    private val worker = ThreadPoolExecutor(1, 1, 0L, TimeUnit.MILLISECONDS, ArrayBlockingQueue(2),
        { task -> Thread(task, "yichen-pixel-import").apply { isDaemon = true } })
    @Volatile private var closed = false
    @Volatile private var pending: Pending? = null
    private var profile = UiDisplayProfile.resolve(100)
    private var loaded: Loaded? = null
    private var loading = false
    private var dirty = true
    private var loadGeneration = 0L
    private var loadTask: Future<*>? = null
    private var pickerOutstanding = false
    private var lastScope: List<Any?>? = null
    private var foreground = false
    private var visible = false
    private var updating = false
    private var notice: Int? = null
    private var previewAvailable: Boolean? = null
    private var renderedSourceKey: String? = null
    private var preview: MobilePixelAppearanceView? = null
    private var name: TextView? = null
    private var selectedState: TextView? = null
    private var status: TextView? = null
    private var selector: Spinner? = null
    private var actionSelector: Spinner? = null
    private var directionSelector: Spinner? = null
    private var actionField: View? = null
    private var directionField: View? = null
    private var importButton: Button? = null
    private var restoreButton: Button? = null
    private var dialog: AlertDialog? = null
    private var choices = emptyList<String>()
    private var actions = listOf("idle")
    private var directions = listOf("down")
    private var action = "idle"
    private var direction = "down"
    private var rowsKey: List<Any?>? = null

    fun addSettings(parent: LinearLayout, profile: UiDisplayProfile) {
        this.profile = profile
        preview?.release()
        if (loaded == null && !loading) dirty = true
        parent.addView(label(R.string.ui_pixel_appearance_title, 16).apply {
            setTypeface(typeface, Typeface.BOLD)
            setPadding(0, dp(profile.spacing(16)), 0, dp(profile.spacing(8)))
        })
        val identity = object : LinearLayout(activity) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                val width = View.MeasureSpec.getSize(widthMeasureSpec)
                val stacked = width < dp(280) || resources.configuration.fontScale > 1.5f
                val nextOrientation = if (stacked) VERTICAL else HORIZONTAL
                if (orientation != nextOrientation) orientation = nextOrientation
                getChildAt(1)?.let { details ->
                    val params = details.layoutParams as LinearLayout.LayoutParams
                    val nextWidth = if (stacked) ViewGroup.LayoutParams.MATCH_PARENT else 0
                    val nextWeight = if (stacked) 0f else 1f
                    val nextMargin = if (stacked) 0 else dp(profile.spacing(12))
                    if (params.width != nextWidth || params.height != ViewGroup.LayoutParams.WRAP_CONTENT ||
                        params.weight != nextWeight || params.marginStart != nextMargin) {
                        params.width = nextWidth; params.height = ViewGroup.LayoutParams.WRAP_CONTENT
                        params.weight = nextWeight; params.marginStart = nextMargin
                        details.layoutParams = params
                    }
                }
                super.onMeasure(widthMeasureSpec, heightMeasureSpec)
            }
        }.apply { gravity = Gravity.CENTER_VERTICAL; tag = "pixel-appearance:identity" }
        preview = MobilePixelAppearanceView(activity).apply {
            tag = "pixel-appearance:preview"
            onLoadState = { available -> previewAvailable = available; renderStatus() }
        }.also { identity.addView(it, LinearLayout.LayoutParams(dp(144), dp(144))) }
        val details = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        name = label(null, 18).apply { setTypeface(typeface, Typeface.BOLD); tag = "pixel-appearance:name" }
            .also { details.addView(it, fill()) }
        selectedState = label(R.string.ui_pixel_appearance_selected, 13).apply {
            tag = "pixel-appearance:selected"; setTextColor(Palette.accent)
            val icon = activity.getDrawable(R.drawable.ic_ui_check)?.mutate()?.apply {
                setTint(Palette.accent); val edge = dp(profile.toolbarGlyph); setBounds(0, 0, edge, edge)
            }
            setCompoundDrawablesRelative(icon, null, null, null)
            compoundDrawablePadding = dp(profile.spacing(4))
        }.also { details.addView(it, fill()) }
        identity.addView(details, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        parent.addView(identity, fill())
        val selectionLabel = label(R.string.ui_pixel_appearance_choose)
        parent.addView(selectionLabel)
        selector = choice("pixel-appearance:selection") { index ->
            choices.getOrNull(index)?.let { id -> if (id != loaded?.snapshot?.selected) mutate { state, current ->
                state.store.library.select(state.snapshot, id, current)
            } }
        }.also { selectionLabel.labelFor = it.id; parent.addView(it, fill()) }
        val commands = SettingsActionRow(activity, profile)
        importButton = Button(activity).apply {
            tag = "pixel-appearance:import"; setText(R.string.ui_pixel_appearance_import)
            SettingsLayout.command(this, profile, R.drawable.ic_ui_layers, UiSemantics.CommandRole.PRIMARY)
            setOnClickListener { selectFile() }
        }.also { commands.addView(it) }
        restoreButton = Button(activity).apply {
            tag = "pixel-appearance:restore"; setText(R.string.ui_pixel_appearance_restore)
            SettingsLayout.command(this, profile, R.drawable.ic_ui_refresh, UiSemantics.CommandRole.SECONDARY)
            setOnClickListener { mutate { state, current -> state.store.library.reset(state.snapshot, current) } }
        }.also { commands.addView(it) }
        parent.addView(commands)
        val poses = SettingsActionRow(activity, profile)
        actionSelector = choice("pixel-appearance:action") { index ->
            actions.getOrNull(index)?.let { action = it; renderPose() }
        }
        directionSelector = choice("pixel-appearance:direction") { index ->
            directions.getOrNull(index)?.let { direction = it; preview?.setPose(action, direction) }
        }
        actionField = field(R.string.ui_pixel_appearance_action, requireNotNull(actionSelector)).also { poses.addView(it) }
        directionField = field(R.string.ui_pixel_appearance_direction, requireNotNull(directionSelector)).also { poses.addView(it) }
        parent.addView(poses)
        status = label(null, 13).apply { tag = "pixel-appearance:status" }.also { parent.addView(it, fill()) }
        rowsKey = null
        refresh()
    }

    fun setVisibility(foreground: Boolean, visible: Boolean) {
        this.foreground = foreground; this.visible = visible
        if (!visible) {
            cancelPending(); cancelLoad(); dirty = true
            loaded = null; preview?.setSource(null)
        }
        preview?.setForegroundVisible(foreground && visible)
        if (visible) refresh()
    }

    fun refresh() {
        if (closed) return
        val scope = binding()
        val scopeKey = listOf(scope?.root, scope?.session, scope?.generation)
        if (lastScope != scopeKey || scope?.current?.invoke() != true) {
            cancelPending(); cancelLoad(); dirty = true
            loaded = null; rowsKey = null; notice = null; lastScope = scopeKey
            previewAvailable = null; preview?.setSource(null)
        }
        if (pending?.let { !bound(it) } == true) cancelPending()
        if (loaded?.source?.current?.invoke() == false) { loaded = null; dirty = true }
        if (scope != null && scope.current() && visible && settingsVisible() && dirty && !loading && pending == null) {
            loading = true
            val token = ++loadGeneration
            try {
                loadTask = worker.submit {
                    val result = runCatching {
                        check(scope.current())
                        val selected = appearance.load(scope)
                        check(scope.current())
                        Loaded(scope, selected.store, selected.snapshot, selected.source)
                    }.getOrNull()
                    main.post {
                        if (closed || loadGeneration != token || !scope.matches(binding()) || !settingsVisible()) return@post
                        loaded = result; loading = false; loadTask = null; dirty = false
                        render()
                    }
                }
            } catch (_: java.util.concurrent.RejectedExecutionException) { loading = false; dirty = false }
        }
        render()
    }

    private fun render() {
        val state = loaded
        val usable = state != null && state.scope.matches(binding()) && settingsVisible()
        val source = if (usable) state?.source else null
        if (renderedSourceKey != source?.key) {
            renderedSourceKey = source?.key; previewAvailable = null
            action = "idle"; direction = "down"
        }
        preview?.setSource(source)
        preview?.setForegroundVisible(foreground && visible)
        name?.text = source?.name.orEmpty()
        selectedState?.visibility = if (source != null) View.VISIBLE else View.GONE
        name?.isSelected = source != null
        updating = true
        try {
            val nextKey = listOf(lastScope, state?.snapshot?.entries?.map { listOf(it.id, it.materialId, it.name) })
            val target = selector
            if (target != null && (nextKey != rowsKey || target.adapter == null)) {
                rowsKey = nextKey
                choices = listOf(PixelAppearanceLibrary.BUILTIN_ID) + state?.snapshot?.entries.orEmpty().map { it.id }
                target.adapter = adapter(listOf(activity.getString(R.string.ui_pixel_appearance_builtin)) +
                    state?.snapshot?.entries.orEmpty().map { it.name })
            }
            selector?.setSelection(choices.indexOf(state?.snapshot?.selected).coerceAtLeast(0), false)
            selector?.isEnabled = usable && pending == null && !loading
            importButton?.isEnabled = usable && pending == null && !loading && !pickerOutstanding
            restoreButton?.isEnabled = usable && pending == null && !loading && state?.snapshot?.selected != PixelAppearanceLibrary.BUILTIN_ID
            val character = source?.character
            val nextActions = listOf("idle") + MobilePixelCharacter.ACTIONS.filter { it != "idle" && character?.animations?.containsKey(it) == true }
            if (action !in nextActions) action = "idle"
            if (actions != nextActions || actionSelector?.adapter == null) {
                actions = nextActions; actionSelector?.adapter = adapter(actions.map { activity.getString(actionLabel(it)) })
            }
            actionSelector?.setSelection(actions.indexOf(action), false)
            actionField?.visibility = if (usable && actions.size > 1) View.VISIBLE else View.GONE
        } finally { updating = false }
        renderPose()
        renderStatus()
    }

    private fun renderPose() {
        val character = loaded?.source?.character
        val clip = character?.animations?.get(action)
        val nextDirections = MobilePixelCharacter.DIRECTIONS.filter { it == "down" ||
            character?.directionImages?.containsKey(it) == true || clip?.directions?.get(it)?.isNotEmpty() == true }
        if (direction !in nextDirections) direction = "down"
        updating = true
        try {
            if (directions != nextDirections || directionSelector?.adapter == null) {
                directions = nextDirections
                directionSelector?.adapter = adapter(directions.map { activity.getString(directionLabel(it)) })
            }
            directionSelector?.setSelection(directions.indexOf(direction).coerceAtLeast(0), false)
            directionField?.visibility = if (loaded != null && directions.size > 1) View.VISIBLE else View.GONE
        } finally { updating = false }
        preview?.setPose(action, direction)
    }

    private fun renderStatus() {
        val message = notice ?: when {
            binding()?.current?.invoke() != true -> R.string.ui_pixel_appearance_locked
            pending != null -> R.string.ui_pixel_appearance_importing
            loading -> R.string.ui_pixel_appearance_loading
            loaded == null || previewAvailable == false -> R.string.ui_pixel_appearance_unavailable
            foreground && visible && previewAvailable == null -> R.string.ui_pixel_appearance_loading
            else -> null
        }
        status?.visibility = if (message == null) View.GONE else View.VISIBLE
        message?.let { status?.setText(it) }
    }

    private fun selectFile() {
        val state = loaded ?: return
        if (closed || pending != null || pickerOutstanding || !state.scope.matches(binding()) || !settingsVisible()) return
        val request = Pending(state)
        pending = request; pickerOutstanding = true; notice = null; render()
        try {
            activity.startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = "*/*"
                putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("image/png", "application/json", "text/json", "text/plain", "application/octet-stream"))
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, false)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }, REQUEST_CODE)
        } catch (_: Exception) { pickerOutstanding = false; complete(request, R.string.ui_pixel_appearance_picker_unavailable) }
    }

    fun result(resultCode: Int, data: Intent?) {
        if (!pickerOutstanding) return
        pickerOutstanding = false
        val request = pending ?: run { render(); return }
        if (!bound(request)) { cancelPending(); return }
        if (request.received) return
        if (resultCode != Activity.RESULT_OK) { complete(request, null); return }
        val uri = data?.data
        val clip = data?.clipData
        if (uri == null || uri.scheme != "content" || uri.authority.isNullOrBlank() || DocumentsContract.isTreeUri(uri) ||
            (clip?.itemCount ?: 0) > 1 || clip?.let { it.itemCount == 1 && it.getItemAt(0).uri != uri } == true) {
            complete(request, R.string.ui_pixel_appearance_invalid); return
        }
        request.received = true
        try {
            worker.execute {
                var prepared: PixelAppearanceLibrary.Prepared? = null
                try {
                    val current = { !closed && !request.cancelled.get() && request.loaded.scope.current() }
                    check(current()) { "mobile.pixel.scope_changed" }
                    val resolver = activity.contentResolver
                    val mime = resolver.getType(uri)
                    require(mime == null || mime in setOf("image/png", "application/json", "text/json", "text/plain", "application/octet-stream"))
                    val displayName = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null,
                        request.cancellation)?.use { cursor ->
                        if (cursor.moveToFirst()) cursor.getString(0)?.take(256) else null
                    }.orEmpty()
                    resolver.openAssetFileDescriptor(uri, "r", request.cancellation)?.use { descriptor ->
                        require(descriptor.length == -1L || descriptor.length in 1..MobilePixelCharacter.MAX_PACKAGE_BYTES.toLong())
                        descriptor.createInputStream().use { input ->
                            request.source.set(input)
                            prepared = request.loaded.store.library.prepare(input, displayName, current)
                        }
                    } ?: error("mobile.pixel.copy_failed")
                    request.source.set(null)
                    val value = requireNotNull(prepared)
                    check(current()) { "mobile.pixel.scope_changed" }
                    val duplicate = request.loaded.snapshot.entries.any { it.id == value.material.character.id }
                    if (duplicate) {
                        main.post {
                            if (!bound(request)) { if (pending === request) cancelPending() }
                            else confirmReplacement(request, value.material.character.name)
                        }
                    } else request.replacement.complete(false)
                    val replace = request.replacement.get()
                    check(current()) { "mobile.pixel.scope_changed" }
                    val committed = request.loaded.store.library.publish(request.loaded.snapshot, value, replace, current)
                    prepared = null
                    main.post {
                        complete(request, when {
                            committed.cleanupPending -> R.string.ui_pixel_appearance_cleanup_pending
                            replace -> R.string.ui_pixel_appearance_replaced
                            else -> R.string.ui_pixel_appearance_added
                        }, true)
                    }
                } catch (error: Exception) {
                    main.post { complete(request, errorResource(error.message)) }
                } finally {
                    request.source.set(null)
                    prepared?.let { runCatching { request.loaded.store.library.discard(it) } }
                }
            }
        } catch (_: java.util.concurrent.RejectedExecutionException) { complete(request, R.string.ui_pixel_appearance_unavailable) }
    }

    private fun confirmReplacement(request: Pending, name: String) {
        val value = AlertDialog.Builder(activity).setTitle(R.string.ui_pixel_appearance_replace_title)
            .setMessage(activity.getString(R.string.ui_pixel_appearance_replace_message, name))
            .setPositiveButton(R.string.ui_pixel_appearance_replace) { _, _ ->
                if (bound(request)) request.replacement.complete(true)
                else if (pending === request) cancelPending()
            }.setNegativeButton(android.R.string.cancel) { _, _ ->
                if (pending === request) { cancelPending(); render() }
            }.setOnCancelListener { if (pending === request) { cancelPending(); render() } }.create()
        dialog?.dismiss(); dialog = value
        value.setOnDismissListener { if (dialog === value) dialog = null }
        value.show(); SettingsLayout.dialog(value, profile, UiSemantics.CommandRole.DANGER)
    }

    private fun mutate(operation: (Loaded, () -> Boolean) -> PixelAppearanceLibrary.Snapshot) {
        val state = loaded ?: return
        if (closed || pending != null || !state.scope.matches(binding()) || !settingsVisible()) return
        val request = Pending(state).apply { received = true }
        pending = request; render()
        try {
            worker.execute {
                try {
                    val current = { !closed && !request.cancelled.get() && state.scope.current() }
                    check(current()) { "mobile.pixel.scope_changed" }
                    operation(state, current)
                    main.post { complete(request, null, true) }
                } catch (error: Exception) { main.post { complete(request, errorResource(error.message)) } }
            }
        } catch (_: java.util.concurrent.RejectedExecutionException) { complete(request, R.string.ui_pixel_appearance_unavailable) }
    }

    private fun bound(request: Pending) = !closed && pending === request && !request.cancelled.get() &&
        request.loaded.scope.matches(binding()) && settingsVisible()

    private fun complete(request: Pending, message: Int?, changed: Boolean = false) {
        if (!bound(request)) return
        pending = null; notice = message
        loaded = null; dirty = true; previewAvailable = null
        refresh()
        if (changed) onChanged()
    }

    fun cancelPending() {
        dialog?.dismiss(); dialog = null
        val request = pending ?: return
        pending = null
        request.cancelled.set(true); request.cancellation.cancel()
        request.replacement.completeExceptionally(CancellationException("mobile.pixel.scope_changed"))
        runCatching { request.source.getAndSet(null)?.close() }
    }

    fun release() {
        closed = true; cancelPending(); cancelLoad()
        worker.shutdown()
        loaded = null; preview?.release(); preview = null
        selector = null; actionSelector = null; directionSelector = null
        name = null; selectedState = null; status = null; importButton = null; restoreButton = null
        actionField = null; directionField = null
    }

    private fun cancelLoad() {
        loadGeneration++; loading = false
        loadTask?.cancel(false); loadTask = null; worker.purge()
    }

    private fun choice(key: String, selected: (Int) -> Unit) = Spinner(activity).apply {
        id = View.generateViewId(); tag = key; minimumHeight = dp(profile.touchTarget)
        onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onNothingSelected(parent: AdapterView<*>?) = Unit
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                if (!updating && pending == null) selected(position)
            }
        }
    }

    private fun adapter(labels: List<String>) = object : ArrayAdapter<String>(activity, android.R.layout.simple_spinner_item, labels) {
        init { setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item) }
        override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
            SettingsLayout.choiceItem(super.getView(position, convertView, parent), profile)
        override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View =
            SettingsLayout.choiceItem(super.getDropDownView(position, convertView, parent), profile)
    }

    private fun field(resource: Int, control: Spinner) = LinearLayout(activity).apply {
        orientation = LinearLayout.VERTICAL
        addView(label(resource, 13).apply { labelFor = control.id })
        addView(control, fill())
        layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
    }

    private fun label(resource: Int?, size: Int = 14) = TextView(activity).apply {
        resource?.let(::setText); SettingsLayout.text(this, profile, size); setTextColor(Palette.ink)
        setPadding(0, dp(profile.spacing(4)), 0, dp(profile.spacing(4)))
    }

    private fun errorResource(code: String?) = when (code) {
        "mobile.pixel.publication_unknown" -> R.string.ui_pixel_appearance_unknown
        "mobile.pixel.scope_changed", "mobile.pixel.changed", "mobile.attachments.scope_changed" -> R.string.ui_pixel_appearance_changed
        "mobile.pixel.package_limit", "mobile.pixel.library_limit", "mobile.pixel.space_unavailable", "mobile.pixel.catalog_limit", "mobile.attachments.file_limit" -> R.string.ui_pixel_appearance_too_large
        else -> R.string.ui_pixel_appearance_invalid
    }
    private fun actionLabel(value: String) = when (value) {
        "walk" -> R.string.ui_pixel_appearance_walk; "sit" -> R.string.ui_pixel_appearance_sit
        "lie" -> R.string.ui_pixel_appearance_lie; "work" -> R.string.ui_pixel_appearance_work
        "work-seated" -> R.string.ui_pixel_appearance_work_seated; "exercise" -> R.string.ui_pixel_appearance_exercise
        else -> R.string.ui_pixel_appearance_idle
    }
    private fun directionLabel(value: String) = when (value) {
        "left" -> R.string.ui_pixel_appearance_left; "up" -> R.string.ui_pixel_appearance_up
        "right" -> R.string.ui_pixel_appearance_right; else -> R.string.ui_pixel_appearance_down
    }
    private fun fill() = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
    private fun dp(value: Int) = (value * activity.resources.displayMetrics.density + .5f).toInt()
    companion object { const val REQUEST_CODE = 819 }
}
