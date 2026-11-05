package com.yichen.android

/** Process-local window intent and draft; never a second conversation owner. */
internal class QuickConversationWindowSession(private val maxDraftChars: Int) {
    init { require(maxDraftChars > 0) }
    var dismissalGeneration = 0L
        private set
    var openPending = false
        private set
    private var draftKey = ""
    private var draft = ""

    fun requestOpen(): Long {
        openPending = true
        return dismissalGeneration
    }

    fun isCurrent(generation: Long) = generation == dismissalGeneration

    fun opened(generation: Long): Boolean {
        if (!isCurrent(generation)) return false
        openPending = false
        return true
    }

    fun abandon(generation: Long) {
        if (isCurrent(generation)) openPending = false
    }

    fun dismiss() {
        dismissalGeneration++
        openPending = false
    }

    fun draftFor(key: String): String {
        if (draftKey != key) { draftKey = key; draft = "" }
        return draft
    }

    fun rememberDraft(key: String, value: String) {
        if (key.isBlank()) return
        draftKey = key
        draft = value.take(maxDraftChars)
    }
}
