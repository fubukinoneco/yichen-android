package com.yichen.android

import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.security.MessageDigest
import java.util.Base64
import java.util.UUID
import java.util.zip.CRC32
import java.util.zip.Inflater

/** Portable desktop pixel-character v1, separate from the desktop-pet ZIP format. */
internal object MobilePixelCharacter {
    const val FORMAT = "yichen-pixel-character"
    const val DEFAULT_ID = "character-xiaochen-beichen-default"
    const val DEFAULT_ASSET = "ai-avatar/pixel-room/xiaochen/default-character.json"
    const val MAX_IMAGE_BYTES = 1_400_000
    const val MAX_PACKAGE_BYTES = 12 * 1024 * 1024
    const val MAX_MANIFEST_BYTES = 128 * 1024
    const val MAX_ASSETS = 281
    val DIRECTIONS = listOf("down", "left", "up", "right")
    val ACTIONS = listOf("idle", "walk", "sit", "lie", "work", "work-seated", "exercise")
    private val idPattern = Regex("[A-Za-z0-9._:-]{1,100}")
    private val assetPattern = Regex("[0-9a-f]{32}")
    private val hashPattern = Regex("[0-9a-f]{64}")
    private val dataPattern = Regex("data:image/png;base64,([A-Za-z0-9+/]+={0,2})")
    private val signature = byteArrayOf(137.toByte(), 80, 78, 71, 13, 10, 26, 10)

    data class Point(val x: Double, val y: Double, internal val xNumber: Number = x, internal val yNumber: Number = y)
    data class Clip(val frames: List<String>, val directions: Map<String, List<String>>,
        val frameMs: Int, val playback: String)
    data class Asset(val id: String, val sha256: String, val byteLength: Long, val width: Int, val height: Int)
    data class Character(val id: String, val name: String, val width: Int, val height: Int,
        val image: String, val directionImages: Map<String, String>, val animations: Map<String, Clip>,
        val contactPoints: Map<String, Map<String, Point>>) {
        fun staticImage(direction: String): String {
            require(direction in DIRECTIONS) { "mobile.pixel.direction_invalid" }
            return directionImages[direction] ?: image
        }

        fun frames(action: String, direction: String): List<String> {
            require(action in ACTIONS && direction in DIRECTIONS) { "mobile.pixel.action_invalid" }
            val clip = animations[action]
            val frames = clip?.directions?.get(direction) ?: if (direction == "down") clip?.frames else null
            return frames?.takeIf { it.isNotEmpty() } ?: listOf(staticImage(direction))
        }

        internal fun storedJson(): JSONObject {
            fun image(id: String) = JSONObject().put("kind", "asset").put("assetRef", id)
                .put("width", width).put("height", height)
            val row = JSONObject().put("id", id).put("name", name).put("image", image(image))
            if (directionImages.isNotEmpty()) row.put("directionImages", JSONObject().also { result ->
                directionImages.forEach { (direction, id) -> result.put(direction, image(id)) }
            })
            if (animations.isNotEmpty()) row.put("characterAnimations", JSONObject().also { result ->
                animations.forEach { (action, clip) ->
                    val value = JSONObject().put("frames", JSONArray(clip.frames.map(::image)))
                        .put("frameDurationMs", clip.frameMs).put("loop", clip.playback == "loop")
                    if (clip.directions.isNotEmpty()) value.put("directions", JSONObject().also { mapped ->
                        clip.directions.forEach { (direction, frames) -> mapped.put(direction, JSONArray(frames.map(::image))) }
                    })
                    result.put(action, value)
                }
            })
            if (contactPoints.isNotEmpty()) row.put("contactPoints", JSONObject().also { result ->
                contactPoints.forEach { (action, directions) -> result.put(action, JSONObject().also { mapped ->
                    directions.forEach { (direction, point) -> mapped.put(direction,
                        JSONObject().put("x", point.xNumber).put("y", point.yNumber)) }
                }) }
            })
            return row
        }

        /** Original native shape only. Versioning still requires the original native algorithm and W0 goldens. */
        fun nativeCharacterJson(ownerId: String): JSONObject {
            require(ownerId.matches(hashPattern)) { "mobile.pixel.owner_invalid" }
            return storedJson().put("ownerId", ownerId)
        }
    }

