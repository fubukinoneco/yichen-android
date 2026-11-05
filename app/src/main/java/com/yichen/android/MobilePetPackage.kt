package com.yichen.android

import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.io.RandomAccessFile
import java.util.zip.CRC32
import java.util.zip.ZipFile

/** The native desktop two-file v2 contract, transported as a passive Android ZIP. */
internal object MobilePetPackage {
    const val WIDTH = 1536
    const val HEIGHT = 2288
    const val CELL_WIDTH = 192
    const val CELL_HEIGHT = 208
    const val MAX_ATLAS_BYTES = 32L * 1024 * 1024
    const val MAX_MANIFEST_BYTES = 64 * 1024
    const val MAX_ARCHIVE_BYTES = 34L * 1024 * 1024
    val names = setOf("pet.json", "spritesheet.webp")
    val usedColumns = intArrayOf(6, 8, 8, 4, 5, 8, 6, 6, 6, 8, 8)
    private val idPattern = Regex("[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?")
    data class Manifest(val id: String, val displayName: String, val description: String)
    data class Material(val manifest: Manifest, val manifestBytes: Long, val manifestSha256: String,
        val atlasBytes: Long, val atlasSha256: String)
    private data class ZipPart(val size: Long, val crc: Long, val start: Long, val end: Long)

    fun validId(value: String) = value.matches(idPattern)
    fun validText(value: String, maximum: Int): Boolean = value.trim().isNotEmpty() &&
        value.codePointCount(0, value.length) <= maximum && value.codePoints().allMatch {
            !Character.isISOControl(it) && it !in 0xd800..0xdfff && it !in 0x202a..0x202e && it !in 0x2066..0x2069
        }

    fun manifest(bytes: ByteArray): Manifest {
        require(bytes.isNotEmpty() && bytes.size <= MAX_MANIFEST_BYTES) { "mobile.pet.manifest_invalid" }
        val value = TtsVoicePackage.strictJson(bytes)
        require(value.keys().asSequence().toSet() == setOf("id", "displayName", "description",
            "spriteVersionNumber", "spritesheetPath") && value.opt("spriteVersionNumber") == 2 &&
            value.opt("spritesheetPath") == "spritesheet.webp" && value.opt("id") is String &&
            value.opt("displayName") is String && value.opt("description") is String) { "mobile.pet.manifest_invalid" }
        return Manifest(value.getString("id"), value.getString("displayName"), value.getString("description")).also {
            require(validId(it.id) && validText(it.displayName, 80) && validText(it.description, 500)) {
                "mobile.pet.manifest_invalid"
            }
        }
    }

