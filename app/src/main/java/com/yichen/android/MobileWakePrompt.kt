package com.yichen.android

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import java.io.FileDescriptor
import java.io.FileInputStream

/** Pre-generated offline speech: no model load, network or microphone access. */
internal class MobileWakePrompt(private val context: Context) {
    private val playback = WakePromptPlayback { AndroidWakePromptPlayer() }
    val active: Boolean get() = playback.active

    fun play(binding: MobileWakeAudioBinding, current: () -> Boolean,
        done: () -> Unit, failed: (String) -> Unit) {
        playback.play(load = { next ->
            check(current())
            val library = MobileWakeAudioLibrary(context, binding)
            val selected = library.snapshot().selected
            val preset = WakeAudioLibrary.presetIndex(selected)
            if (preset != null) {
                context.assets.openFd("voice_wake/prompts/wake-$preset.wav").use {
                    next.setDataSource(it.fileDescriptor, it.startOffset, it.length)
                }
            } else {
                val file = library.selectedFile()
                FileInputStream(file).use { next.setDataSource(it.fd, 0L, file.length()) }
            }
            check(current())
        }, current = current, completed = done, failed = {
            MobileDiagnosticLog.record("wake.prompt_failed", it)
            failed(it)
        })
    }
    fun stop() = playback.stop()
    companion object {
        val labels = arrayOf("来了来了，我听着呢", "嗯，我在", "好的，请说")
        private const val PREFS = "voice_wake_feedback"
        fun selection(context: Context): Int = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getInt("cue", 0).coerceIn(0, 2)
        fun select(context: Context, value: Int) {
            require(value in 0..2)
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putInt("cue", value).apply()
        }
    }
}

/** Both import preparation and actual prompt playback use the platform decoder. */
internal class AndroidWakePromptPlayer : WakePromptPlayer {
    private val player = MediaPlayer().apply {
        setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
    }
    override fun setDataSource(descriptor: FileDescriptor, offset: Long, length: Long) =
        player.setDataSource(descriptor, offset, length)
    override fun callbacks(prepared: () -> Unit, completed: () -> Unit, failed: () -> Unit) {
        player.setOnPreparedListener { prepared() }
        player.setOnCompletionListener { completed() }
        player.setOnErrorListener { _, _, _ -> failed(); true }
    }
    override fun prepareAsync() = player.prepareAsync()
    override fun start() = player.start()
    override fun release() = player.release()
}