    class Parsed internal constructor(val character: Character, val assets: List<Asset>,
        internal val images: Map<String, ByteArray>)
    data class Manifest(val character: Character, val assets: List<Asset>)

    fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { "%02x".format(it.toInt() and 255) }

    fun validId(value: String) = value.matches(idPattern) && !value.startsWith("builtin:")

    private fun text(value: Any?, maximum: Int): String {
        require(value is String && value.trim().isNotEmpty() && value.length <= maximum && value.none {
            it.code < 32 && it !in "\t\n\r"
        } && value.codePoints().noneMatch { it in 0xd800..0xdfff }) { "mobile.pixel.text_invalid" }
        return value
    }

    private fun objectValue(value: Any?): JSONObject = value as? JSONObject ?: error("mobile.pixel.json_invalid")
    private fun keys(value: JSONObject) = value.keys().asSequence().toList()
    private fun integer(value: Any?, range: IntRange): Int {
        require(value is Number && value.toDouble().isFinite() && value.toDouble() == value.toLong().toDouble() &&
            value.toLong() in range.first.toLong()..range.last.toLong()) { "mobile.pixel.number_invalid" }
        return value.toInt()
    }

    /** Each unique compressed image is decoded once; callers must recycle the bounded raster immediately. */
    fun parse(bytes: ByteArray, displayName: String, current: () -> Boolean,
        verifyDecoded: (ByteArray, Int, Int) -> Unit): Parsed {
        require(bytes.isNotEmpty() && bytes.size <= MAX_PACKAGE_BYTES) { "mobile.pixel.package_limit" }
        val started = System.nanoTime()
        fun active() {
            check(current()) { "mobile.pixel.scope_changed" }
            check(System.nanoTime() - started <= 20_000_000_000L) { "mobile.pixel.decode_timeout" }
        }
        val images = linkedMapOf<String, ByteArray>()
        val assets = linkedMapOf<String, Asset>()
        val dataRefs = hashMapOf<String, String>()
        var total = 0L
        fun accept(raw: ByteArray): Asset {
            active()
            require(raw.size <= MAX_IMAGE_BYTES) { "mobile.pixel.image_limit" }
            val digest = sha256(raw)
            val id = digest.take(32) // The desktop default uses exactly this content-addressed asset id.
            assets[id]?.let {
                require(it.sha256 == digest && images.getValue(id).contentEquals(raw)) { "mobile.pixel.asset_collision" }
                return it
            }
            val (width, height) = pngSize(raw, ::active)
            total += raw.size
            require(assets.size < MAX_ASSETS && total <= MAX_PACKAGE_BYTES) { "mobile.pixel.package_limit" }
            verifyDecoded(raw, width, height)
            active()
            return Asset(id, digest, raw.size.toLong(), width, height).also { assets[id] = it; images[id] = raw }
        }
        val row = if (bytes.size >= 8 && bytes.copyOfRange(0, 8).contentEquals(signature)) {
            val asset = accept(bytes)
            val name = displayName.replace(Regex("(?i)\\.png$"), "").take(40).takeIf { it.isNotBlank() } ?: "Imported character"
            JSONObject().put("id", "character-${UUID.randomUUID()}").put("name", name).put("image", asset.id)
        } else {
            val envelope = TtsVoicePackage.strictJson(bytes)
            require(envelope.opt("format") == FORMAT && integer(envelope.opt("version"), 1..1) == 1) {
                "mobile.pixel.format_unsupported"
            }
            objectValue(envelope.opt("character"))
        }
        val rawPng = row.opt("image") is String && assets.containsKey(row.opt("image"))
        val character = parseDefinition(row, native = false) { value ->
            if (rawPng) assets[value as? String] ?: error("mobile.pixel.image_invalid")
            else {
                require(value is String && value.length <= ((MAX_IMAGE_BYTES + 2) / 3) * 4 + 22) {
                    "mobile.pixel.image_limit"
                }
                val known = dataRefs[value]
                if (known != null) assets.getValue(known) else {
                    val data = dataPattern.matchEntire(value)?.groupValues?.get(1) ?: error("mobile.pixel.image_invalid")
                    require(data.length % 4 == 0) { "mobile.pixel.image_invalid" }
                    val raw = try { Base64.getDecoder().decode(data) } catch (_: IllegalArgumentException) {
                        error("mobile.pixel.image_invalid")
                    }
                    // Canonical base64 prevents distinct text encodings from bypassing idle/static equality.
                    require(Base64.getEncoder().encodeToString(raw) == data) { "mobile.pixel.image_invalid" }
                    accept(raw).also { dataRefs[value] = it.id }
                }
            }
        }
        active()
        return Parsed(character, assets.values.sortedBy { it.id }, images.toMap())
    }