    private fun auditZip(file: File): Map<String, ZipPart> = RandomAccessFile(file, "r").use { input ->
        fun u16() = java.lang.Short.toUnsignedInt(java.lang.Short.reverseBytes(input.readShort()))
        fun u32() = java.lang.Integer.toUnsignedLong(Integer.reverseBytes(input.readInt()))
        val length = input.length()
        require(length in 22..MAX_ARCHIVE_BYTES) { "mobile.pet.archive_invalid" }
        input.seek(length - 22)
        require(u32() == 0x06054b50L && u16() == 0 && u16() == 0 && u16() == 2 && u16() == 2) {
            "mobile.pet.archive_invalid"
        }
        val directorySize = u32(); val directory = u32()
        require(u16() == 0 && directorySize <= 2048 && directory + directorySize == length - 22) {
            "mobile.pet.archive_invalid"
        }
        input.seek(directory)
        val parts = linkedMapOf<String, ZipPart>()
        repeat(2) {
            require(u32() == 0x02014b50L) { "mobile.pet.archive_invalid" }
            u16(); val needed = u16(); val flags = u16(); val method = u16()
            input.skipBytes(4)
            val crc = u32(); val compressed = u32(); val size = u32()
            val nameSize = u16(); val extra = u16(); val comment = u16(); val disk = u16()
            input.skipBytes(2)
            val attributes = u32(); val offset = u32()
            val mode = ((attributes ushr 16) and 0xf000).toInt()
            require(needed <= 20 && flags and 0x0808.inv() == 0 && method in setOf(0, 8) &&
                nameSize in 1..32 && extra == 0 && comment == 0 && disk == 0 && compressed > 0 &&
                compressed <= MAX_ARCHIVE_BYTES && size > 0 && offset < directory &&
                (mode == 0 || mode == 0x8000) && attributes and 0x10 == 0L) { "mobile.pet.archive_invalid" }
            val name = ByteArray(nameSize).also { input.readFully(it) }.toString(Charsets.US_ASCII)
            require(name in names && name !in parts && size <= (if (name == "pet.json") MAX_MANIFEST_BYTES.toLong() else MAX_ATLAS_BYTES)) {
                "mobile.pet.archive_path_or_limit"
            }
            val next = input.filePointer
            input.seek(offset)
            require(u32() == 0x04034b50L && u16() == needed && u16() == flags && u16() == method) {
                "mobile.pet.archive_invalid"
            }
            input.skipBytes(4)
            val localCrc = u32(); val localCompressed = u32(); val localSize = u32()
            require(u16() == nameSize && u16() == 0 &&
                (flags and 8 != 0 && localCrc == 0L && localCompressed == 0L && localSize == 0L ||
                    flags and 8 == 0 && localCrc == crc && localCompressed == compressed && localSize == size)) {
                "mobile.pet.archive_invalid"
            }
            require(ByteArray(nameSize).also { input.readFully(it) }.toString(Charsets.US_ASCII) == name &&
                input.filePointer + compressed <= directory) { "mobile.pet.archive_invalid" }
            input.seek(input.filePointer + compressed)
            if (flags and 8 != 0) {
                var descriptorCrc = u32()
                if (descriptorCrc == 0x08074b50L) descriptorCrc = u32()
                require(descriptorCrc == crc && u32() == compressed && u32() == size) { "mobile.pet.archive_invalid" }
            }
            require(input.filePointer <= directory) { "mobile.pet.archive_invalid" }
            parts[name] = ZipPart(size, crc, offset, input.filePointer)
            input.seek(next)
        }
        require(parts.keys == names && input.filePointer == directory + directorySize) { "mobile.pet.archive_invalid" }
        val ordered = parts.values.sortedBy { it.start }
        require(ordered.first().start == 0L && ordered[0].end == ordered[1].start && ordered.last().end == directory) {
            "mobile.pet.archive_invalid"
        }
        parts
    }

    fun unpack(archive: File, target: File, current: () -> Boolean): Material {
        val parts = auditZip(archive)
        require(target.isDirectory && target.canonicalFile == target.absoluteFile && target.listFiles()?.isEmpty() == true) {
            "mobile.pet.staging_invalid"
        }
        val measured = linkedMapOf<String, BoundedAttachmentCopy.Result>()
        ZipFile(archive).use { zip ->
            require(zip.entries().asSequence().map { it.name }.toList().let { it.size == 2 && it.toSet() == names }) {
                "mobile.pet.archive_invalid"
            }
            for (name in names) {
                check(current()) { "mobile.pet.scope_changed" }
                val definition = parts.getValue(name)
                val entry = zip.getEntry(name)
                require(!entry.isDirectory && entry.size == definition.size && entry.crc == definition.crc) {
                    "mobile.pet.archive_invalid"
                }
                val output = File(target, name)
                require(output.createNewFile() && output.canonicalFile == output.absoluteFile) { "mobile.pet.staging_invalid" }
                val crc = CRC32()
                measured[name] = zip.getInputStream(entry).use { raw ->
                    val source = object : java.io.FilterInputStream(raw) {
                        override fun read(buffer: ByteArray, offset: Int, count: Int): Int =
                            super.read(buffer, offset, count).also { if (it > 0) crc.update(buffer, offset, it) }
                    }
                    FileOutputStream(output).use { sink ->
                        BoundedAttachmentCopy.copy(source, sink, definition.size, current).also { sink.fd.sync() }
                    }
                }.also { require(it.bytes == definition.size && crc.value == definition.crc) { "mobile.pet.archive_invalid" } }
            }
        }
        val manifest = manifest(File(target, "pet.json").readBytes())
        webpDimensions(File(target, "spritesheet.webp"))
        return Material(manifest, measured.getValue("pet.json").bytes, measured.getValue("pet.json").sha256,
            measured.getValue("spritesheet.webp").bytes, measured.getValue("spritesheet.webp").sha256)
    }

