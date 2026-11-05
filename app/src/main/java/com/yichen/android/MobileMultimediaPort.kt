package com.yichen.android

import android.graphics.Bitmap
import android.media.AudioFormat
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMetadataRetriever
import android.os.CancellationSignal
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.system.Os
import android.system.OsConstants
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import org.json.JSONObject
import kotlin.math.min
import kotlin.math.roundToInt

/** Local finite decoding only. No network, URI grants, model calls or source deletion. */
internal class MobileMultimediaPort(private val authenticated: () -> Boolean,
    private val identitySession: () -> String) {
    private data class Binding(val root: File, val session: String, val generation: Long)
    @Volatile private var binding: Binding? = null
    private data class Source(val file: File, val descriptor: java.io.FileDescriptor? = null)

    fun bind(root: File?, session: String, generation: Long) {
        binding = if (root != null && authenticated() && identitySession() == session && generation > 0)
            Binding(root.canonicalFile, session, generation) else null
    }

    fun close() { binding = null }

    fun call(session: String, generation: Long, run: String, operation: String, arguments: String,
        cancellation: CancellationSignal?): String = try {
        val scope = binding
        check(scope != null && scope.session == session && scope.generation == generation && run.isNotBlank() && run.length <= 256) {
            "scope_changed"
        }
        val deadline = SystemClock.elapsedRealtime() + 120_000
        fun checkpoint() {
            check(binding == scope && authenticated() && identitySession() == session) { "scope_changed" }
            check(cancellation?.isCanceled != true) { "cancelled" }
            check(SystemClock.elapsedRealtime() < deadline) { "decode_timed_out" }
        }
        checkpoint()
        check(arguments.toByteArray().size <= 8192) { "arguments_invalid" }
        val request = JSONObject(arguments)
        val ownedDescriptor = if (request.optString("source") == "authorized_fd")
            ParcelFileDescriptor.fromFd(request.getInt("source_fd")) else null
        val data = try {
        val source = if (ownedDescriptor == null) Source(checkedSource(scope.root, request.getString("source"))) else {
            check(OsConstants.S_ISREG(Os.fstat(ownedDescriptor.fileDescriptor).st_mode)) { "provider_seek_unsupported" }
            Os.lseek(ownedDescriptor.fileDescriptor, 0, OsConstants.SEEK_SET)
            Source(File("/proc/self/fd/${ownedDescriptor.fd}"), ownedDescriptor.fileDescriptor)
        }
        val sourceKeys = if (ownedDescriptor == null) setOf("source") else setOf("source", "source_fd")
        when (operation) {
            "validate_source" -> { check(request.keys().asSequence().toSet() == sourceKeys) { "arguments_invalid" }; JSONObject().put("available", true) }
            "probe" -> { check(request.keys().asSequence().toSet() == sourceKeys) { "arguments_invalid" }; probe(source, ::checkpoint) }
            "frame" -> {
                check(request.keys().asSequence().toSet() == sourceKeys + setOf("target", "time_ms")) { "arguments_invalid" }
                val target = checkedTarget(scope.root, request.getString("target"), "jpg")
                frame(source, target, request.getLong("time_ms"), ::checkpoint)
            }
            "audio_segment" -> {
                check(request.keys().asSequence().toSet() == sourceKeys + setOf("target", "start_ms", "end_ms")) { "arguments_invalid" }
                val target = checkedTarget(scope.root, request.getString("target"), "wav")
                audio(source, target, request.getLong("start_ms"), request.getLong("end_ms"), ::checkpoint)
            }
            else -> error("operation_unsupported")
        }
        } finally { ownedDescriptor?.close() }
        checkpoint()
        JSONObject().put("ok", true).put("data", data).toString()
    } catch (error: Exception) {
        val safe = error.message?.takeIf { it.matches(Regex("[a-z_]{1,80}")) } ?: "native_decode_failed"
        JSONObject().put("ok", false).put("error_code", safe).toString()
    }

    private fun checkedSource(root: File, path: String): File {
        val file = File(path)
        check(file.absoluteFile == file.canonicalFile && file.isFile && file.length() in 1..256L * 1024 * 1024) { "source_invalid" }
        val uploads = File(root, "documents/uploads").canonicalFile
        val cache = File(root, "cache/multimedia").canonicalFile
        check(file.parentFile == uploads && file.name.matches(Regex("[0-9a-f]{32}\\.[a-z0-9]{1,10}")) ||
            file.parentFile?.parentFile == cache && file.parentFile!!.name.matches(Regex("media_[0-9a-f]{32}"))) { "source_scope_invalid" }
        return file
    }

    private fun checkedTarget(root: File, path: String, extension: String): File {
        val file = File(path)
        val cache = File(root, "cache/multimedia").canonicalFile
        check(file.absoluteFile == file.canonicalFile && file.parentFile?.parentFile == cache &&
            file.parentFile!!.name.matches(Regex("media_[0-9a-f]{32}")) && file.parentFile!!.isDirectory &&
            file.name.matches(Regex("(?:frame|segment)-[0-9a-f]{32}\\.$extension")) && !file.exists()) { "output_scope_invalid" }
        return file
    }

    private fun probe(source: Source, checkpoint: () -> Unit): JSONObject {
        MobilePcmMedia.inspect(source.file)?.let { wave ->
            checkpoint()
            check(wave.durationMs in 1..43_200_000) { "finite_media_required" }
            return JSONObject().put("duration_ms", wave.durationMs).put("has_audio", true).put("has_video", false)
        }
        val extractor = MediaExtractor()
        try {
            if (source.descriptor != null) extractor.setDataSource(source.descriptor) else extractor.setDataSource(source.file.path)
            var duration = 0L
            var audio = false
            var video = false
            check(extractor.trackCount in 1..32) { "tracks_invalid" }
            for (index in 0 until extractor.trackCount) {
                checkpoint()
                val format = extractor.getTrackFormat(index)
                val mime = format.getString(MediaFormat.KEY_MIME).orEmpty()
                audio = audio || mime.startsWith("audio/")
                video = video || mime.startsWith("video/")
                if (format.containsKey(MediaFormat.KEY_DURATION)) duration = maxOf(duration, format.getLong(MediaFormat.KEY_DURATION) / 1000)
            }
            check(duration in 1..43_200_000 && (audio || video)) { "finite_media_required" }
            return JSONObject().put("duration_ms", duration).put("has_audio", audio).put("has_video", video)
        } finally { extractor.release() }
    }

    private fun frame(source: Source, target: File, requested: Long, checkpoint: () -> Unit): JSONObject {
        val extractor = MediaExtractor()
        val retriever = MediaMetadataRetriever()
        var bitmap: Bitmap? = null
        var created = false
        try {
            check(requested in 0..43_200_000) { "frame_time_invalid" }
            if (source.descriptor != null) extractor.setDataSource(source.descriptor) else extractor.setDataSource(source.file.path)
            val track = (0 until extractor.trackCount).firstOrNull {
                extractor.getTrackFormat(it).getString(MediaFormat.KEY_MIME)?.startsWith("video/") == true
            } ?: error("video_track_unavailable")
            val format = extractor.getTrackFormat(track)
            val width = format.getInteger(MediaFormat.KEY_WIDTH)
            val height = format.getInteger(MediaFormat.KEY_HEIGHT)
            check(width in 1..8192 && height in 1..8192 && width.toLong() * height <= 33_554_432) { "video_dimensions_unsupported" }
            extractor.selectTrack(track)
            extractor.seekTo(requested * 1000, MediaExtractor.SEEK_TO_CLOSEST_SYNC)
            val actual = extractor.sampleTime
            check(actual >= 0) { "frame_unavailable" }
            checkpoint()
            if (source.descriptor != null) retriever.setDataSource(source.descriptor) else retriever.setDataSource(source.file.path)
            val scale = min(1.0, 640.0 / maxOf(width, height))
            bitmap = retriever.getScaledFrameAtTime(actual, MediaMetadataRetriever.OPTION_CLOSEST_SYNC,
                maxOf(1, (width * scale).roundToInt()), maxOf(1, (height * scale).roundToInt()))
                ?: error("frame_unavailable")
            checkpoint()
            val bytes = ByteArrayOutputStream()
            check(bitmap.compress(Bitmap.CompressFormat.JPEG, 78, bytes)) { "frame_encode_failed" }
            check(bytes.size() in 1..256 * 1024) { "frame_too_large" }
            check(target.createNewFile()) { "output_exists" }
            created = true
            target.outputStream().use { it.write(bytes.toByteArray()) }
            checkpoint()
            return JSONObject().put("time_ms", actual / 1000).put("requested_ms", requested)
                .put("width", bitmap.width).put("height", bitmap.height)
        } catch (error: Exception) {
            if (created) target.delete()
            throw error
        } finally { bitmap?.recycle(); retriever.release(); extractor.release() }
    }

    private fun audio(source: Source, target: File, start: Long, end: Long, checkpoint: () -> Unit): JSONObject {
        check(start >= 0 && end > start && end - start <= 60_000) { "segment_range_invalid" }
        MobilePcmMedia.inspect(source.file)?.let { wave ->
            val result = MobilePcmMedia.segment(source.file, wave, target, start, end, checkpoint)
            return JSONObject().put("start_ms", result.startMs).put("end_ms", result.endMs)
                .put("sample_rate", 16000).put("channels", 1).put("size_bytes", target.length())
        }
        val extractor = MediaExtractor()
        var codec: MediaCodec? = null
        var created = false
        try {
            if (source.descriptor != null) extractor.setDataSource(source.descriptor) else extractor.setDataSource(source.file.path)
            val track = (0 until extractor.trackCount).firstOrNull {
                extractor.getTrackFormat(it).getString(MediaFormat.KEY_MIME)?.startsWith("audio/") == true
            } ?: error("audio_track_unavailable")
            val format = extractor.getTrackFormat(track)
            val mime = format.getString(MediaFormat.KEY_MIME) ?: error("audio_codec_unsupported")
            var rate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE)
            var channels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
            var encoding = AudioFormat.ENCODING_PCM_16BIT
            check(rate in 8000..192000 && channels in 1..8) { "audio_format_unsupported" }
            extractor.selectTrack(track)
            extractor.seekTo(start * 1000, MediaExtractor.SEEK_TO_PREVIOUS_SYNC)
            val decoder = MediaCodec.createDecoderByType(mime)
            codec = decoder
            decoder.configure(format, null, null, 0)
            decoder.start()
            val pcm = ByteArrayOutputStream()
            val info = MediaCodec.BufferInfo()
            var inputEnded = false
            var outputEnded = false
            var firstUs = -1L
            var lastUs = -1L
            var nextSampleUs = start * 1000.0
            while (!outputEnded) {
                checkpoint()
                if (!inputEnded) {
                    val slot = decoder.dequeueInputBuffer(10_000)
                    if (slot >= 0) {
                        val buffer = decoder.getInputBuffer(slot) ?: error("audio_decoder_failed")
                        val time = extractor.sampleTime
                        if (time < 0 || time >= end * 1000) {
                            decoder.queueInputBuffer(slot, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputEnded = true
                        } else {
                            val size = extractor.readSampleData(buffer, 0)
                            check(size >= 0) { "audio_decoder_failed" }
                            decoder.queueInputBuffer(slot, 0, size, time, 0)
                            extractor.advance()
                        }
                    }
                }
                val slot = decoder.dequeueOutputBuffer(info, 10_000)
                if (slot == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                    val output = decoder.outputFormat
                    rate = output.getInteger(MediaFormat.KEY_SAMPLE_RATE)
                    channels = output.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
                    encoding = if (output.containsKey(MediaFormat.KEY_PCM_ENCODING)) output.getInteger(MediaFormat.KEY_PCM_ENCODING)
                        else AudioFormat.ENCODING_PCM_16BIT
                    check(rate in 8000..192000 && channels in 1..8 && encoding in setOf(
                        AudioFormat.ENCODING_PCM_16BIT, AudioFormat.ENCODING_PCM_FLOAT)) { "audio_format_unsupported" }
                } else if (slot >= 0) {
                    try {
                        val buffer = decoder.getOutputBuffer(slot) ?: error("audio_decoder_failed")
                        buffer.order(ByteOrder.LITTLE_ENDIAN)
                        buffer.position(info.offset)
                        buffer.limit(info.offset + info.size)
                        val bytes = if (encoding == AudioFormat.ENCODING_PCM_FLOAT) 4 else 2
                        val frames = info.size / (bytes * channels)
                        for (index in 0 until frames) {
                            val sampleUs = info.presentationTimeUs + index * 1_000_000.0 / rate
                            var mixed = 0.0
                            repeat(channels) {
                                mixed += if (bytes == 4) buffer.float.toDouble() else buffer.short.toDouble() / 32768
                            }
                            if (sampleUs < start * 1000 || sampleUs >= end * 1000) continue
                            check(mixed.isFinite()) { "audio_pcm_invalid" }
                            if (firstUs < 0) {
                                firstUs = sampleUs.toLong()
                                nextSampleUs = maxOf(nextSampleUs, sampleUs)
                            }
                            lastUs = (sampleUs + 1_000_000.0 / rate).toLong()
                            // Finite streaming sample-rate conversion after the platform decoder.
                            while (nextSampleUs <= sampleUs && nextSampleUs < end * 1000) {
                                val value = (mixed / channels * 32767).roundToInt().coerceIn(-32768, 32767)
                                pcm.write(value and 255); pcm.write((value ushr 8) and 255)
                                nextSampleUs += 62.5
                            }
                            check(pcm.size() <= 1_920_004) { "audio_output_too_large" }
                        }
                        outputEnded = info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0
                    } finally { decoder.releaseOutputBuffer(slot, false) }
                }
            }
            checkpoint()
            check(pcm.size() > 0 && firstUs >= 0 && lastUs > firstUs) { "audio_segment_empty" }
            check(target.createNewFile()) { "output_exists" }
            created = true
            RandomAccessFile(target, "rw").use { output ->
                output.write(MobilePcmMedia.header(pcm.size())); output.write(pcm.toByteArray())
            }
            checkpoint()
            return JSONObject().put("start_ms", firstUs / 1000).put("end_ms", min(end, (lastUs + 999) / 1000))
                .put("sample_rate", 16000).put("channels", 1).put("size_bytes", target.length())
        } catch (error: Exception) {
            if (created) target.delete()
            throw error
        } finally { codec?.run { runCatching { stop() }; release() }; extractor.release() }
    }
}
