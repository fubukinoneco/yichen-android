package com.yichen.android

import java.io.OutputStream

/** One human-created empty destination; failure never removes an external document. */
internal class NewDocumentAttachmentStream(
    private val open: () -> Target,
    private val maximumBytes: Long = MAX_BYTES,
    private val current: () -> Boolean,
) {
    data class Target(val statSize: Long, val output: OutputStream, val sync: () -> Unit)
    private enum class State { NEW, WRITING, COMPLETE, ABORTED }
    private var state = State.NEW
    private var target: Target? = null
    private var expected = -1L
    private var written = 0L
    private var writeAttempted = false

    @Synchronized fun begin(sizeBytes: Long) {
        check(state == State.NEW) { "mobile.response_attachment.sink_consumed" }
        check(current()) { "mobile.response_attachment.scope_changed" }
        require(sizeBytes in 0..maximumBytes) { "mobile.response_attachment.source_size_invalid" }
        try {
            target = open()
            require(target!!.statSize == 0L) { "mobile.response_attachment.destination_not_empty_or_unknown" }
            check(current()) { "mobile.response_attachment.scope_changed" }
            expected = sizeBytes
            state = State.WRITING
        } catch (error: Exception) {
            abort()
            throw error
        }
    }

    @Synchronized fun writeChunk(bytes: ByteArray): Int {
        check(state == State.WRITING) { "mobile.response_attachment.sink_unavailable" }
        try {
            check(current()) { "mobile.response_attachment.scope_changed" }
            require(bytes.size in 1..MAX_CHUNK && written + bytes.size <= expected) {
                "mobile.response_attachment.chunk_invalid"
            }
            writeAttempted = true
            target!!.output.write(bytes)
            written += bytes.size
            check(current()) { "mobile.response_attachment.scope_changed" }
            return bytes.size
        } catch (error: Exception) {
            abort()
            throw error
        }
    }

    @Synchronized fun finish(): Long {
        check(state == State.WRITING) { "mobile.response_attachment.sink_unavailable" }
        try {
            check(current() && written == expected) { "mobile.response_attachment.copy_incomplete" }
            target!!.output.flush()
            target!!.sync()
            check(current()) { "mobile.response_attachment.scope_changed" }
            target!!.output.close()
            target = null
            state = State.COMPLETE
            return written
        } catch (error: Exception) {
            abort()
            throw error
        }
    }

    @Synchronized fun abort() {
        runCatching { target?.output?.close() }
        target = null
        if (state != State.COMPLETE) state = State.ABORTED
    }

    @Synchronized fun mayHavePartialContent(): Boolean = writeAttempted && state != State.COMPLETE
    @Synchronized fun completed(): Boolean = state == State.COMPLETE
    @Synchronized fun completedSize(): Long? = if (state == State.COMPLETE) written else null

    companion object {
        const val MAX_BYTES = 16L * 1024 * 1024
        const val MAX_CHUNK = 64 * 1024
    }
}