    /** Reject renamed PNG, animation and malformed RIFF before asking the bounded Android decoder. */
    fun webpDimensions(file: File): Pair<Int, Int> = RandomAccessFile(file, "r").use { input ->
        fun ascii(count: Int) = ByteArray(count).also { input.readFully(it) }.toString(Charsets.US_ASCII)
        fun u32() = java.lang.Integer.toUnsignedLong(Integer.reverseBytes(input.readInt()))
        fun u24() = input.readUnsignedByte() or (input.readUnsignedByte() shl 8) or (input.readUnsignedByte() shl 16)
        val length = input.length()
        require(length in 30..MAX_ATLAS_BYTES && ascii(4) == "RIFF" && u32() + 8 == length && ascii(4) == "WEBP") {
            "mobile.pet.atlas_invalid"
        }
        var dimensions: Pair<Int, Int>? = null
        var imageCount = 0
        while (input.filePointer < length) {
            require(length - input.filePointer >= 8) { "mobile.pet.atlas_invalid" }
            val type = ascii(4); val size = u32(); val dataStart = input.filePointer
            val end = dataStart + size + (size and 1)
            require(size > 0 && end <= length && type !in setOf("ANIM", "ANMF")) { "mobile.pet.atlas_invalid" }
            when (type) {
                "VP8X" -> {
                    require(size == 10L && dimensions == null && imageCount == 0 && input.readUnsignedByte() and 0x02 == 0) {
                        "mobile.pet.atlas_invalid"
                    }
                    require(input.readUnsignedByte() == 0 && input.readUnsignedByte() == 0 && input.readUnsignedByte() == 0)
                    dimensions = (u24() + 1) to (u24() + 1)
                }
                "VP8L" -> {
                    require(size >= 5 && ++imageCount == 1 && input.readUnsignedByte() == 0x2f) { "mobile.pet.atlas_invalid" }
                    val bits = u32()
                    require(bits ushr 29 == 0L) { "mobile.pet.atlas_invalid" }
                    val actual = ((bits and 0x3fff) + 1).toInt() to (((bits ushr 14) and 0x3fff) + 1).toInt()
                    require(dimensions == null || dimensions == actual) { "mobile.pet.atlas_invalid" }
                    dimensions = actual
                }
                "VP8 " -> {
                    require(size >= 10 && ++imageCount == 1) { "mobile.pet.atlas_invalid" }
                    input.skipBytes(3)
                    require(input.readUnsignedByte() == 0x9d && input.readUnsignedByte() == 1 && input.readUnsignedByte() == 0x2a)
                    val w = java.lang.Short.toUnsignedInt(java.lang.Short.reverseBytes(input.readShort())) and 0x3fff
                    val h = java.lang.Short.toUnsignedInt(java.lang.Short.reverseBytes(input.readShort())) and 0x3fff
                    require(dimensions == null || dimensions == (w to h)) { "mobile.pet.atlas_invalid" }
                    dimensions = w to h
                }
                else -> require(type in setOf("ALPH", "ICCP", "EXIF", "XMP ")) { "mobile.pet.atlas_invalid" }
            }
            input.seek(end)
        }
        require(input.filePointer == length && imageCount == 1 && dimensions == (WIDTH to HEIGHT)) {
            "mobile.pet.atlas_dimensions_invalid"
        }
        checkNotNull(dimensions)
    }
}
