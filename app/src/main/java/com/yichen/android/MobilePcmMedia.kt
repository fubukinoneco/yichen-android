package com.yichen.android

import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.roundToInt

/** Bounded PCM16 RIFF reader; direct WAV does not depend on a device raw codec. */
internal object MobilePcmMedia {
    data class Wave(val dataOffset: Long, val dataBytes: Long, val sampleRate: Int, val channels: Int) {
        val frames: Long get() = dataBytes / (channels * 2)
        val durationMs: Long get() = frames * 1000 / sampleRate
    }

    data class Segment(val startMs: Long, val endMs: Long, val outputSamples: Int)

    fun inspect(file: File): Wave? = RandomAccessFile(file, "r").use { input ->
        if (input.length() < 12) return null
        val riff = ByteArray(12); input.readFully(riff)
        if (String(riff, 0, 4, Charsets.US_ASCII) != "RIFF" || String(riff, 8, 4, Charsets.US_ASCII) != "WAVE") return null
        val limit = uint32(riff, 4) + 8
        check(limit == input.length()) { "wave_size_invalid" }
        var position = 12L
        var format: Triple<Int, Int, Int>? = null
        var data: Pair<Long, Long>? = null
        var chunks = 0
        while (position + 8 <= limit) {
            check(++chunks <= 128) { "wave_chunks_invalid" }
            input.seek(position)
            val header = ByteArray(8); input.readFully(header)
            val size = uint32(header, 4)
            check(size <= limit - position - 8) { "wave_chunk_invalid" }
            val name = String(header, 0, 4, Charsets.US_ASCII)
            if (name == "fmt ") {
                check(format == null && size in 16..4096) { "wave_format_invalid" }
                val bytes = ByteArray(16); input.readFully(bytes)
                val pcm = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
                val encoding = pcm.getShort(0).toInt() and 65535
                val channels = pcm.getShort(2).toInt() and 65535
                val rate = pcm.getInt(4)
                val align = pcm.getShort(12).toInt() and 65535
                val bits = pcm.getShort(14).toInt() and 65535
                check(encoding == 1 && bits == 16 && channels in 1..8 && rate in 8000..192000 &&
                    align == channels * 2 && pcm.getInt(8) == rate * align) { "wave_pcm16_required" }
                format = Triple(rate, channels, align)
            } else if (name == "data") {
                check(data == null && size > 0) { "wave_data_invalid" }
                data = Pair(position + 8, size)
            }
            position += 8 + size + size % 2
        }
        val selected = format ?: error("wave_format_missing")
        val samples = data ?: error("wave_data_missing")
        check(position == limit && samples.second % selected.third == 0L) { "wave_data_invalid" }
        Wave(samples.first, samples.second, selected.first, selected.second)
    }

    fun segment(source: File, wave: Wave, target: File, startMs: Long, endMs: Long, checkpoint: () -> Unit): Segment {
        check(startMs >= 0 && endMs > startMs && endMs - startMs <= 60_000 && endMs <= wave.durationMs) { "segment_range_invalid" }
        val first = ceil(startMs * wave.sampleRate / 1000.0).toLong()
        val last = minOf(wave.frames, ceil(endMs * wave.sampleRate / 1000.0).toLong())
        val count = floor((last - first) * 16000.0 / wave.sampleRate).toInt()
        check(count in 1..960000) { "audio_segment_empty" }
        var created = false
        try {
            check(target.createNewFile()) { "output_exists" }
            created = true
            RandomAccessFile(source, "r").use { input ->
                val cache = ByteArray(65536)
                var block = -1L
                var available = 0
                fun sample(frame: Long, channel: Int): Double {
                    val position = wave.dataOffset + (frame * wave.channels + channel) * 2
                    val nextBlock = position / cache.size
                    if (nextBlock != block) {
                        block = nextBlock
                        input.seek(block * cache.size)
                        available = input.read(cache)
                    }
                    val offset = (position % cache.size).toInt()
                    check(offset + 1 < available) { "wave_source_changed" }
                    return ((cache[offset].toInt() and 255) or (cache[offset + 1].toInt() shl 8)).toShort().toDouble()
                }
                RandomAccessFile(target, "rw").use { output ->
                    output.write(header(count * 2))
                    val chunk = ByteArray(4096)
                    var filled = 0
                    for (index in 0 until count) {
                        if (index % 2048 == 0) checkpoint()
                        val position = first + index * wave.sampleRate / 16000.0
                        val left = floor(position).toLong().coerceAtMost(last - 1)
                        val right = minOf(left + 1, last - 1)
                        val fraction = position - left
                        var mixed = 0.0
                        for (channel in 0 until wave.channels) {
                            val a = sample(left, channel)
                            mixed += a + (sample(right, channel) - a) * fraction
                        }
                        val value = (mixed / wave.channels).roundToInt().coerceIn(-32768, 32767)
                        chunk[filled++] = (value and 255).toByte()
                        chunk[filled++] = ((value ushr 8) and 255).toByte()
                        if (filled == chunk.size) { output.write(chunk); filled = 0 }
                    }
                    if (filled > 0) output.write(chunk, 0, filled)
                }
            }
            checkpoint()
            return Segment(first * 1000 / wave.sampleRate, minOf(endMs, (last * 1000 + wave.sampleRate - 1) / wave.sampleRate), count)
        } catch (error: Exception) {
            if (created) target.delete()
            throw error
        }
    }

    fun header(bytes: Int): ByteArray = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
        .put("RIFF".toByteArray(Charsets.US_ASCII)).putInt(bytes + 36).put("WAVEfmt ".toByteArray(Charsets.US_ASCII))
        .putInt(16).putShort(1).putShort(1).putInt(16000).putInt(32000).putShort(2).putShort(16)
        .put("data".toByteArray(Charsets.US_ASCII)).putInt(bytes).array()

    private fun uint32(bytes: ByteArray, offset: Int): Long = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        .getInt(offset).toLong() and 0xffff_ffffL
}
