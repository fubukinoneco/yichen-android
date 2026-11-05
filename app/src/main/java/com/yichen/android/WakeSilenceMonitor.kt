package com.yichen.android

import kotlin.math.ceil

/** The existing wake RMS threshold, measured in recorded samples rather than UI timers. */
internal class WakeSilenceMonitor(silenceSeconds: Double, private val sampleRate: Int,
    private val maximumSamples: Int) {
    enum class Result { RECORDING, SPEECH_COMPLETE, NO_SPEECH, RESOURCE_LIMIT }
    private val silenceSamples: Int
    private var total = 0
    private var speech = 0
    private var lastSpeech = 0
    var result = Result.RECORDING
        private set

    init {
        require(silenceSeconds.isFinite() && silenceSeconds in MIN_SECONDS..MAX_SECONDS && sampleRate > 0 &&
            maximumSamples > ceil(silenceSeconds * sampleRate)) { "mobile.speech.wake_silence_invalid" }
        silenceSamples = ceil(silenceSeconds * sampleRate).toInt()
    }

    fun accept(samples: ShortArray, count: Int): Result {
        require(count in 1..samples.size && total.toLong() + count <= maximumSamples)
        if (result != Result.RECORDING) return result
        total += count
        val energy = (0 until count).sumOf { samples[it].toDouble() * samples[it].toDouble() } / count
        if (energy >= 400.0 * 400.0) { speech += count; lastSpeech = total }
        if (total - lastSpeech >= silenceSamples) {
            result = if (speech >= sampleRate / 4) Result.SPEECH_COMPLETE else Result.NO_SPEECH
        } else if (total >= maximumSamples) result = Result.RESOURCE_LIMIT
        return result
    }

    companion object {
        const val DEFAULT_SECONDS = 3.0
        const val MIN_SECONDS = 0.5
        const val MAX_SECONDS = 30.0
    }
}
