package com.yichen.android

internal data class QuickConversationAppearanceValues(
    val backgroundColor: Int = 0xF8F9F9,
    val transparency: Int = 0,
    val fontSize: Int = 13,
) {
    init {
        require(backgroundColor in 0..0xFFFFFF)
        require(transparency in 0..100)
        require(fontSize in 12..24)
    }

    val backgroundArgb: Int get() = (((100 - transparency) * 255 + 50) / 100 shl 24) or backgroundColor
    val darkBackground: Boolean get() = ((backgroundColor shr 16) and 255) * 299 +
        ((backgroundColor shr 8) and 255) * 587 + (backgroundColor and 255) * 114 < 140000
}
