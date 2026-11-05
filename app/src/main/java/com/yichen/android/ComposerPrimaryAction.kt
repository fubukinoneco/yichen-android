package com.yichen.android

internal enum class ComposerPrimaryAction { SEND, CANCEL }

internal data class ComposerPrimaryActionState(val action: ComposerPrimaryAction, val enabled: Boolean)

internal fun composerPrimaryAction(text: CharSequence, hasAttachments: Boolean, hasActiveTask: Boolean,
    canSend: Boolean, canCancel: Boolean): ComposerPrimaryActionState {
    val hasDraft = text.isNotBlank() || hasAttachments
    return if (!hasDraft && hasActiveTask) ComposerPrimaryActionState(ComposerPrimaryAction.CANCEL, canCancel)
    else ComposerPrimaryActionState(ComposerPrimaryAction.SEND, hasDraft && canSend)
}
