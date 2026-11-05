package com.yichen.android

/** Unsaved editor memory only. Never exported with form drafts, state bundles or diagnostics. */
internal class ChannelCredentialDraft {
    private var channel: String? = null
    private var characters = CharArray(0)

    fun read(channelId: String): String {
        bind(channelId)
        return characters.concatToString()
    }

    fun edit(channelId: String, value: CharSequence) {
        bind(channelId)
        characters.fill('\u0000')
        characters = CharArray(value.length) { value[it] }
    }

    fun clear() {
        characters.fill('\u0000')
        characters = CharArray(0)
        channel = null
    }

    private fun bind(channelId: String) {
        require(channelId.isNotBlank())
        if (channel != channelId) { clear(); channel = channelId }
    }
}
