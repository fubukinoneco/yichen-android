package com.yichen.android

import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.io.RandomAccessFile
import java.nio.charset.CodingErrorAction
import java.util.zip.ZipFile

/** Passive package checks precede the version-pinned VITS JNI loader. No model code is executed here. */
internal object TtsVoicePackage {
    const val MAX_ARCHIVE_BYTES = 300L * 1024 * 1024
    const val MAX_MODEL_BYTES = 256L * 1024 * 1024
    const val MAX_TEXT_BYTES = 16L * 1024 * 1024
    const val MAX_MANIFEST_BYTES = 64 * 1024
    const val PROFILE = "sherpa-onnx-vits-zh-lexicon"
    val names = setOf("voice.json", "model.onnx", "tokens.txt", "lexicon.txt")
    data class FileSpec(val size: Long, val sha256: String)
    data class Manifest(val name: String, val numSpeakers: Int, val sampleRate: Int,
        val defaultSpeaker: Int, val files: Map<String, FileSpec>)

    fun integer(value: JSONObject, key: String, range: LongRange): Long {
        val raw = value.opt(key)
        require((raw is Int || raw is Long) && (raw as Number).toLong() in range) {
            "mobile.speech.voices.manifest_invalid"
        }
        return (raw as Number).toLong()
    }

    fun label(value: String) = value.isNotBlank() && value.length <= 80 && value.all {
        it >= ' ' && it != '\u007f' && it != '/' && it != '\\' && it != '\u202e' && it != '\u202d'
    }

    fun manifest(bytes: ByteArray): Manifest {
        require(bytes.isNotEmpty() && bytes.size <= MAX_MANIFEST_BYTES) { "mobile.speech.voices.manifest_invalid" }
        val json = strictJson(bytes)
        require(json.keys().asSequence().toSet() == setOf("schema_version", "format", "runtime", "name",
            "num_speakers", "sample_rate", "default_speaker", "files") &&
            integer(json, "schema_version", 1L..1L) == 1L && json.opt("format") == PROFILE &&
            json.opt("runtime") == "sherpa-onnx-1.13.4" && json.opt("name") is String && label(json.getString("name"))) {
            "mobile.speech.voices.profile_unsupported"
        }
        val speakers = integer(json, "num_speakers", 1L..1024L).toInt()
        val sampleRate = integer(json, "sample_rate", 8000L..96000L).toInt()
        val speaker = integer(json, "default_speaker", 0L until speakers.toLong()).toInt()
        val fileRows = json.getJSONObject("files")
        require(fileRows.keys().asSequence().toSet() == names - "voice.json") { "mobile.speech.voices.manifest_invalid" }
        val files = (names - "voice.json").associateWith { name ->
            val row = fileRows.getJSONObject(name)
            require(row.keys().asSequence().toSet() == setOf("size_bytes", "sha256") &&
                row.opt("sha256") is String && row.getString("sha256").matches(Regex("[0-9a-f]{64}"))) {
                "mobile.speech.voices.manifest_invalid"
            }
            FileSpec(integer(row, "size_bytes", 1L..if (name == "model.onnx") MAX_MODEL_BYTES else MAX_TEXT_BYTES),
                row.getString("sha256"))
        }
        require(files.values.sumOf { it.size } <= MAX_ARCHIVE_BYTES) { "mobile.speech.voices.file_limit" }
        return Manifest(json.getString("name"), speakers, sampleRate, speaker, files)
    }

