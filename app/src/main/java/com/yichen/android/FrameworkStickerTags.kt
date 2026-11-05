package com.yichen.android

internal object FrameworkStickerTags {
    fun fromText(value: String): List<String> {
        val tags = value.lineSequence().map(String::trim).filter(String::isNotEmpty).distinct().toList()
        require(tags.size in 1..64 && tags.all { it.codePointCount(0, it.length) in 1..32 && it.none(Char::isISOControl) })
        return tags
    }
}