    private fun parseDefinition(row: JSONObject, native: Boolean, image: (Any?) -> Asset): Character {
        require(!row.has("ownerId")) { "mobile.pixel.owner_invalid" }
        val id = text(row.opt("id"), 100)
        require(validId(id)) { "mobile.pixel.id_invalid" }
        val name = text(row.opt("name"), 40)
        var canvas: Pair<Int, Int>? = null
        fun mapped(value: Any?): String {
            val asset = image(value)
            val size = asset.width to asset.height
            if (canvas == null) canvas = size
            require(canvas == size) { "mobile.pixel.canvas_mismatch" }
            return asset.id
        }
        fun frames(value: Any?): List<String> {
            require(value is JSONArray && value.length() <= 10) { "mobile.pixel.frames_invalid" }
            return (0 until value.length()).map { mapped(value.get(it)) }
        }
        fun direction(value: String): String = value.also {
            require(it in DIRECTIONS) { "mobile.pixel.direction_invalid" }
        }
        val base = mapped(row.opt("image"))
        val directions = linkedMapOf<String, String>()
        if (row.has("directionImages")) objectValue(row.opt("directionImages")).let { values ->
            keys(values).forEach { directions[direction(it)] = mapped(values.get(it)) }
            require(directions["down"] == null || directions["down"] == base) { "mobile.pixel.static_mismatch" }
        }
        val animations = linkedMapOf<String, Clip>()
        val animationKey = if (native) "characterAnimations" else "animations"
        if (row.has(animationKey)) objectValue(row.opt(animationKey)).let { values ->
            keys(values).forEach { action ->
                require(action in ACTIONS) { "mobile.pixel.action_invalid" }
                val entry = objectValue(values.get(action))
                val durationKey = if (native) "frameDurationMs" else "frameMs"
                val frameMs = if (!entry.has(durationKey) || !native && entry.isNull(durationKey)) 1000 else integer(entry.opt(durationKey), 500..10000)
                val playback = if (native) {
                    require(entry.opt("loop") is Boolean) { "mobile.pixel.playback_invalid" }
                    if (entry.getBoolean("loop")) "loop" else "once"
                } else (if (entry.has("playback") && !entry.isNull("playback")) entry.opt("playback") else "loop").also {
                    require(it == "loop" || it == "once") { "mobile.pixel.playback_invalid" }
                } as String
                var down = if (entry.has("frames") && !entry.isNull("frames")) frames(entry.get("frames")) else emptyList()
                val oriented = linkedMapOf<String, List<String>>()
                if (entry.has("directions")) objectValue(entry.get("directions")).let { rows ->
                    keys(rows).forEach { oriented[direction(it)] = frames(rows.get(it)) }
                }
                if (oriented.containsKey("down")) {
                    require(!entry.has("frames") || down == oriented["down"]) { "mobile.pixel.frames_mismatch" }
                    if (!entry.has("frames")) down = oriented.getValue("down")
                }
                animations[action] = Clip(down.toList(), oriented.toMap(), frameMs, playback)
            }
        }
        DIRECTIONS.forEach { direction ->
            val first = (animations["idle"]?.directions?.get(direction) ?:
                if (direction == "down") animations["idle"]?.frames else null)?.firstOrNull()
            if (first != null) {
                val static = if (direction == "down") base else directions[direction]
                require(static == null || static == first) { "mobile.pixel.idle_mismatch" }
                if (direction != "down") directions[direction] = first
            }
        }
        val contacts = linkedMapOf<String, Map<String, Point>>()
        if (row.has("contactPoints")) objectValue(row.get("contactPoints")).let { values ->
            keys(values).forEach { action ->
                require(action in ACTIONS) { "mobile.pixel.action_invalid" }
                val points = objectValue(values.get(action))
                contacts[action] = keys(points).associate { key ->
                    val point = objectValue(points.get(key))
                    fun coordinate(key: String): Number {
                        val value = point.opt(key)
                        require(value is Number && value.toDouble().isFinite() && value.toDouble() in 0.0..1.0) {
                            "mobile.pixel.contact_invalid"
                        }
                        return value
                    }
                    val x = coordinate("x"); val y = coordinate("y")
                    direction(key) to Point(x.toDouble(), y.toDouble(), x, y)
                }
            }
        }
        val size = checkNotNull(canvas)
        return Character(id, name, size.first, size.second, base, directions.toMap(), animations.toMap(), contacts.toMap())
    }