    // Android's JSONObject accepts duplicate keys. Use its tokenizer, but keep object keys unique and grammar strict.
    fun strictJson(bytes: ByteArray): JSONObject {
        val tokens = JSONTokener(utf8(bytes))
        var nodes = 0
        fun read(depth: Int): Any {
            require(depth <= 8 && ++nodes <= 4096) { "mobile.speech.voices.json_invalid" }
            return when (val first = tokens.nextClean()) {
                '{' -> JSONObject().also { row ->
                    if (tokens.nextClean() != '}') {
                        tokens.back()
                        while (true) {
                            require(tokens.nextClean() == '"') { "mobile.speech.voices.json_invalid" }
                            tokens.back()
                            val key = tokens.nextValue() as? String ?: error("mobile.speech.voices.json_invalid")
                            require(!row.has(key) && tokens.nextClean() == ':') { "mobile.speech.voices.json_invalid" }
                            row.put(key, read(depth + 1))
                            val separator = tokens.nextClean()
                            if (separator == '}') break
                            require(separator == ',') { "mobile.speech.voices.json_invalid" }
                        }
                    }
                }
                '[' -> JSONArray().also { rows ->
                    if (tokens.nextClean() != ']') {
                        tokens.back()
                        while (true) {
                            rows.put(read(depth + 1))
                            val separator = tokens.nextClean()
                            if (separator == ']') break
                            require(separator == ',') { "mobile.speech.voices.json_invalid" }
                        }
                    }
                }
                else -> {
                    require(first == '"' || first == '-' || first in '0'..'9' || first in "tfn") {
                        "mobile.speech.voices.json_invalid"
                    }
                    tokens.back()
                    tokens.nextValue().also { require(first == '"' || it !is String) { "mobile.speech.voices.json_invalid" } }
                }
            }
        }
        val result = read(0)
        require(result is JSONObject && tokens.nextClean() == '\u0000') { "mobile.speech.voices.json_invalid" }
        return result
    }

