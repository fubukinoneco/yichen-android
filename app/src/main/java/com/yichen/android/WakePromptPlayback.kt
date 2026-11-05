package com.yichen.android

import java.io.FileDescriptor

internal interface WakePromptPlayer {
    fun setDataSource(descriptor: FileDescriptor, offset: Long, length: Long)
    fun callbacks(prepared: () -> Unit, completed: () -> Unit, failed: () -> Unit)
    fun prepareAsync()
    fun start()
    fun release()
}

/** Serialized by the Android main looper; completion is never synthesized by a timer. */
internal class WakePromptPlayback(private val create: () -> WakePromptPlayer) {
    private var player: WakePromptPlayer? = null
    private var generation = 0L
    val active: Boolean get() = player != null

    fun play(load: (WakePromptPlayer) -> Unit, current: () -> Boolean,
        completed: () -> Unit, failed: (String) -> Unit) =
        run(load, current, completed, failed, prepareOnly = false)

    fun prepare(load: (WakePromptPlayer) -> Unit, current: () -> Boolean,
        prepared: () -> Unit, failed: (String) -> Unit) =
        run(load, current, prepared, failed, prepareOnly = true)

    private fun run(load: (WakePromptPlayer) -> Unit, current: () -> Boolean,
        completed: () -> Unit, failed: (String) -> Unit, prepareOnly: Boolean) {
        stop()
        fun allowed(): Boolean = try { current() } catch (_: Exception) { false }
        if (!allowed()) return
        val next = try { create() } catch (_: Exception) {
            if (allowed()) failed("mobile.wake.prompt_failed")
            return
        }
        val epoch = generation
        player = next
        var settled = false
        var started = false
        fun bound() = !settled && generation == epoch && player === next
        fun finish(error: String?) {
            if (!bound()) return
            settled = true
            player = null
            val released = try { next.release(); true } catch (_: Exception) { false }
            if (!allowed()) return
            when {
                !released -> failed("mobile.wake.prompt_release_failed")
                error != null -> failed(error)
                !prepareOnly && !started -> failed("mobile.wake.prompt_failed")
                else -> completed()
            }
        }
        try {
            next.callbacks(prepared = {
                if (bound()) {
                    if (!allowed()) stop()
                    else if (prepareOnly) finish(null)
                    else if (!started) {
                        started = true
                        try { next.start() } catch (_: Exception) { finish("mobile.wake.prompt_failed") }
                    }
                }
            }, completed = { if (!prepareOnly) finish(null) }, failed = { finish("mobile.wake.prompt_failed") })
            load(next)
            if (bound()) {
                if (allowed()) next.prepareAsync() else stop()
            }
        } catch (_: Exception) { finish("mobile.wake.prompt_failed") }
    }

    fun stop() {
        generation++
        val previous = player
        player = null
        try { previous?.release() } catch (_: Exception) { }
    }
}
