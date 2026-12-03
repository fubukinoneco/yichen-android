package com.yichen.android

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import android.util.AtomicFile
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

internal data class ChatBackgroundBinding(val root: File, val session: String,
    val generation: Long, val current: () -> Boolean) {
    fun matches(other: ChatBackgroundBinding?) = other != null && root == other.root &&
        session == other.session && generation == other.generation && current()
}

/** Immutable image files and an atomic versioned head live in the original identity's workspace. */
internal class ChatBackgroundStore(context: Context, workspace: File) {
    data class Snapshot(val revision: Long = 0, val image: String? = null, val transparency: Int = 70)
    private val root = workspace.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory &&
            it.toPath().startsWith(context.filesDir.canonicalFile.toPath()) &&
            it != context.filesDir.canonicalFile)
    }
    private val directory = checked(File(root, "native_preferences/chat_background"))
    private val head = AtomicFile(checked(File(directory, "head.json")))

    private fun checked(file: File): File = file.absoluteFile.also {
        require(it == it.canonicalFile && it.toPath().startsWith(root.toPath()))
    }

    fun snapshot(): Snapshot = synchronized(lock) {
        checked(directory); checked(head.baseFile)
        val backupHead = checked(File(directory, "head.json.bak"))
        val pendingHead = checked(File(directory, "head.json.new"))
        check(!pendingHead.exists() && !backupHead.exists()) { "mobile.chat.background_publication_unknown" }
        if (!head.baseFile.exists()) return@synchronized Snapshot()
        try {
            val bytes = head.openRead().use { it.readNBytes(4097) }
            require(bytes.isNotEmpty() && bytes.size <= 4096)
            val json = TtsVoicePackage.strictJson(bytes)
            require(json.keys().asSequence().toSet() == setOf("schema_version", "revision", "image", "transparency"))
            require(json.opt("schema_version") == 1 &&
                (json.opt("revision") is Long || json.opt("revision") is Int))
            val revision = json.getLong("revision")
            val transparency = json.getInt("transparency")
            require(revision in 1 until Long.MAX_VALUE && json.opt("transparency") is Int && transparency in 0..100)
            val image = if (json.isNull("image")) null else json.getString("image")
            require(image == null || image.matches(Regex("[a-f0-9]{32}\\.png")))
            if (image != null) require(checked(File(directory, image)).isFile)
            Snapshot(revision, image, transparency)
        } catch (_: Exception) { error("mobile.chat.background_invalid") }
    }

    private fun publish(before: Snapshot, image: String?, transparency: Int, current: () -> Boolean,
        commitAttempted: () -> Unit = {}): Snapshot {
        check(snapshot() == before && current()) { "mobile.chat.background_changed" }
        require(transparency in 0..100 && before.revision < Long.MAX_VALUE - 1)
        checked(directory)
        check(directory.isDirectory || directory.mkdirs())
        val next = Snapshot(before.revision + 1, image, transparency)
        val bytes = JSONObject().put("schema_version", 1).put("revision", next.revision)
            .put("image", image ?: JSONObject.NULL).put("transparency", transparency).toString().toByteArray(Charsets.UTF_8)
        var output: java.io.FileOutputStream? = null
        try {
            output = head.startWrite()
            output.write(bytes)
            check(current()) { "mobile.chat.background_changed" }
            commitAttempted()
            head.finishWrite(output)
            output = null
        } catch (failure: Exception) {
            output?.let { head.failWrite(it) }
            throw failure
        }
        check(snapshot() == next) { "mobile.chat.background_publication_unknown" }
        return next
    }

    fun change(before: Snapshot, transparency: Int, remove: Boolean, current: () -> Boolean): Snapshot = synchronized(lock) {
        val next = publish(before, if (remove) null else before.image, transparency, current)
        if (remove) before.image?.let { checked(File(directory, it)).delete() }
        next
    }

    fun importImage(before: Snapshot, input: InputStream, current: () -> Boolean): Snapshot {
        check(snapshot() == before && current()) { "mobile.chat.background_changed" }
        checked(directory)
        check(directory.isDirectory || directory.mkdirs())
        val ticket = UUID.randomUUID().toString().replace("-", "")
        val source = checked(File(directory, "$ticket.source"))
        val image = checked(File(directory, "$ticket.png"))
        var decoded: Bitmap? = null
        var scaled: Bitmap? = null
        var retainImage = false
        try {
            source.outputStream().use { output ->
                val buffer = ByteArray(64 * 1024)
                var total = 0L
                while (true) {
                    check(current()) { "mobile.chat.background_changed" }
                    val count = input.read(buffer)
                    if (count < 0) break
                    if (count == 0) continue
                    total += count
                    require(total <= MAX_SOURCE_BYTES) { "mobile.chat.background_too_large" }
                    output.write(buffer, 0, count)
                }
                require(total > 0)
            }
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeFile(source.path, bounds)
            require(bounds.outWidth > 0 && bounds.outHeight > 0 &&
                bounds.outWidth.toLong() * bounds.outHeight <= MAX_PIXELS) { "mobile.chat.background_image_invalid" }
            val options = BitmapFactory.Options().apply {
                inPreferredConfig = Bitmap.Config.ARGB_8888
                inSampleSize = 1
                while (bounds.outWidth / inSampleSize > MAX_EDGE || bounds.outHeight / inSampleSize > MAX_EDGE) {
                    inSampleSize *= 2
                }
            }
            check(current()) { "mobile.chat.background_changed" }
            val bitmap = BitmapFactory.decodeFile(source.path, options) ?: error("mobile.chat.background_image_invalid")
            decoded = bitmap
            val factor = minOf(1.0, MAX_EDGE.toDouble() / maxOf(bitmap.width, bitmap.height))
            val outputBitmap = if (factor < 1) Bitmap.createScaledBitmap(bitmap,
                maxOf(1, (bitmap.width * factor).toInt()), maxOf(1, (bitmap.height * factor).toInt()), true) else bitmap
            scaled = outputBitmap
            image.outputStream().use { output ->
                check(outputBitmap.compress(Bitmap.CompressFormat.PNG, 100, output))
                output.flush()
                output.fd.sync()
            }
            require(image.length() in 1..MAX_STORED_BYTES)
            val next = synchronized(lock) {
                publish(before, image.name, before.transparency, current) { retainImage = true }
            }
            before.image?.let { checked(File(directory, it)).delete() }
            return next
        } finally {
            scaled?.takeIf { it !== decoded }?.recycle()
            decoded?.recycle()
            source.delete()
            if (!retainImage) image.delete()
        }
    }

    fun decode(value: Snapshot): Bitmap? {
        val name = value.image ?: return null
        val file = checked(File(directory, name))
        require(file.length() in 1..MAX_STORED_BYTES)
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.path, bounds)
        require(bounds.outWidth in 1..MAX_EDGE && bounds.outHeight in 1..MAX_EDGE)
        return BitmapFactory.decodeFile(file.path) ?: error("mobile.chat.background_image_invalid")
    }

    companion object {
        private val lock = Any()
        const val MAX_SOURCE_BYTES = 32L * 1024 * 1024
        const val MAX_STORED_BYTES = 20L * 1024 * 1024
        const val MAX_PIXELS = 64L * 1024 * 1024
        const val MAX_EDGE = 2048
    }
}