    fun utf8(bytes: ByteArray): String = Charsets.UTF_8.newDecoder()
        .onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT)
        .decode(java.nio.ByteBuffer.wrap(bytes)).toString().also {
            require('\u0000' !in it && !it.startsWith('\ufeff')) { "mobile.speech.voices.text_invalid" }
        }

    /** Central-directory audit supplies the Unix file mode missing from java.util.zip.ZipEntry. */
    private fun auditZip(file: File): Map<String, Long> = RandomAccessFile(file, "r").use { input ->
        fun u16() = java.lang.Short.toUnsignedInt(java.lang.Short.reverseBytes(input.readShort()))
        fun u32() = java.lang.Integer.toUnsignedLong(Integer.reverseBytes(input.readInt()))
        val length = input.length()
        require(length in 22L..MAX_ARCHIVE_BYTES) { "mobile.speech.voices.archive_invalid" }
        // This profile has no ZIP comment, multidisk, ZIP64 or self-extracting prefix.
        input.seek(length - 22)
        require(u32() == 0x06054b50L && u16() == 0 && u16() == 0 && u16() == 4 && u16() == 4) {
            "mobile.speech.voices.archive_invalid"
        }
        val size = u32(); val start = u32()
        require(u16() == 0 && start + size == length - 22 && size <= 4096) { "mobile.speech.voices.archive_invalid" }
        input.seek(start)
        val rows = linkedMapOf<String, Long>()
        val offsets = mutableSetOf<Long>()
        repeat(4) {
            require(u32() == 0x02014b50L) { "mobile.speech.voices.archive_invalid" }
            u16(); val needed = u16(); val flags = u16(); val method = u16()
            input.skipBytes(8)
            val compressed = u32(); val uncompressed = u32()
            val nameSize = u16(); val extra = u16(); val comment = u16(); val disk = u16()
            input.skipBytes(2)
            val attributes = u32(); val offset = u32()
            require(needed <= 20 && flags and 0x0808.inv() == 0 && method in setOf(0, 8) &&
                nameSize in 1..32 && extra == 0 && comment == 0 && disk == 0 && compressed > 0 &&
                uncompressed in 1..MAX_MODEL_BYTES && offset < start && offsets.add(offset)) {
                "mobile.speech.voices.archive_invalid"
            }
            val mode = ((attributes ushr 16) and 0xf000).toInt()
            require((mode == 0 || mode == 0x8000) && attributes and 0x10 == 0L) {
                "mobile.speech.voices.archive_link_denied"
            }
            val name = ByteArray(nameSize).also { input.readFully(it) }.toString(Charsets.US_ASCII)
            require(name in names && rows.put(name, uncompressed) == null) { "mobile.speech.voices.archive_path_denied" }
            val next = input.filePointer
            input.seek(offset)
            require(u32() == 0x04034b50L && u16() == needed && u16() == flags && u16() == method) {
                "mobile.speech.voices.archive_invalid"
            }
            input.skipBytes(16)
            require(u16() == nameSize && u16() == 0) { "mobile.speech.voices.archive_invalid" }
            val localName = ByteArray(nameSize).also { input.readFully(it) }.toString(Charsets.US_ASCII)
            require(localName == name && input.filePointer + compressed <= start) { "mobile.speech.voices.archive_invalid" }
            input.seek(next)
        }
        require(rows.keys == names && input.filePointer == start + size && offsets.minOrNull() == 0L) {
            "mobile.speech.voices.archive_invalid"
        }
        rows
    }

    fun unpack(archive: File, target: File, current: () -> Boolean): Manifest {
        val sizes = auditZip(archive)
        require(sizes.getValue("voice.json") <= MAX_MANIFEST_BYTES) { "mobile.speech.voices.manifest_invalid" }
        ZipFile(archive).use { zip ->
            val entries = zip.entries().asSequence().toList()
            require(entries.size == 4 && entries.map { it.name }.toSet() == names && entries.none { it.isDirectory }) {
                "mobile.speech.voices.archive_invalid"
            }
            val manifestBytes = zip.getInputStream(zip.getEntry("voice.json")).use { boundedBytes(it, MAX_MANIFEST_BYTES, current) }
            val manifest = manifest(manifestBytes)
            require(target.isDirectory && target.listFiles()?.isEmpty() == true) { "mobile.speech.voices.staging_invalid" }
            for ((name, definition) in manifest.files) {
                check(current()) { "mobile.speech.voices.scope_changed" }
                val entry = zip.getEntry(name)
                require(entry.size == definition.size && sizes[name] == definition.size) { "mobile.speech.voices.file_invalid" }
                val file = File(target, name)
                require(file.canonicalFile == file.absoluteFile && file.createNewFile()) { "mobile.speech.voices.staging_invalid" }
                val measured = zip.getInputStream(entry).use { source -> FileOutputStream(file).use { sink ->
                    BoundedAttachmentCopy.copy(source, sink, definition.size, current).also { sink.fd.sync() }
                } }
                require(measured.bytes == definition.size && measured.sha256 == definition.sha256) { "mobile.speech.voices.file_invalid" }
            }
            FileOutputStream(File(target, "voice.json")).use { it.write(manifestBytes); it.fd.sync() }
            validateText(target, current)
            val evidence = VitsOnnxEnvelope.inspect(File(target, "model.onnx"), current)
            require(evidence.numSpeakers == manifest.numSpeakers && evidence.sampleRate == manifest.sampleRate) {
                "mobile.speech.voices.metadata_mismatch"
            }
            return manifest
        }
    }

    private fun validateText(folder: File, current: () -> Boolean) {
        val tokens = mutableMapOf<String, Int>()
        val ids = mutableSetOf<Int>()
        fun lines(file: File, action: (List<String>) -> Unit) {
            val text = file.inputStream().use { utf8(boundedBytes(it, MAX_TEXT_BYTES.toInt(), current)) }
            var count = 0
            text.lineSequence().forEach { line ->
                check(current()) { "mobile.speech.voices.scope_changed" }
                require(++count <= 250000 && line.length <= 4096) { "mobile.speech.voices.text_invalid" }
                if (line.isNotBlank()) action(line.trim().split(Regex("\\s+")))
            }
        }
        lines(File(folder, "tokens.txt")) { row ->
            require(row.size == 2 && row[0].length <= 128 && row[1].matches(Regex("0|[1-9][0-9]{0,6}"))) {
                "mobile.speech.voices.tokens_invalid"
            }
            val id = row[1].toInt()
            require(id <= 65535 && tokens.put(row[0], id) == null && ids.add(id)) { "mobile.speech.voices.tokens_invalid" }
        }
        require(tokens.isNotEmpty() && ids == (0 until tokens.size).toSet() && ("sil" !in tokens || "eos" in tokens)) {
            "mobile.speech.voices.tokens_invalid"
        }
        var words = 0
        lines(File(folder, "lexicon.txt")) { row ->
            require(row[0].length <= 128 && row.drop(1).all { it in tokens }) {
                "mobile.speech.voices.lexicon_invalid"
            }
            // The bundled dictionary has four empty-pronunciation rows; the pinned native frontend ignores them too.
            if (row.size >= 2) words++
        }
        require(words > 0) { "mobile.speech.voices.lexicon_invalid" }
    }

    fun boundedBytes(input: InputStream, maximum: Int, current: () -> Boolean): ByteArray =
        java.io.ByteArrayOutputStream().use { output ->
            BoundedAttachmentCopy.copy(input, output, maximum.toLong(), current)
            output.toByteArray()
        }
}

