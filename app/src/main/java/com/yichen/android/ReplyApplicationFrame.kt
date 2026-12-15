package com.yichen.android

import kotlin.math.abs

internal sealed interface ReplyApplicationNode {
    data class Text(val value: String) : ReplyApplicationNode
    data class Element(
        val id: Long,
        val tag: String,
        val attrs: Map<String, String>,
        val children: List<ReplyApplicationNode>,
        val value: String?,
        val checked: Boolean?,
        val canvas: List<ReplyApplicationDraw>?,
    ) : ReplyApplicationNode {
        fun text(): String = buildString {
            fun appendNode(node: ReplyApplicationNode) {
                when (node) {
                    is Text -> append(node.value)
                    is Element -> if (node.tag == "br") append('\n') else node.children.forEach(::appendNode)
                }
            }
            children.forEach(::appendNode)
        }
    }
}

internal data class ReplyApplicationFrame(val root: ReplyApplicationNode.Element, val styles: List<String>) {
    companion object {
        const val MAX_BYTES = 256 * 1024
        private val tagName = Regex("[a-z][a-z0-9-]{0,63}")
        private val attrName = Regex("[a-z_:][a-z0-9_:.-]{0,63}")
        private val nodeKeys = setOf("id", "tag", "attrs", "children", "value", "checked", "canvas")
        private val blockedKeys = setOf("__proto__", "constructor", "prototype")
        private val attrs = setOf(
            "id", "class", "style", "hidden", "type", "name", "placeholder", "value", "min", "max", "step",
            "width", "height", "disabled", "readonly", "aria-label", "alt", "selected", "multiple", "open",
        )

        fun read(source: String): ReplyApplicationFrame? {
            if (!replyApplicationBounded(source, MAX_BYTES)) return null
            val data = ReplyApplicationJson.read(source, depth = 76, nodes = 28_000) as? Map<*, *> ?: return null
            if (data.keys != setOf("root", "styles")) return null
            val rawStyles = (data["styles"] as? List<*>)?.takeIf { it.size <= 16 } ?: return null
            val styles = rawStyles.map { it as? String ?: return null }
            if (styles.sumOf(String::length) > 24 * 1024) return null
            var remaining = 384
            var commands = 4096
            var canvasPixels = 0
            val ids = hashSetOf<Long>()
            fun node(input: Any?, depth: Int): ReplyApplicationNode? {
                if (--remaining < 0 || depth > 32) return null
                if (input is String) return ReplyApplicationNode.Text(input)
                val raw = input as? Map<*, *> ?: return null
                if (raw.keys.any { it !in nodeKeys }) return null
                val number = raw["id"] as? Double ?: return null
                val id = number.toLong()
                if (id !in 1L..9_007_199_254_740_991L || id.toDouble() != number || !ids.add(id)) return null
                val tag = (raw["tag"] as? String)?.takeIf(tagName::matches) ?: return null
                val attributes = (raw["attrs"] as? Map<*, *>)?.takeIf { it.size <= 32 } ?: return null
                val accepted = linkedMapOf<String, String>()
                for ((key, value) in attributes) {
                    if (key !is String || value !is String || !attrName.matches(key) ||
                        key.startsWith("on") || key in blockedKeys || value.length > 4096) return null
                    if (key in attrs) accepted[key] = value
                }
                val value = if ("value" in raw) (raw["value"] as? String)?.takeIf { it.length <= 4096 } ?: return null
                    else null
                val checked = if ("checked" in raw) raw["checked"] as? Boolean ?: return null else null
                val drawing = if ("canvas" in raw) {
                    if (tag != "canvas") return null
                    val rawCommands = (raw["canvas"] as? List<*>)?.takeIf { it.size <= commands } ?: return null
                    commands -= rawCommands.size
                    rawCommands.map { ReplyApplicationDraw.read(it) ?: return null }
                } else null
                if (tag == "canvas") {
                    val w = accepted["width"]?.toIntOrNull()?.takeIf { it in 1..1024 } ?: return null
                    val h = accepted["height"]?.toIntOrNull()?.takeIf { it in 1..768 } ?: return null
                    canvasPixels += w * h
                    if (canvasPixels > 1_572_864) return null
                }
                val children = (raw["children"] as? List<*>)?.takeIf { it.size <= remaining } ?: return null
                return ReplyApplicationNode.Element(id, tag, accepted, children.map { node(it, depth + 1) ?: return null },
                    value, checked, drawing)
            }
            val root = node(data["root"], 0) as? ReplyApplicationNode.Element ?: return null
            if (root.tag != "body") return null
            return ReplyApplicationFrame(root, styles)
        }
    }
}

internal data class ReplyApplicationDraw(val op: String, val args: List<*>) {
    fun number(index: Int) = (args[index] as Double).toFloat()
    fun text(index: Int) = args[index] as String

    companion object {
        private val numericLengths = mapOf(
            "save" to 0, "restore" to 0, "resetTransform" to 0, "setTransform" to 6,
            "translate" to 2, "rotate" to 1, "scale" to 2,
            "fillRect" to 4, "strokeRect" to 4, "clearRect" to 4, "beginPath" to 0, "closePath" to 0,
            "moveTo" to 2, "lineTo" to 2, "rect" to 4, "arcTo" to 5,
            "quadraticCurveTo" to 4, "bezierCurveTo" to 6, "stroke" to 0,
        )
        private val stringProps = setOf("fillStyle", "strokeStyle", "lineCap", "lineJoin", "globalCompositeOperation",
            "font", "textAlign", "textBaseline", "direction", "shadowColor")
        private val numberProps = setOf("lineWidth", "miterLimit", "lineDashOffset", "globalAlpha",
            "shadowBlur", "shadowOffsetX", "shadowOffsetY")
        private fun numeric(value: Any?) = value is Double && value.isFinite() && abs(value) <= 32768

        fun read(input: Any?): ReplyApplicationDraw? {
            val row = (input as? List<*>)?.takeIf { it.size in 1..17 } ?: return null
            val op = row[0] as? String ?: return null
            val args = row.subList(1, row.size)
            val valid = when (op) {
                "set" -> args.size == 2 && when (args[0]) {
                    in stringProps -> (args[1] as? String)?.let { it.length <= 256 } == true
                    in numberProps -> numeric(args[1])
                    else -> false
                }
                "setLineDash" -> args.all { numeric(it) && (it as Double) >= 0 }
                "fill", "clip" -> args.isEmpty() || (args.size == 1 && args[0] in setOf("evenodd", "nonzero"))
                "fillText", "strokeText" -> args.size in 3..4 && (args[0] as? String)?.let { it.length <= 512 } == true &&
                    args.drop(1).all(::numeric)
                "arc", "ellipse" -> {
                    val count = if (op == "arc") 5 else 7
                    args.size in count..(count + 1) && args.take(count).all(::numeric) &&
                        (args.size == count || args.last() is Boolean) &&
                        (args[2] as Double) >= 0 && (op == "arc" || (args[3] as Double) >= 0)
                }
                "roundRect" -> args.size in 4..5 && args.all(::numeric) &&
                    (args.size == 4 || (args[4] as Double) >= 0)
                else -> numericLengths[op] == args.size && args.all(::numeric)
            }
            return if (valid) ReplyApplicationDraw(op, args) else null
        }
    }
}
