package com.yichen.android

import org.json.JSONObject

internal data class ChatAppearanceValues(
    val userColor: Int = 0xECF7F4,
    val hubColor: Int = 0xFFFFFF,
    val userTransparency: Int = 0,
    val hubTransparency: Int = 0,
    val fontColor: Int = 0x1E2429,
    val fontSize: Int = 16,
    val fontWeight: Int = 400,
) {
    init {
        require(listOf(userColor, hubColor, fontColor).all { it in 0..0xFFFFFF })
        require(userTransparency in 0..100 && hubTransparency in 0..100)
        require(fontSize in 12..32 && fontWeight in setOf(400, 500, 600, 700))
    }

    fun bubbleColor(user: Boolean): Int {
        val transparency = if (user) userTransparency else hubTransparency
        val alpha = ((100 - transparency) * 255 + 50) / 100
        return (alpha shl 24) or if (user) userColor else hubColor
    }

    fun textColor() = fontColor or (0xFF shl 24)
    fun textSize(defaultSize: Float) = (defaultSize * fontSize / 16f).coerceAtLeast(10f)

    fun toJson() = JSONObject().put("user_color", userColor).put("hub_color", hubColor)
        .put("user_transparency", userTransparency).put("hub_transparency", hubTransparency)
        .put("font_color", fontColor).put("font_size", fontSize).put("font_weight", fontWeight)

    companion object {
        fun fromJson(value: JSONObject): ChatAppearanceValues {
            require(value.keys().asSequence().toSet() == setOf("user_color", "hub_color",
                "user_transparency", "hub_transparency", "font_color", "font_size", "font_weight"))
            fun number(key: String): Int {
                require(value.opt(key) is Int)
                return value.getInt(key)
            }
            return ChatAppearanceValues(number("user_color"), number("hub_color"),
                number("user_transparency"), number("hub_transparency"), number("font_color"),
                number("font_size"), number("font_weight"))
        }
    }
}