    fun manifest(parsed: Parsed): ByteArray = manifest(Manifest(parsed.character, parsed.assets))
    fun manifest(value: Manifest): ByteArray = JSONObject().put("schema_version", 1)
        .put("character", value.character.storedJson()).put("contact_numbers", JSONArray().also { rows ->
            // JSONObject strips .0 when writing numbers. Preserve native numeric kind and signed zero separately.
            fun tag(number: Number) = if (number is Int || number is Long) "i:$number" else "d:${number.toDouble()}"
            value.character.contactPoints.forEach { (action, directions) -> directions.forEach { (direction, point) ->
                rows.put(JSONObject().put("action", action).put("direction", direction)
                    .put("x", tag(point.xNumber)).put("y", tag(point.yNumber)))
            } }
        }).put("assets", JSONArray(value.assets.sortedBy { it.id }.map {
            JSONObject().put("id", it.id).put("sha256", it.sha256).put("byte_length", it.byteLength)
                .put("width", it.width).put("height", it.height)
        })).toString().toByteArray(Charsets.UTF_8).also {
            require(it.size in 1..MAX_MANIFEST_BYTES) { "mobile.pixel.manifest_limit" }
        }

    fun readManifest(bytes: ByteArray): Manifest {
        require(bytes.size in 1..MAX_MANIFEST_BYTES) { "mobile.pixel.manifest_invalid" }
        val row = TtsVoicePackage.strictJson(bytes)
        require(keys(row).toSet() == setOf("schema_version", "character", "assets", "contact_numbers") &&
            integer(row.opt("schema_version"), 1..1) == 1) { "mobile.pixel.manifest_invalid" }
        val rows = row.getJSONArray("assets")
        require(rows.length() in 1..MAX_ASSETS) { "mobile.pixel.manifest_invalid" }
        val assets = (0 until rows.length()).map { index ->
            val value = rows.getJSONObject(index)
            require(keys(value).toSet() == setOf("id", "sha256", "byte_length", "width", "height")) {
                "mobile.pixel.manifest_invalid"
            }
            val id = value.getString("id"); val digest = value.getString("sha256")
            require(value.opt("id") is String && value.opt("sha256") is String && id.matches(assetPattern) &&
                digest.matches(hashPattern) && id == digest.take(32)) { "mobile.pixel.manifest_invalid" }
            Asset(id, digest, integer(value.opt("byte_length"), 45..MAX_IMAGE_BYTES).toLong(),
                integer(value.opt("width"), 1..512), integer(value.opt("height"), 1..512))
        }
        require(assets.map { it.id }.distinct().size == assets.size && assets.sumOf { it.byteLength } <= MAX_PACKAGE_BYTES) {
            "mobile.pixel.manifest_invalid"
        }
        val stored = objectValue(row.opt("character"))
        val expectedPoints = mutableSetOf<Pair<String, String>>()
        if (stored.has("contactPoints")) objectValue(stored.get("contactPoints")).let { actions ->
            keys(actions).forEach { action -> keys(objectValue(actions.get(action))).forEach { direction ->
                expectedPoints.add(action to direction)
            } }
        }
        val seenPoints = mutableSetOf<Pair<String, String>>()
        val numbers = row.getJSONArray("contact_numbers")
        require(numbers.length() <= ACTIONS.size * DIRECTIONS.size) { "mobile.pixel.contact_invalid" }
        for (index in 0 until numbers.length()) {
            val point = numbers.getJSONObject(index)
            require(keys(point).toSet() == setOf("action", "direction", "x", "y") &&
                listOf("action", "direction", "x", "y").all { point.opt(it) is String }) { "mobile.pixel.contact_invalid" }
            val action = point.getString("action"); val direction = point.getString("direction")
            require(seenPoints.add(action to direction) && (action to direction) in expectedPoints) { "mobile.pixel.contact_invalid" }
            val coordinates = stored.getJSONObject("contactPoints").getJSONObject(action).getJSONObject(direction)
            for (key in listOf("x", "y")) {
                val token = point.getString(key)
                val number: Number = if (token == "i:0" || token == "i:1") token.substring(2).toInt() else {
                    require(token.startsWith("d:")) { "mobile.pixel.contact_invalid" }
                    token.substring(2).toDouble().also { require("d:$it" == token) { "mobile.pixel.contact_invalid" } }
                }
                require(number.toDouble().isFinite() && number.toDouble() in 0.0..1.0 &&
                    coordinates.opt(key) is Number && coordinates.getDouble(key) == number.toDouble()) { "mobile.pixel.contact_invalid" }
                coordinates.put(key, number)
            }
        }
        require(seenPoints == expectedPoints) { "mobile.pixel.contact_invalid" }
        val byId = assets.associateBy { it.id }
        val references = mutableSetOf<String>()
        val character = parseDefinition(stored, native = true) { raw ->
            val value = objectValue(raw)
            require(keys(value).toSet() == setOf("kind", "assetRef", "width", "height") && value.opt("kind") == "asset" &&
                value.opt("assetRef") is String) { "mobile.pixel.asset_invalid" }
            val asset = byId[value.getString("assetRef")] ?: error("mobile.pixel.asset_invalid")
            require(integer(value.opt("width"), 1..512) == asset.width &&
                integer(value.opt("height"), 1..512) == asset.height) { "mobile.pixel.canvas_mismatch" }
            references.add(asset.id)
            asset
        }
        require(references == byId.keys && character.storedJson().toString().toByteArray().size <= MAX_MANIFEST_BYTES) {
            "mobile.pixel.asset_closure_invalid"
        }
        return Manifest(character, assets.sortedBy { it.id })
    }