internal class MobileChatBackground(private val activity: Activity,
    private val binding: () -> ChatBackgroundBinding?, private val settingsVisible: () -> Boolean) {
    private data class Pending(val scope: ChatBackgroundBinding, val before: ChatBackgroundStore.Snapshot,
        val cancelled: AtomicBoolean = AtomicBoolean(false), var received: Boolean = false)
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor { Thread(it, "yichen-chat-background").apply { isDaemon = true } }
    private var pending: Pending? = null
    private var closed = false
    private var view: ImageView? = null
    private var key: List<Any?>? = null
    private var displayed: Bitmap? = null
    private var imageAlpha = 0f
    private var loadGeneration = 0L
    private var panel: LinearLayout? = null
    private var summary: TextView? = null
    private var slider: SeekBar? = null
    private var choose: Button? = null
    private var remove: Button? = null
    private var editing = false
    private var editScope: ChatBackgroundBinding? = null
    private var editBefore: ChatBackgroundStore.Snapshot? = null
    private var notice: String? = null

    fun attach(target: ImageView) {
        loadGeneration++
        view?.setImageDrawable(null)
        displayed?.recycle(); displayed = null; key = null
        view = target
        target.scaleType = ImageView.ScaleType.CENTER_CROP
        target.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        target.isClickable = false; target.isFocusable = false
        refresh()
    }

    fun addSettings(contents: LinearLayout, profile: UiDisplayProfile) {
        fun text(value: Int, bold: Boolean = false) = TextView(activity).apply {
            setText(value); textSize = profile.font(if (bold) 17 else 16)
            setTextColor(Palette.ink)
            if (bold) setTypeface(typeface, android.graphics.Typeface.BOLD)
            setPadding(0, dp(profile.spacing(12)), 0, dp(profile.spacing(6)))
        }
        panel = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; tag = "display:background" }
        panel!!.addView(text(R.string.ui_chat_background, true))
        summary = text(R.string.ui_chat_background_none).also { panel!!.addView(it) }
        val actions = SettingsActionRow(activity, profile)
        choose = Button(activity).apply {
            tag = "display:background-choose"; setText(R.string.ui_chat_background_choose)
            SettingsLayout.command(this, profile, R.drawable.ic_ui_layers, UiSemantics.CommandRole.PRIMARY)
            setOnClickListener { select() }
        }.also { actions.addView(it) }
        remove = Button(activity).apply {
            tag = "display:background-remove"; setText(R.string.ui_chat_background_remove)
            SettingsLayout.command(this, profile, R.drawable.ic_ui_trash, UiSemantics.CommandRole.DANGER)
            setOnClickListener { change(removeImage = true) }
        }.also { actions.addView(it) }
        panel!!.addView(actions)
        panel!!.addView(text(R.string.ui_chat_background_transparency))
        slider = SeekBar(activity).apply {
            tag = "display:background-transparency"; max = 100
            contentDescription = activity.getString(R.string.ui_chat_background_transparency)
            minimumHeight = dp(profile.touchTarget)
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onStartTrackingTouch(seek: SeekBar?) {
                    editScope = binding()
                    editBefore = try { editScope?.let { ChatBackgroundStore(activity, it.root).snapshot() } } catch (_: Exception) { null }
                    editing = true
                }
                override fun onProgressChanged(seek: SeekBar?, progress: Int, user: Boolean) {
                    if (user && (!editing || editScope?.matches(binding()) == true)) {
                        view?.alpha = (100 - progress) / 100f
                        imageAlpha = (100 - progress) / 100f
                        summary?.text = activity.getString(R.string.ui_chat_background_value, progress)
                        if (!editing) change(removeImage = false, transparency = progress)
                    }
                }
                override fun onStopTrackingTouch(seek: SeekBar?) {
                    editing = false
                    val scope = editScope
                    val before = editBefore
                    editScope = null; editBefore = null
                    if (scope != null && before != null && scope.matches(binding())) {
                        change(removeImage = false, transparency = progress, originalScope = scope, originalBefore = before)
                    } else refresh()
                }
            })
        }.also { panel!!.addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)) }
        contents.addView(panel)
        refresh()
    }

    private fun select() {
        val scope = binding() ?: return
        if (closed || pending != null || !settingsVisible()) return
        val before = try { ChatBackgroundStore(activity, scope.root).snapshot() } catch (_: Exception) { fail(); return }
        val request = Pending(scope, before)
        pending = request; notice = null; refresh()
        try {
            activity.startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE); type = "image/*"
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, false)
            }, REQUEST_CODE)
        } catch (_: Exception) { pending = null; fail() }
    }

    fun result(resultCode: Int, data: Intent?) {
        val request = pending ?: return
        if (request.received || !request.scope.matches(binding()) || !settingsVisible()) { cancel(); return }
        if (resultCode != Activity.RESULT_OK) { pending = null; refresh(); return }
        val uri = data?.data
        if (uri == null || uri.scheme != "content" || (data.clipData?.itemCount ?: 0) > 1) { pending = null; fail(); return }
        request.received = true
        worker.execute {
            val success = try {
                val current = { !request.cancelled.get() && request.scope.current() }
                check(current())
                activity.contentResolver.openInputStream(uri)?.use {
                    ChatBackgroundStore(activity, request.scope.root).importImage(request.before, it, current)
                } ?: error("unreadable")
                true
            } catch (_: Exception) { false }
            main.post {
                if (pending === request && request.scope.matches(binding()) && !closed) {
                    pending = null
                    if (!success) fail() else { notice = null; refresh() }
                }
            }
        }
    }

    fun restoreDefaults(source: ChatBackgroundBinding): Boolean =
        change(removeImage = false, transparency = ChatBackgroundStore.Snapshot().transparency, originalScope = source)

    private fun change(removeImage: Boolean, transparency: Int? = null,
        originalScope: ChatBackgroundBinding? = null, originalBefore: ChatBackgroundStore.Snapshot? = null): Boolean {
        val scope = originalScope ?: binding() ?: return false
        if (closed || !scope.matches(binding())) return false
        if (pending != null || !settingsVisible()) return false
        try {
            val store = ChatBackgroundStore(activity, scope.root)
            val before = originalBefore ?: store.snapshot()
            val nextTransparency = transparency ?: before.transparency
            if (removeImage || nextTransparency != before.transparency)
                store.change(before, nextTransparency, removeImage, scope.current)
            notice = null
        } catch (_: Exception) { notice = activity.getString(R.string.ui_chat_background_failed) }
        refresh()
        return notice == null && scope.matches(binding())
    }

    fun refresh() {
        if (closed) return
        val scope = binding()
        if (key != null && (key?.get(0) != scope?.session || key?.get(1) != scope?.generation)) {
            notice = null; editing = false; editScope = null; editBefore = null
        }
        if (pending?.let { !it.scope.matches(scope) || !settingsVisible() } == true) cancel()
        val state = try { scope?.let { ChatBackgroundStore(activity, it.root).snapshot() } } catch (_: Exception) { null }
        choose?.isEnabled = scope != null && state != null && pending == null
        remove?.isEnabled = state?.image != null && pending == null
        slider?.isEnabled = state?.image != null && pending == null
        if (!editing) {
            slider?.progress = state?.transparency ?: 70
            summary?.text = notice ?: when {
                scope == null -> activity.getString(R.string.ui_chat_background_locked)
                state == null -> activity.getString(R.string.ui_chat_background_unavailable)
                pending != null -> activity.getString(R.string.ui_chat_background_importing)
                state.image == null -> activity.getString(R.string.ui_chat_background_none)
                else -> activity.getString(R.string.ui_chat_background_value, state.transparency)
            }
        }
        if (!editing) imageAlpha = (100 - (state?.transparency ?: 100)) / 100f
        val nextKey = listOf(scope?.session, scope?.generation, state?.image)
        if (nextKey == key) { view?.alpha = imageAlpha; return }
        key = nextKey
        val generation = ++loadGeneration
        view?.setImageDrawable(null); displayed?.recycle(); displayed = null
        if (scope == null || state?.image == null) return
        worker.execute {
            val bitmap = try { ChatBackgroundStore(activity, scope.root).decode(state) } catch (_: Exception) { null }
            main.post {
                if (!closed && generation == loadGeneration && key == nextKey && scope.matches(binding())) {
                    displayed = bitmap
                    view?.setImageBitmap(bitmap)
                    view?.alpha = imageAlpha
                    if (bitmap == null) {
                        notice = activity.getString(R.string.ui_chat_background_unavailable)
                        summary?.text = notice
                    }
                } else bitmap?.recycle()
            }
        }
    }

    private fun fail() { notice = activity.getString(R.string.ui_chat_background_failed); refresh() }
    private fun cancel() { pending?.cancelled?.set(true); pending = null }
    fun release() {
        closed = true; cancel(); worker.shutdown()
        view?.setImageDrawable(null); displayed?.recycle(); displayed = null; view = null
        panel = null; summary = null; slider = null; choose = null; remove = null
    }
    private fun dp(value: Int) = (value * activity.resources.displayMetrics.density + .5f).toInt()
    companion object { const val REQUEST_CODE = 815 }
}