/** A bounded wire audit, not an ONNX evaluator. The existing native engine still validates and loads the graph. */
internal object VitsOnnxEnvelope {
    data class Evidence(val numSpeakers: Int, val sampleRate: Int)
    fun inspect(file: File, current: () -> Boolean): Evidence = RandomAccessFile(file, "r").use { input ->
        require(input.length() in 1..TtsVoicePackage.MAX_MODEL_BYTES) { "mobile.speech.voices.onnx_invalid" }
        Wire(input, current).inspect()
    }

    private class Wire(val file: RandomAccessFile, val current: () -> Boolean) {
        var fields = 0
        val metadata = linkedMapOf<String, String>()
        data class Signature(val name: String, val element: Int, val dimensions: List<Long?>?)
        val inputs = mutableListOf<Signature>()
        val outputs = mutableListOf<Signature>()
        fun number(end: Long): Long {
            var value = 0L
            repeat(10) { index ->
                require(file.filePointer < end) { "mobile.speech.voices.onnx_invalid" }
                val byte = file.readUnsignedByte()
                require(index < 9 || byte <= 1) { "mobile.speech.voices.onnx_invalid" }
                value = value or ((byte and 127).toLong() shl (index * 7))
                if (byte < 128) return value
            }
            error("mobile.speech.voices.onnx_invalid")
        }
        fun message(end: Long, depth: Int = 0, action: (Int, Int, Long) -> Unit) {
            require(depth <= 24 && end <= file.length()) { "mobile.speech.voices.onnx_invalid" }
            while (file.filePointer < end) {
                check(current()) { "mobile.speech.voices.scope_changed" }
                require(++fields <= 1000000) { "mobile.speech.voices.onnx_limit" }
                val tag = number(end)
                require(tag > 0 && tag ushr 3 <= 0x1fffffff) { "mobile.speech.voices.onnx_invalid" }
                val wire = (tag and 7).toInt()
                val boundary = when (wire) {
                    0 -> end
                    1 -> file.filePointer + 8
                    2 -> number(end).let { require(it >= 0 && it <= end - file.filePointer); file.filePointer + it }
                    5 -> file.filePointer + 4
                    else -> error("mobile.speech.voices.onnx_invalid")
                }
                require(boundary <= end) { "mobile.speech.voices.onnx_invalid" }
                val start = file.filePointer
                action((tag ushr 3).toInt(), wire, boundary)
                if (wire == 0 && file.filePointer == start) number(end)
                else if (wire != 0) {
                    require(file.filePointer <= boundary) { "mobile.speech.voices.onnx_invalid" }
                    file.seek(boundary)
                }
            }
            require(file.filePointer == end) { "mobile.speech.voices.onnx_invalid" }
        }
        fun string(wire: Int, end: Long): String {
            require(wire == 2 && end - file.filePointer <= 4096) { "mobile.speech.voices.onnx_invalid" }
            return TtsVoicePackage.utf8(ByteArray((end - file.filePointer).toInt()).also { file.readFully(it) })
        }
        fun nested(wire: Int, end: Long, depth: Int, action: (Int, Int, Long) -> Unit) {
            require(wire == 2) { "mobile.speech.voices.onnx_invalid" }
            message(end, depth + 1, action)
        }
        fun inspect(): Evidence {
            var graphSeen = false
            var version = 0L
            var standardOpset = false
            message(file.length()) { key, wire, end ->
                when (key) {
                    1 -> { require(wire == 0 && version == 0L); version = number(end); require(version in 3..10) }
                    2, 3, 4, 6 -> string(wire, end)
                    5 -> { require(wire == 0); number(end) }
                    7 -> { require(!graphSeen && wire == 2); graphSeen = true; graph(end, 1, true) }
                    8 -> {
                        var domain = ""; var opset = 0L
                        nested(wire, end, 0) { field, kind, bound -> when (field) {
                            1 -> domain = string(kind, bound)
                            2 -> { require(kind == 0); opset = number(bound) }
                            else -> error("mobile.speech.voices.onnx_profile_unsupported")
                        } }
                        require(domain in setOf("", "ai.onnx") && opset in 7..21) { "mobile.speech.voices.onnx_custom_op_denied" }
                        require(!standardOpset) { "mobile.speech.voices.onnx_invalid" }
                        standardOpset = true
                    }
                    14 -> {
                        var name: String? = null; var value: String? = null
                        nested(wire, end, 0) { field, kind, bound -> when (field) {
                            1 -> { require(name == null); name = string(kind, bound) }
                            2 -> { require(value == null); value = string(kind, bound) }
                            else -> error("mobile.speech.voices.onnx_invalid")
                        } }
                        require(name != null && value != null && metadata.size < 128 && metadata.put(name!!, value!!) == null) {
                            "mobile.speech.voices.onnx_invalid"
                        }
                    }
                    else -> error("mobile.speech.voices.onnx_profile_unsupported")
                }
            }
            require(version != 0L && graphSeen && standardOpset && metadata["model_type"] == "vits" &&
                metadata["language"] == "Chinese" && !metadata["comment"].isNullOrBlank() &&
                listOf("piper", "coqui", "icefall", "melo").none { metadata.getValue("comment").contains(it, true) } &&
                metadata["frontend"].isNullOrEmpty()) { "mobile.speech.voices.onnx_profile_unsupported" }
            for (key in listOf("sample_rate", "n_speakers", "add_blank", "speaker_id", "version", "jieba", "blank_id",
                "bos_id", "eos_id", "use_eos_bos", "pad_id", "has_g2pw")) {
                metadata[key]?.let { require(it.matches(Regex("0|[1-9][0-9]{0,8}")) && it.toLong() <= Int.MAX_VALUE) {
                    "mobile.speech.voices.metadata_invalid"
                } }
            }
            require(listOf("jieba", "has_g2pw").all { metadata[it] == null || metadata[it] == "0" } &&
                (metadata["add_blank"] == null || metadata["add_blank"] in setOf("0", "1"))) {
                "mobile.speech.voices.onnx_profile_unsupported"
            }
            val rawSpeakers = metadata["n_speakers"]?.toIntOrNull() ?: error("mobile.speech.voices.metadata_invalid")
            val sampleRate = metadata["sample_rate"]?.toIntOrNull() ?: error("mobile.speech.voices.metadata_invalid")
            require(rawSpeakers in 0..1024 && sampleRate in 8000..96000) { "mobile.speech.voices.metadata_invalid" }
            val base = listOf("x" to 7, "x_length" to 7, "noise_scale" to 1, "length_scale" to 1, "noise_scale_w" to 1)
            val names = inputs.map { it.name to it.element }
            require((names == base || names == base + ("sid" to 7) || names == base + ("speaker" to 7)) &&
                (rawSpeakers <= 1 || inputs.size == 6) && outputs.map { it.name to it.element } == listOf("y" to 1) &&
                inputs.withIndex().all { (index, value) ->
                    val dimensions = value.dimensions
                    dimensions != null && dimensions.size == (if (index == 0) 2 else 1) &&
                        dimensions.all { it == null || it > 0L } &&
                        (index < 2 || dimensions == listOf(1L)) && (dimensions[0] == null || dimensions[0] == 1L)
                } && outputs.single().dimensions?.let { it.size == 3 && it.all { dimension -> dimension == null || dimension > 0L } &&
                    (it[0] == null || it[0] == 1L) && it[1] == 1L } == true) {
                "mobile.speech.voices.onnx_signature_invalid"
            }
            return Evidence(maxOf(1, rawSpeakers), sampleRate)
        }
        fun graph(end: Long, depth: Int, top: Boolean = false) {
            var nodes = 0
            message(end, depth) { key, wire, bound -> when (key) {
                1 -> { require(wire == 2); node(bound, depth + 1); nodes++ }
                2, 10 -> string(wire, bound)
                5 -> { require(wire == 2); tensor(bound, depth + 1) }
                11, 12 -> {
                    require(wire == 2)
                    if (top) require((if (key == 11) inputs.size else outputs.size) < if (key == 11) 6 else 1) {
                        "mobile.speech.voices.onnx_signature_invalid"
                    }
                    val value = valueInfo(bound, depth + 1)
                    if (top) (if (key == 11) inputs else outputs).add(value)
                }
                13 -> { require(wire == 2); valueInfo(bound, depth + 1) }
                else -> error("mobile.speech.voices.onnx_profile_unsupported")
            } }
            require(nodes > 0) { "mobile.speech.voices.onnx_invalid" }
        }
        fun node(end: Long, depth: Int) {
            var domain = ""; var op: String? = null
            message(end, depth) { key, wire, bound -> when (key) {
                1, 2, 3, 6 -> string(wire, bound)
                4 -> { require(op == null); op = string(wire, bound) }
                7 -> domain = string(wire, bound)
                5 -> {
                    nested(wire, bound, depth) { field, kind, limit -> when (field) {
                        5, 10 -> { require(kind == 2); tensor(limit, depth + 2) }
                        6, 11 -> { require(kind == 2); graph(limit, depth + 2) }
                        1, 4, 9, 13 -> string(kind, limit)
                        2, 3, 7, 8, 20 -> Unit
                        else -> error("mobile.speech.voices.onnx_profile_unsupported")
                    } }
                }
                else -> error("mobile.speech.voices.onnx_profile_unsupported")
            } }
            require(domain in setOf("", "ai.onnx") && op != null && op!!.matches(Regex("[A-Za-z][A-Za-z0-9]{0,79}"))) {
                "mobile.speech.voices.onnx_custom_op_denied"
            }
        }
        fun tensor(end: Long, depth: Int) {
            message(end, depth) { key, wire, bound -> when (key) {
                13 -> error("mobile.speech.voices.onnx_external_tensor_denied")
                14 -> { require(wire == 0 && number(bound) == 0L) { "mobile.speech.voices.onnx_external_tensor_denied" } }
                in 1..12 -> Unit
                else -> error("mobile.speech.voices.onnx_profile_unsupported")
            } }
        }
        fun valueInfo(end: Long, depth: Int): Signature {
            var name: String? = null; var element = 0
            var dimensions: List<Long?>? = null
            message(end, depth) { key, wire, bound -> when (key) {
                1 -> { require(name == null); name = string(wire, bound) }
                3 -> string(wire, bound)
                2 -> nested(wire, bound, depth) { type, kind, limit ->
                    require(type == 1) { "mobile.speech.voices.onnx_signature_invalid" }
                    nested(kind, limit, depth + 1) { tensor, tk, te -> when (tensor) {
                        1 -> { require(tk == 0 && element == 0); element = number(te).toInt() }
                        2 -> {
                            require(dimensions == null) { "mobile.speech.voices.onnx_signature_invalid" }
                            val values = mutableListOf<Long?>()
                            nested(tk, te, depth + 2) { dimension, dk, de ->
                                require(dimension == 1 && values.size < 16) { "mobile.speech.voices.onnx_signature_invalid" }
                                var size: Long? = null; var symbol: String? = null
                                nested(dk, de, depth + 3) { detail, sk, se -> when (detail) {
                                    1 -> { require(sk == 0 && size == null); size = number(se); require(size!! in 0L..Int.MAX_VALUE.toLong()) }
                                    2 -> { require(symbol == null); symbol = string(sk, se); require(!symbol.isNullOrBlank()) }
                                    3 -> string(sk, se)
                                    else -> error("mobile.speech.voices.onnx_signature_invalid")
                                } }
                                require(size == null || symbol == null) { "mobile.speech.voices.onnx_signature_invalid" }
                                values.add(size)
                            }
                            dimensions = values
                        }
                        else -> error("mobile.speech.voices.onnx_signature_invalid")
                    } }
                }
                else -> error("mobile.speech.voices.onnx_profile_unsupported")
            } }
            require(name != null) { "mobile.speech.voices.onnx_signature_invalid" }
            return Signature(name!!, element, dimensions)
        }
    }
}