    /** CRC, static chunk grammar and exact bounded zlib scanlines precede the platform pixel decoder. */
    fun pngSize(bytes: ByteArray, active: () -> Unit = {}): Pair<Int, Int> {
        require(bytes.size in 45..MAX_IMAGE_BYTES && bytes.copyOfRange(0, 8).contentEquals(signature)) {
            "mobile.pixel.png_invalid"
        }
        fun u32(offset: Int): Long = (0..3).fold(0L) { value, index -> (value shl 8) or (bytes[offset + index].toLong() and 255) }
        var offset = 8
        var width = 0; var height = 0; var depth = 0; var color = 0; var interlace = 0
        var palette = false; var pixels = false; var pixelsClosed = false; var ended = false
        val compressed = ByteArrayOutputStream()
        while (offset + 12 <= bytes.size) {
            active()
            val length = u32(offset)
            require(length <= bytes.size - offset - 12) { "mobile.pixel.png_invalid" }
            val count = length.toInt()
            val kindBytes = bytes.copyOfRange(offset + 4, offset + 8)
            val kind = kindBytes.toString(Charsets.US_ASCII)
            require(kindBytes.all { it.toInt() in 65..90 || it.toInt() in 97..122 } && kindBytes[2].toInt() in 65..90 &&
                kind !in setOf("acTL", "fcTL", "fdAT")) { "mobile.pixel.png_invalid" }
            val crc = CRC32().apply { update(bytes, offset + 4, count + 4) }
            require(crc.value == u32(offset + count + 8)) { "mobile.pixel.png_crc_invalid" }
            require(offset != 8 || kind == "IHDR" && count == 13) { "mobile.pixel.png_invalid" }
            when (kind) {
                "IHDR" -> {
                    require(offset == 8 && count == 13) { "mobile.pixel.png_invalid" }
                    width = u32(offset + 8).toInt(); height = u32(offset + 12).toInt()
                    depth = bytes[offset + 16].toInt() and 255; color = bytes[offset + 17].toInt() and 255
                    interlace = bytes[offset + 20].toInt() and 255
                    val allowed = when (color) {
                        0 -> setOf(1, 2, 4, 8, 16); 2, 4, 6 -> setOf(8, 16); 3 -> setOf(1, 2, 4, 8); else -> emptySet()
                    }
                    require(width in 1..512 && height in 1..512 && depth in allowed && bytes[offset + 18].toInt() == 0 &&
                        bytes[offset + 19].toInt() == 0 && interlace in 0..1) { "mobile.pixel.png_invalid" }
                }
                "PLTE" -> {
                    require(!palette && !pixels && color !in setOf(0, 4) && count in 3..768 && count % 3 == 0 &&
                        (color != 3 || count / 3 <= (1 shl depth))) { "mobile.pixel.png_invalid" }
                    palette = true
                }
                "IDAT" -> {
                    require(!pixelsClosed && (color != 3 || palette)) { "mobile.pixel.png_invalid" }
                    pixels = true
                    compressed.write(bytes, offset + 8, count)
                }
                "IEND" -> {
                    require(count == 0 && pixels && offset + 12 == bytes.size) { "mobile.pixel.png_invalid" }
                    ended = true
                }
                else -> require(kindBytes[0].toInt() in 97..122) { "mobile.pixel.png_invalid" }
            }
            if (pixels && kind != "IDAT") pixelsClosed = true
            offset += count + 12
            if (ended) break
        }
        require(ended && offset == bytes.size && compressed.size() > 0) { "mobile.pixel.png_invalid" }
        val channels = when (color) { 0, 3 -> 1; 2 -> 3; 4 -> 2; else -> 4 }
        val passes = if (interlace == 0) listOf(intArrayOf(0, 0, 1, 1)) else listOf(
            intArrayOf(0, 0, 8, 8), intArrayOf(4, 0, 8, 8), intArrayOf(0, 4, 4, 8),
            intArrayOf(2, 0, 4, 4), intArrayOf(0, 2, 2, 4), intArrayOf(1, 0, 2, 2), intArrayOf(0, 1, 1, 2))
        val inflater = Inflater()
        try {
            inflater.setInput(compressed.toByteArray())
            for ((x, y, stepX, stepY) in passes) {
                val columns = if (width <= x) 0 else (width - x + stepX - 1) / stepX
                val rows = if (height <= y) 0 else (height - y + stepY - 1) / stepY
                if (columns == 0 || rows == 0) continue
                val line = ByteArray((columns * channels * depth + 7) / 8 + 1)
                repeat(rows) {
                    active()
                    var filled = 0
                    while (filled < line.size) {
                        val count = inflater.inflate(line, filled, line.size - filled)
                        require(count > 0) { "mobile.pixel.png_decode_invalid" }
                        filled += count
                    }
                    require(line[0].toInt() in 0..4) { "mobile.pixel.png_decode_invalid" }
                }
            }
            require(inflater.inflate(ByteArray(1)) == 0 && inflater.finished() && inflater.remaining == 0) {
                "mobile.pixel.png_decode_invalid"
            }
        } finally { inflater.end() }
        return width to height
    }
}
