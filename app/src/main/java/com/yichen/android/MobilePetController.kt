package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.provider.DocumentsContract
import android.provider.Settings
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.Switch
import android.widget.TextView
import java.io.InputStream
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** SAF temporarily backgrounds the app; only route departure, release or the original identity fence cancels a ticket. */
internal class MobilePetController(private val activity: Activity,
    private val binding: () -> MobilePetBinding?, private val settingsVisible: () -> Boolean,
    private val legacyEnabled: () -> Boolean, private val onChanged: () -> Unit = {},
    private val runtime: MobilePetRuntime? = null) {
    private class Pending(val scope: MobilePetBinding, val library: MobilePetLibrary, val before: PetLibrary.Snapshot) {
        val cancelled = AtomicBoolean()
        val cancellation = CancellationSignal()
        val source = AtomicReference<InputStream?>()
        @Volatile var prepared: PetLibrary.Prepared? = null
        var received = false
    }
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor { Thread(it, "yichen-pet-import").apply { isDaemon = true } }
    @Volatile private var pending: Pending? = null
    private var closed = false
    private var chat: MobilePetView? = null
    private var preview: MobilePetView? = null
    private var profile = UiDisplayProfile.resolve(100)
    private var enabledSwitch: Switch? = null
    private var selector: Spinner? = null
    private var modeSelector: Spinner? = null
    private var powerSelector: Spinner? = null
    private var permissionButton: Button? = null
    private var status: TextView? = null
    private var description: TextView? = null
    private var addButton: Button? = null
    private var removeButton: Button? = null
    private var choices = listOf<String>()
    private var rowsKey: List<Any?>? = null
    private var updating = false
    private var notice: Int? = null
    private var dialog: AlertDialog? = null
    private var lastScope: List<Any?>? = null
    private var lastEnabled = false
    private var displayState: PetDisplayPreferences.Snapshot? = null
    private var appForeground = false
    private var chatVisible = false
    private var previewVisible = false
    private var visibilityReported = false

    fun attachChat(view: MobilePetView) {
        chat?.setOnDoubleTapListener(null)
        chat?.setOnHoldListener(null)
        chat = view
        view.setOnDoubleTapListener {
            if (!closed && chat === view && inAppEnabled() && binding()?.current?.invoke() == true)
                QuickConversationService.toggle(activity)
        }
        view.setOnHoldListener {
            if (!closed && chat === view && chatVisible && inAppEnabled()) setQuickEnabled(false)
        }
        refresh()
    }
    fun summon() {
        if (!setQuickEnabled(true)) return
        if (displayState?.mode?.outside == true && !Settings.canDrawOverlays(activity))
            toast(R.string.ui_pet_overlay_required)
        else if (displayState?.mode == MobilePetDisplayMode.OUTSIDE_APP)
            toast(R.string.ui_pet_outside_summoned)
    }

    private fun setQuickEnabled(enabled: Boolean): Boolean {
        if (closed || pending != null) return false
        val success = runtime?.setQuickEnabled(enabled) == true
        refresh()
        onChanged()
        if (!success) toast(R.string.ui_pet_library_changed)
        return success
    }

    private fun toast(resource: Int) {
        android.widget.Toast.makeText(activity, resource, android.widget.Toast.LENGTH_SHORT).show()
    }

    fun attachPreview(view: MobilePetView) { preview = view; refresh() }
    fun enabled(): Boolean = lastEnabled
    fun inAppEnabled() = lastEnabled && displayState?.mode?.inApp == true

    fun setVisibility(appForeground: Boolean, chatVisible: Boolean, previewVisible: Boolean) {
        visibilityReported = true
        this.appForeground = appForeground; this.chatVisible = chatVisible; this.previewVisible = previewVisible
        applyVisibility()
    }

    private fun applyVisibility() {
        val mode = displayState?.mode ?: MobilePetDisplayMode.IN_APP
        val usable = lastEnabled && displayState != null
        chat?.setPresentationEnabled(usable && mode.inApp)
        preview?.setPresentationEnabled(usable)
        if (visibilityReported) {
            chat?.setForegroundVisible(MobilePetVisibilityPolicy.inApp(usable, mode, appForeground, chatVisible))
            preview?.setForegroundVisible(usable && appForeground && previewVisible)
        }
    }

    fun addSettings(contents: LinearLayout, profile: UiDisplayProfile) {
        this.profile = profile
        enabledSwitch = Switch(activity).apply {
            tag = "pet:enabled"; setText(R.string.ui_pet_library_enable)
            SettingsLayout.text(this, profile)
            minimumHeight = dp(profile.touchTarget)
            setOnCheckedChangeListener { _, checked -> if (!updating) mutate { store, before, current ->
                store.setEnabled(before, checked, current)
            } }
        }.also { contents.addView(it, fill()) }
        contents.addView(label(R.string.ui_pet_display_mode))
        modeSelector = displayChoice("pet:display_mode", listOf(R.string.ui_pet_display_in_app,
            R.string.ui_pet_display_outside_app, R.string.ui_pet_display_both)) { index ->
            MobilePetDisplayMode.entries.getOrNull(index)?.let { value -> mutateDisplay { before -> before.copy(mode = value) } }
        }.also { contents.addView(it, fill()) }
        contents.addView(label(R.string.ui_pet_power_mode))
        powerSelector = displayChoice("pet:power_mode", listOf(R.string.ui_pet_power_performance,
            R.string.ui_pet_power_saver, R.string.ui_pet_power_still)) { index ->
            MobilePetPowerMode.entries.getOrNull(index)?.let { value -> mutateDisplay { before -> before.copy(power = value) } }
        }.also { contents.addView(it, fill()) }
        permissionButton = Button(activity).apply {
            tag = "pet:overlay_permission"; setText(R.string.ui_pet_overlay_permission)
            SettingsLayout.command(this, profile, R.drawable.ic_ui_settings)
            setOnClickListener {
                if (closed || binding()?.current?.invoke() != true || !settingsVisible()) return@setOnClickListener
                try { activity.startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:${activity.packageName}"))) }
                catch (_: Exception) { notice = R.string.ui_pet_overlay_unavailable; refresh() }
            }
        }.also { contents.addView(it, fill()) }
        contents.addView(label(R.string.ui_pet_library_selected))
        selector = Spinner(activity).apply {
            tag = "pet:selection"; minimumHeight = dp(profile.touchTarget)
            onItemSelectedListener = object : android.widget.AdapterView.OnItemSelectedListener {
                override fun onNothingSelected(parent: android.widget.AdapterView<*>?) = Unit
                override fun onItemSelected(parent: android.widget.AdapterView<*>?, view: View?, position: Int, id: Long) {
                    if (updating || pending != null) return
                    val selected = choices.getOrNull(position) ?: return
                    mutate { store, before, current ->
                        if (before.selected == selected) before else store.select(before, selected, current)
                    }
                }
            }
        }.also { contents.addView(it, fill()) }
        description = label(R.string.ui_pet_library_idle).also { contents.addView(it) }
        val actions = SettingsActionRow(activity, profile)
        addButton = Button(activity).apply {
            tag = "pet:import"; setText(R.string.ui_pet_library_import)
            SettingsLayout.command(this, profile, R.drawable.ic_ui_layers, UiSemantics.CommandRole.PRIMARY)
            setOnClickListener { select() }
        }.also { actions.addView(it) }
        removeButton = Button(activity).apply {
            tag = "pet:remove"; setText(R.string.ui_pet_library_remove)
            SettingsLayout.command(this, profile, R.drawable.ic_ui_trash, UiSemantics.CommandRole.DANGER)
            setOnClickListener { confirmRemove() }
        }.also { actions.addView(it) }
        contents.addView(actions)
        status = label(R.string.ui_pet_library_idle).also { contents.addView(it) }
        refresh()
    }

    private fun displayChoice(key: String, labels: List<Int>, onSelected: (Int) -> Unit) = Spinner(activity).apply {
        tag = key; minimumHeight = dp(profile.touchTarget)
        adapter = object : ArrayAdapter<String>(activity, android.R.layout.simple_spinner_item, labels.map(activity::getString)) {
            init { setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item) }
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
                SettingsLayout.choiceItem(super.getView(position, convertView, parent), profile)
            override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View =
                SettingsLayout.choiceItem(super.getDropDownView(position, convertView, parent), profile)
        }
        onItemSelectedListener = object : android.widget.AdapterView.OnItemSelectedListener {
            override fun onNothingSelected(parent: android.widget.AdapterView<*>?) = Unit
            override fun onItemSelected(parent: android.widget.AdapterView<*>?, view: View?, position: Int, id: Long) {
                if (!updating) onSelected(position)
            }
        }
    }

    private fun mutateDisplay(change: (PetDisplayPreferences.Snapshot) -> PetDisplayPreferences.Snapshot) {
        val scope = binding() ?: return
        if (closed || !lastEnabled || pending != null || !settingsVisible()) { refresh(); return }
        try {
            val store = MobilePetDisplayPreferences(activity, scope).preferences
            val before = store.snapshot()
            val next = change(before)
            if (store.save(before, next.mode, next.power, scope.current) != before) notice = null
        } catch (_: Exception) { notice = R.string.ui_pet_display_unavailable }
        runtime?.refresh(force = true); refresh(); onChanged()
    }

    private fun label(resource: Int) = TextView(activity).apply {
        setText(resource); SettingsLayout.text(this, profile); setTextColor(Palette.ink)
        setPadding(0, dp(profile.spacing(8)), 0, dp(profile.spacing(8)))
    }

    private fun mutate(operation: (PetLibrary, PetLibrary.Snapshot, () -> Boolean) -> PetLibrary.Snapshot) {
        val scope = binding() ?: return
        if (closed || pending != null || !settingsVisible()) { refresh(); return }
        try {
            val store = MobilePetLibrary(activity, scope, legacyEnabled).library
            val before = store.snapshot()
            if (operation(store, before, scope.current) != before) notice = null
        } catch (_: Exception) { notice = R.string.ui_pet_library_changed }
        runtime?.refresh(force = true); refresh(); onChanged()
    }

    private fun select() {
        val scope = binding() ?: return
        if (closed || pending != null || !settingsVisible()) return
        val store = try { MobilePetLibrary(activity, scope, legacyEnabled) } catch (_: Exception) { fail(); return }
        val before = try { store.library.snapshot() } catch (_: Exception) { fail(); return }
        val request = Pending(scope, store, before)
        pending = request; notice = null; refresh()
        try {
            activity.startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = "application/zip"
                putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("application/zip", "application/x-zip-compressed", "application/octet-stream"))
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, false)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }, REQUEST_CODE)
        } catch (_: Exception) { complete(request, R.string.ui_pet_library_picker_unavailable) }
    }

    fun result(resultCode: Int, data: Intent?) {
        val request = pending ?: return
        if (!bound(request) || !settingsVisible()) { cancelPending(); return }
        if (request.received) return
        if (resultCode != Activity.RESULT_OK) { complete(request, null); return }
        val uri = data?.data
        if (uri == null || uri.scheme != "content" || uri.authority.isNullOrBlank() ||
            (data.clipData?.itemCount ?: 0) > 1 || DocumentsContract.isTreeUri(uri)) {
            complete(request, R.string.ui_pet_library_invalid); return
        }
        request.received = true
        worker.execute {
            var copied: PetLibrary.Prepared? = null
            try {
                val current = { !request.cancelled.get() && request.scope.current() }
                check(current()) { "mobile.pet.scope_changed" }
                val mime = activity.contentResolver.getType(uri)
                require(mime == null || mime in setOf("application/zip", "application/x-zip-compressed", "application/octet-stream")) {
                    "mobile.pet.archive_invalid"
                }
                activity.contentResolver.openAssetFileDescriptor(uri, "r", request.cancellation)?.use { descriptor ->
                    require(descriptor.length == -1L || descriptor.length in 1..MobilePetPackage.MAX_ARCHIVE_BYTES)
                    descriptor.createInputStream().use { input ->
                        request.source.set(input)
                        copied = request.library.library.prepare(input, current)
                    }
                } ?: error("mobile.pet.copy_failed")
                val prepared = requireNotNull(copied)
                request.library.verifyDecoded(prepared, current)
                check(current()) { "mobile.pet.scope_changed" }
                request.prepared = prepared
                main.post {
                    if (!bound(request) || !settingsVisible()) {
                        request.library.library.discard(prepared); cancelPending()
                    } else if (request.before.entries.any { it.id == prepared.material.manifest.id }) confirmReplacement(request)
                    else publish(request, false)
                }
            } catch (error: Exception) {
                copied?.let { runCatching { request.library.library.discard(it) } }
                main.post { complete(request, errorResource(error.message)) }
            } finally { request.source.set(null) }
        }
    }

    private fun confirmReplacement(request: Pending) {
        val value = request.prepared ?: return
        showDialog(AlertDialog.Builder(activity).setTitle(R.string.ui_pet_library_replace_title)
            .setMessage(activity.getString(R.string.ui_pet_library_replace_message, value.material.manifest.displayName))
            .setPositiveButton(R.string.ui_pet_library_replace) { _, _ -> if (bound(request) && settingsVisible()) publish(request, true) else cancelPending() }
            .setNegativeButton(android.R.string.cancel) { _, _ -> cancelPending(); refresh() }
            .setOnCancelListener { cancelPending(); refresh() }.create())
    }

    private fun publish(request: Pending, replace: Boolean) {
        val value = request.prepared ?: return
        if (!bound(request) || !settingsVisible()) { cancelPending(); return }
        try {
            request.library.library.publish(request.before, value, replace) { !request.cancelled.get() && request.scope.current() }
            request.prepared = null
            complete(request, if (replace) R.string.ui_pet_library_replaced else R.string.ui_pet_library_added)
            runtime?.refresh(force = true)
            onChanged()
        } catch (error: Exception) { complete(request, errorResource(error.message)) }
    }

    private fun confirmRemove() {
        val scope = binding() ?: return
        if (closed || pending != null || !settingsVisible()) return
        val store = try { MobilePetLibrary(activity, scope, legacyEnabled).library } catch (_: Exception) { fail(); return }
        val before = try { store.snapshot() } catch (_: Exception) { fail(); return }
        val entry = before.entries.singleOrNull { it.id == before.selected } ?: return
        showDialog(AlertDialog.Builder(activity).setTitle(R.string.ui_pet_library_remove)
            .setMessage(activity.getString(R.string.ui_pet_library_remove_message, entry.name))
            .setPositiveButton(R.string.ui_pet_library_remove) { _, _ ->
                if (!scope.matches(binding()) || !settingsVisible()) return@setPositiveButton
                try { store.remove(before, entry.id, scope.current); notice = null }
                catch (_: Exception) { notice = R.string.ui_pet_library_changed }
                runtime?.refresh(force = true); refresh(); onChanged()
            }.setNegativeButton(android.R.string.cancel, null).create())
    }

    private fun showDialog(value: AlertDialog) {
        dialog?.dismiss(); dialog = value
        value.setOnDismissListener { if (dialog === value) dialog = null }
        value.show(); SettingsLayout.dialog(value, profile, UiSemantics.CommandRole.DANGER)
    }

    private fun bound(request: Pending) = !closed && pending === request && !request.cancelled.get() && request.scope.matches(binding())
    private fun complete(request: Pending, resource: Int?) {
        if (!bound(request)) return
        request.prepared?.let { runCatching { request.library.library.discard(it) } }
        request.prepared = null; pending = null; notice = resource; refresh()
    }

    fun refresh() {
        if (closed) return
        val scope = binding()
        val scopeKey = listOf(scope?.root, scope?.session, scope?.generation)
        if (lastScope != scopeKey) {
            cancelPending(); notice = null; rowsKey = null; lastScope = scopeKey
            chat?.setSource(null); preview?.setSource(null)
        }
        if (pending?.let { !it.scope.matches(scope) || !settingsVisible() } == true) cancelPending()
        val store = try { scope?.let { MobilePetLibrary(activity, it, legacyEnabled).library } } catch (_: Exception) { null }
        val snapshot = try { store?.snapshot() } catch (_: Exception) { null }
        displayState = try { scope?.let { MobilePetDisplayPreferences(activity, it).preferences.snapshot() } } catch (_: Exception) { null }
        val source = try { if (snapshot != null && scope != null) store?.selectedSource(snapshot, scope) else null } catch (_: Exception) { null }
        lastEnabled = snapshot?.enabled == true && source != null
        chat?.setSource(source); preview?.setSource(source)
        val power = displayState?.power ?: MobilePetPowerMode.PERFORMANCE
        chat?.setPowerMode(power); preview?.setPowerMode(power)
        runtime?.setDisplayProfile(profile)
        applyVisibility()
        updating = true
        try {
            enabledSwitch?.isChecked = lastEnabled
            enabledSwitch?.isEnabled = snapshot != null && pending == null
            modeSelector?.setSelection(displayState?.mode?.ordinal ?: 0, false)
            powerSelector?.setSelection(displayState?.power?.ordinal ?: 0, false)
            modeSelector?.isEnabled = lastEnabled && displayState != null && pending == null
            powerSelector?.isEnabled = lastEnabled && displayState != null && pending == null
            val overlayRequired = lastEnabled && displayState?.mode?.outside == true && !Settings.canDrawOverlays(activity)
            permissionButton?.visibility = if (overlayRequired) View.VISIBLE else View.GONE
            val nextKey = listOf(scopeKey, snapshot?.entries?.map { listOf(it.id, it.name, it.materialId) })
            val target = selector
            if (target != null && (nextKey != rowsKey || target.adapter == null)) {
                rowsKey = nextKey
                choices = listOf(PetLibrary.BUILTIN_ID) + snapshot?.entries.orEmpty().map { it.id }
                val labels = listOf(activity.getString(R.string.ui_pet_library_builtin)) + snapshot?.entries.orEmpty().map { it.name }
                target.adapter = object : ArrayAdapter<String>(activity, android.R.layout.simple_spinner_item, labels) {
                    init { setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item) }
                    override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
                        SettingsLayout.choiceItem(super.getView(position, convertView, parent), profile)
                    override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View =
                        SettingsLayout.choiceItem(super.getDropDownView(position, convertView, parent), profile)
                }
            }
            selector?.setSelection(choices.indexOf(snapshot?.selected).coerceAtLeast(0), false)
            selector?.isEnabled = snapshot != null && pending == null
            addButton?.isEnabled = snapshot != null && pending == null
            removeButton?.isEnabled = snapshot?.selected != null && snapshot.selected != PetLibrary.BUILTIN_ID && pending == null
            val selectedDescription = snapshot?.entries?.singleOrNull { it.id == snapshot.selected }?.description
            description?.text = selectedDescription.orEmpty()
            description?.visibility = if (selectedDescription == null) View.GONE else View.VISIBLE
            status?.setText(notice ?: when {
                scope == null -> R.string.ui_pet_library_locked
                snapshot == null || source == null -> R.string.ui_pet_library_unavailable
                displayState == null -> R.string.ui_pet_display_unavailable
                pending != null -> R.string.ui_pet_library_importing
                overlayRequired -> R.string.ui_pet_overlay_required
                else -> R.string.ui_pet_library_idle
            })
        } finally { updating = false }
    }

    fun cancelPending() {
        dialog?.dismiss(); dialog = null
        val request = pending ?: return
        request.cancelled.set(true); request.cancellation.cancel()
        runCatching { request.source.getAndSet(null)?.close() }
        pending = null
        request.prepared?.let { runCatching { request.library.library.discard(it) } }
        request.prepared = null
    }

    fun release() {
        closed = true; cancelPending(); worker.shutdown()
        chat?.setOnDoubleTapListener(null)
        chat?.setOnHoldListener(null)
        chat?.setSource(null); preview?.setSource(null)
        chat = null; preview = null; enabledSwitch = null; selector = null; status = null; description = null
        addButton = null; removeButton = null
        modeSelector = null; powerSelector = null; permissionButton = null
    }

    private fun fail() { notice = R.string.ui_pet_library_unavailable; refresh() }
    private fun errorResource(code: String?) = when (code) {
        "mobile.pet.scope_changed", "mobile.attachments.scope_changed", "mobile.pet.changed" -> R.string.ui_pet_library_changed
        "mobile.attachments.file_limit", "mobile.pet.space_unavailable", "mobile.pet.catalog_limit" -> R.string.ui_pet_library_too_large
        "mobile.pet.atlas_incomplete" -> R.string.ui_pet_library_incomplete
        else -> R.string.ui_pet_library_invalid
    }
    private fun fill() = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
    private fun dp(value: Int) = (value * activity.resources.displayMetrics.density + .5f).toInt()
    companion object { const val REQUEST_CODE = 816 }
}
