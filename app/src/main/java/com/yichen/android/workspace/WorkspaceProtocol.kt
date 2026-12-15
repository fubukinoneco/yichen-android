package com.yichen.android.workspace

import org.json.JSONArray
import org.json.JSONObject
import java.io.EOFException
import java.io.InputStream
import java.io.OutputStream
import java.net.IDN
import java.net.URI
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.util.UUID

fun interface WorkspaceIdentityPort {
    fun invoke(operation: String, payload: JSONObject): JSONObject
}

class WorkspaceException(
    val code: String,
    val outcomeUnknown: Boolean = false,
    cause: Throwable? = null,
) : RuntimeException(code, cause)

internal data class WorkspaceLocator(val host: String, val port: Int)

internal object WorkspaceProtocol {
    const val CLIENT_VERSION = "yichen.pdi.client.v2"
    const val ALPN = "yichen-control/1"
    const val MAX_FRAME_BYTES = 192 * 1024
    const val CONNECT_TIMEOUT_MS = 5_000
    const val IO_TIMEOUT_MS = 15_000
    const val MAX_ONLINE_TTL_MS = 35L * 60 * 1000
    val CAPABILITIES = listOf(
        "pdi.client_only.v1", "pdi.conversation.v1", "pdi.directory.v1", "pdi.presence.v1",
        "pdi.profile.v1", "pdi.receipt.v1", "pdi.standard_message.v1",
    )
    val OPERATIONS = setOf("directory", "history", "publish", "receipt", "profile", "profile_publish", "pull", "ack", "ai_publish", "ai_receipt", "start_accepting", "stop_accepting",
        "participants", "groups", "group_members", "group_receipt", "event_source", "relay_scopes", "scope_status", WorkspaceOriginProtocol.ROSTER_OPERATION, WorkspaceOriginProtocol.KEEPALIVE_OPERATION, WorkspaceOriginProtocol.LIVE_POLL_OPERATION) + WorkspaceContentProtocol.operations + WorkspaceFilesProtocol.operations + OnlineSessionProtocol.operations + WorkspacePresentationProtocol.operations
    val MUTATIONS = setOf("publish", "profile_publish", "ack", "ai_publish", "start_accepting", "stop_accepting", "content_ai_publish_v1", "content_publish_v1", "file_publish_v1") + OnlineSessionProtocol.mutations
    fun version() = JSONObject().put("major", 0).put("minor", 1)
    fun id() = UUID.randomUUID().toString().replace("-", "")
    fun fail(code: String = "protocol_invalid"): Nothing = throw WorkspaceException("workspace.$code")

    fun text(value: JSONObject, key: String, limit: Int = 256): String {
        val result = value.opt(key)
        if (result !is String || result.isEmpty() || result.length > limit || result.any { it.code < 32 }) fail()
        return result
    }

    fun integer(value: JSONObject, key: String): Long {
        val number = value.opt(key)
        if (number !is Int && number !is Long) fail()
        return (number as Number).toLong()
    }

    fun requireVersion(value: JSONObject) {
        if (integer(value, "major") != 0L || integer(value, "minor") != 1L) fail("incompatible")
    }

    fun capabilities(array: JSONArray, clientVersion: String = CLIENT_VERSION): List<String> {
        if (array.length() > 32) fail("incompatible")
        val result = (0 until array.length()).map { index ->
            val item = array.opt(index)
            if (item !is String || !item.matches(Regex("[a-z][a-z0-9_.]{0,127}"))) fail("incompatible")
            item
        }
        if (result != WorkspaceOriginProtocol.capabilities(clientVersion)) fail("incompatible")
        return result
    }

    fun locator(raw: String): WorkspaceLocator {
        if (raw.length !in 1..512 || raw.any { it.code <= 32 || it == '\\' || it == '%' }) fail("locator_invalid")
        val uri = try { URI(raw) } catch (_: Exception) { fail("locator_invalid") }
        if (uri.scheme != "https" || uri.rawUserInfo != null || uri.rawQuery != null || uri.rawFragment != null ||
            uri.rawPath !in listOf("", "/") || uri.port !in 1..65535 || uri.host.isNullOrBlank()) fail("locator_invalid")
        val host = uri.host.removePrefix("[").removeSuffix("]").lowercase()
        if (host == "localhost" || host.endsWith(".localhost") || host == "::" || host == "::1" || host.startsWith("127.")) fail("locator_forbidden")
        if (!host.contains(':')) {
            if (host.all { it.isDigit() || it == '.' }) {
                val parts = host.split('.')
                if (parts.size != 4 || parts.any { it.isEmpty() || it.length > 3 || it.toIntOrNull() !in 0..255 || (it.length > 1 && it[0] == '0') }) fail("locator_invalid")
                val first = parts[0].toInt()
                if (first == 0 || first == 127 || first >= 224 || host == "255.255.255.255") fail("locator_forbidden")
            } else {
                val ascii = try { IDN.toASCII(host, IDN.USE_STD3_ASCII_RULES) } catch (_: Exception) { fail("locator_invalid") }
                if (ascii != host || host.length > 253 || host.split('.').any {
                    it.isEmpty() || it.length > 63 || !it.matches(Regex("[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"))
                }) fail("locator_invalid")
            }
        }
        return WorkspaceLocator(host, uri.port)
    }

    fun encodeFrame(value: JSONObject): ByteArray {
        val raw = value.toString().toByteArray(Charsets.UTF_8)
        if (raw.isEmpty() || raw.size > MAX_FRAME_BYTES) fail("frame_too_large")
        return ByteBuffer.allocate(raw.size + 4).putInt(raw.size).put(raw).array()
    }

    fun writeFrame(output: OutputStream, frame: ByteArray) {
        output.write(frame)
        output.flush()
    }

    internal fun encodeFrozenSessionFrame(messageId: String, requestJson: String): ByteArray {
        if (!messageId.matches(Regex("[0-9a-f]{32}"))) fail("request_invalid")
        StrictJson(requestJson).validate()
        try { JSONObject(requestJson) } catch (_: Exception) { fail("request_invalid") }
        val wire = "{\"schema_version\":1,\"message_id\":\"$messageId\",\"request\":{\"kind\":\"session\",\"request\":" + requestJson + "}}"
        val raw = try {
            val encoded = Charsets.UTF_8.newEncoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).encode(java.nio.CharBuffer.wrap(wire))
            ByteArray(encoded.remaining()).also(encoded::get)
        } catch (_: Exception) { fail("request_invalid") }
        if (raw.isEmpty() || raw.size > MAX_FRAME_BYTES) fail("frame_too_large")
        return ByteBuffer.allocate(raw.size + 4).putInt(raw.size).put(raw).array()
    }

    fun readFrame(input: InputStream, beforeRead: () -> Unit = {}): JSONObject {
        fun exact(size: Int): ByteArray {
            val bytes = ByteArray(size)
            var offset = 0
            while (offset < size) {
                beforeRead()
                val count = input.read(bytes, offset, size - offset)
                if (count < 0) throw EOFException("workspace.frame_truncated")
                if (count == 0) fail("frame_invalid")
                offset += count
            }
            return bytes
        }
        val length = ByteBuffer.wrap(exact(4)).int
        if (length <= 0 || length > MAX_FRAME_BYTES) fail("frame_too_large")
        val raw = exact(length)
        val text = try {
            Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(raw)).toString()
        } catch (_: Exception) { fail("frame_invalid") }
        StrictJson(text).validate()
        return try { JSONObject(text) } catch (_: Exception) { fail("frame_invalid") }
    }

    fun envelope(messageId: String, request: JSONObject) = JSONObject()
        .put("schema_version", 1).put("message_id", messageId).put("request", request)

    fun unwrap(value: JSONObject, messageId: String): JSONObject {
        if (integer(value, "schema_version") != 1L || text(value, "message_id") != messageId) fail()
        return value.optJSONObject("response") ?: fail()
    }

    fun sha256(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    fun canonical(value: Any?): String = when (value) {
        null, JSONObject.NULL -> "null"
        is JSONObject -> value.keys().asSequence().toList().sortedWith(::compareUtf8).joinToString(",", "{", "}") {
            canonicalString(it) + ":" + canonical(value.get(it))
        }
        is JSONArray -> (0 until value.length()).joinToString(",", "[", "]") { canonical(value.get(it)) }
        is String -> canonicalString(value)
        is Boolean -> value.toString()
        is Byte, is Short, is Int, is Long -> value.toString()
        else -> fail("request_invalid")
    }

    // PDI fingerprints use Serde's compact UTF-8 strings, not JSONObject's
    // JavaScript-safe extra escapes. Credential/proof serialization is separate.
    private fun canonicalString(value: String): String {
        val result=StringBuilder(value.length+2).append('"')
        val digits="0123456789abcdef"
        var index=0
        while(index<value.length) {
            val character=value[index]
            when(character) {
                '"' -> result.append("\\\"")
                '\\' -> result.append("\\\\")
                '\b' -> result.append("\\b")
                '\u000c' -> result.append("\\f")
                '\n' -> result.append("\\n")
                '\r' -> result.append("\\r")
                '\t' -> result.append("\\t")
                else -> when {
                    character.code<32 -> result.append("\\u00").append(digits[character.code/16]).append(digits[character.code%16])
                    Character.isHighSurrogate(character) -> {
                        if(index+1>=value.length || !Character.isLowSurrogate(value[index+1])) fail("request_invalid")
                        result.append(character).append(value[++index])
                    }
                    Character.isLowSurrogate(character) -> fail("request_invalid")
                    else -> result.append(character)
                }
            }
            index++
        }
        return result.append('"').toString()
    }

    internal fun compareUtf8(left: String, right: String): Int {
        val a=left.toByteArray(Charsets.UTF_8)
        val b=right.toByteArray(Charsets.UTF_8)
        for(index in 0 until minOf(a.size,b.size)) {
            val result=(a[index].toInt() and 255).compareTo(b[index].toInt() and 255)
            if(result!=0) return result
        }
        return a.size.compareTo(b.size)
    }

    fun validateResult(operation: String, request: JSONObject, data: JSONObject, clientVersion: String = CLIENT_VERSION) {
        if (operation in WorkspacePresentationProtocol.operations) {
            WorkspacePresentationProtocol.result(operation, request, data, clientVersion); return
        }
        if (operation in OnlineSessionProtocol.operations) {
            if (operation == "session_list") OnlineSessionProtocol.page(request, data, "personal", null)
            else OnlineSessionProtocol.receipt(operation, request, data, "personal", null)
            return
        }
        if (operation in WorkspaceFilesProtocol.operations) {
            WorkspaceFilesProtocol.result(operation, request, data, clientVersion); return
        }
        if (operation in WorkspaceContentProtocol.operations) {
            WorkspaceContentProtocol.result(operation, request, data, clientVersion)
            return
        }
        if (operation !in OPERATIONS) fail("operation_unsupported")
        WorkspaceOriginProtocol.capabilities(clientVersion)
        if (operation == WorkspaceOriginProtocol.LIVE_POLL_OPERATION) {
            WorkspaceOriginProtocol.livePollResult(request, data)
            return
        }
        if (WorkspaceOriginProtocol.handles(clientVersion, operation)) {
            WorkspaceOriginProtocol.validateResult(operation, request, data)
            return
        }
        if (operation in setOf("event_source", "relay_scopes", "scope_status", WorkspaceOriginProtocol.ROSTER_OPERATION,
                WorkspaceOriginProtocol.KEEPALIVE_OPERATION)) fail("operation_unsupported")
        fun items(name: String): JSONArray {
            val array = data.optJSONArray(name) ?: fail()
            if (array.length() > 40) fail("capacity_exceeded")
            return array
        }
        fun cursor() { if (!data.has("next_cursor") || (!data.isNull("next_cursor") && data.opt("next_cursor") !is String)) fail() }
        fun author(value: JSONObject) {
            text(value, "actor_id"); text(value, "display_name", 128)
            if (text(value, "actor_kind") !in setOf("human", "ai")) fail()
            text(value, "source_device_id"); text(value, "source_workspace_id")
        }
        fun message(value: JSONObject) {
            text(value, "message_id");text(value, "conversation_id")
            val reply = WorkspacePresentationProtocol.replyId(value)
            if (reply != null && (clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION || reply == value.opt("message_id"))) fail()
            val body = value.opt("body")
            if (body !is String || body.length > 4000 || body.toByteArray(Charsets.UTF_8).size > 16000) fail()
            if (integer(value, "created_at_ms") <= 0) fail()
            author(value.optJSONObject("author") ?: fail())
        }
        when (operation) {
            "participants", "groups", "group_members", "group_receipt" ->
                WorkspaceGroups.validateResult(operation, request, data)
            "directory" -> {
                text(data,"public_conversation_id");text(data,"directory_revision")
                val contacts=items("contacts");val seen=HashSet<String>()
                for (i in 0 until contacts.length()) {
                    val contact=contacts.optJSONObject(i) ?: fail()
                    if (text(contact,"actor_kind") != "ai") fail()
                    val key=listOf(text(contact,"source_device_id"),text(contact,"source_workspace_id"),text(contact,"actor_id")).joinToString(":")
                    if (!seen.add(key)) fail()
                    text(contact,"display_name",128);text(contact,"conversation_id");text(contact,"profile_revision")
                    if (clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION) {
                        if (!contact.has("source_connection")) fail()
                        if (!contact.isNull("source_connection")) WorkspaceOriginProtocol.connectionObservation(
                            contact.optJSONObject("source_connection") ?: fail())
                    }
                    contact.optJSONObject("source_presence")?.let {presence ->
                        text(presence,"handshake_id")
                        if(integer(presence,"accepted_online_until_unix_ms")<=0 || integer(presence,"source_now_unix_ms")<=0) fail()
                    }
                }
                cursor()
            }
            "history" -> {
                val messages=items("messages")
                for (i in 0 until messages.length()) {
                    val value=messages.optJSONObject(i) ?: fail();message(value)
                    if (text(value,"conversation_id") != text(request,"conversation_id")) fail()
                }
                cursor()
            }
            "publish", "receipt" -> {
                if (text(data,"mutation_id") != text(request,"mutation_id")) fail()
                when (text(data,"status")) {
                    "published" -> {
                        val value=data.optJSONObject("message") ?: fail();message(value)
                        if (text(value,"mutation_id") != text(request,"mutation_id")) fail()
                        if (operation == "publish" && text(value,"conversation_id") != text(request,"conversation_id")) fail()
                        if (operation == "publish" && WorkspacePresentationProtocol.replyId(value) != WorkspacePresentationProtocol.replyId(request)) fail()
                        request.optJSONObject("author")?.let {snapshot ->
                            val actual=value.getJSONObject("author")
                            for(key in listOf("actor_id","actor_kind","source_device_id","source_workspace_id")) {
                                if(text(snapshot,key)!=text(actual,key)) fail("author_mismatch")
                            }
                        }
                    }
                    "not_found", "pending" -> if (operation == "publish") fail()
                    else -> fail()
                }
            }
            "profile" -> {
                for(key in listOf("actor_id","source_device_id","source_workspace_id")) {
                    if(text(data,key)!=text(request,key)) fail("source_mismatch")
                }
                text(data,"revision")
                if (data.optBoolean("not_modified", false)) {
                    if (data.get("revision") != request.opt("revision")) fail()
                } else {text(data,"display_name",128);if(!data.has("avatar_data_url")) fail()}
            }
            "profile_publish" -> {
                if(data.opt("registered")!=true || text(data,"revision")!=text(request,"revision")) fail()
                text(data,"actor_id");text(data,"source_device_id");text(data,"source_workspace_id")
            }
            "pull" -> {
                val events=items("events");val ids=HashSet<String>()
                for(i in 0 until events.length()) {
                    val event=events.optJSONObject(i) ?: fail()
                    if(!ids.add(text(event,"event_id"))) fail()
                    val actor=event.optJSONObject("actor") ?: fail()
                    if(text(actor,"kind") !in setOf("user","bot")) fail()
                    text(actor,"account_id");text(actor,"display_name",128)
                    val conversation=event.optJSONObject("conversation") ?: fail()
                    text(conversation,"id");if(text(conversation,"kind") !in setOf("direct","group")) fail()
                    val body=event.opt("text")
                    if(body !is String || body.length>4000 || body.toByteArray(Charsets.UTF_8).size>16000 || integer(event,"timestamp_ms")<=0) fail()
                }
                cursor()
            }
            "ack" -> {
                val acknowledged=data.optJSONArray("acknowledged_event_ids") ?: fail()
                val expected=request.optJSONArray("event_ids") ?: fail()
                val allowed=(0 until expected.length()).map {expected.getString(it)}.toSet()
                if(acknowledged.length()>40) fail()
                val seen=HashSet<String>()
                for(i in 0 until acknowledged.length()) {val id=acknowledged.getString(i);if(id !in allowed || !seen.add(id)) fail()}
            }
            "ai_publish", "ai_receipt" -> {
                if(text(data,"publication_id") != text(request,"publication_id")) fail()
                when(text(data,"status")) {
                    "published" -> {
                        for(key in listOf("receipt_id","source_workspace_id","source_device_id","event_id","conversation_id","output_sha256")) text(data,key)
                        if(operation=="ai_publish") for(key in listOf("event_id","conversation_id","output_sha256")) {
                            if(text(data,key)!=text(request,key)) fail("receipt_mismatch")
                        }
                    }
                    "pending", "not_found" -> if(operation=="ai_publish") fail()
                    else -> fail()
                }
            }
            "start_accepting" -> if(data.opt("accepting") != true) fail()
            "stop_accepting" -> if(data.opt("accepting") != false) fail()
        }
    }

    fun validateRequest(operation:String,payload:JSONObject,clientVersion:String=CLIENT_VERSION) {
        WorkspaceOriginProtocol.capabilities(clientVersion)
        if (operation in WorkspacePresentationProtocol.operations) {
            WorkspacePresentationProtocol.request(operation, payload, clientVersion); return
        }
        if (operation in OnlineSessionProtocol.operations) {
            OnlineSessionProtocol.request(operation, payload, "personal")
            return
        }
        if (operation in WorkspaceFilesProtocol.operations) {
            WorkspaceFilesProtocol.request(operation, payload, clientVersion); return
        }
        if (operation in WorkspaceContentProtocol.operations) {
            WorkspaceContentProtocol.request(operation, payload, clientVersion)
            return
        }
        if (operation == WorkspaceOriginProtocol.LIVE_POLL_OPERATION) {
            WorkspaceOriginProtocol.livePollRequest(payload)
            return
        }
        if (WorkspaceOriginProtocol.handles(clientVersion, operation)) {
            WorkspaceOriginProtocol.validateRequest(operation, payload)
            return
        }
        val fields=when(operation) {
            "directory","pull","participants","groups" -> setOf("cursor","limit")
            "history","group_members" -> setOf("conversation_id","cursor","limit")
            "group_receipt" -> setOf("mutation_id","expected_request_fingerprint")
            "publish" -> setOf("conversation_id","mutation_id","body","author","reply_to_message_id")
            "receipt" -> setOf("mutation_id")
            "profile" -> setOf("actor_id","revision","source_device_id","source_workspace_id")
            "profile_publish" -> setOf("revision","display_name","avatar_data_url")
            "ack" -> setOf("event_ids")
            "ai_publish" -> setOf("publication_id","event_id","conversation_id","output","output_sha256")
            "ai_receipt" -> setOf("publication_id")
            "start_accepting", "stop_accepting" -> setOf("accepting")
            else -> fail("operation_unsupported")
        }
        if(payload.keys().asSequence().any {it !in fields}) fail("request_invalid")
        when(operation) {
            "participants","groups","group_members","group_receipt" ->
                WorkspaceGroups.validateRequest(operation, payload)
            "directory","history","pull" -> {
                if(integer(payload,"limit") !in 1..40 || (payload.has("cursor") && !payload.isNull("cursor") && payload.opt("cursor") !is String)) fail("request_invalid")
                if(operation=="history") text(payload,"conversation_id")
            }
            "publish" -> {
                text(payload,"conversation_id");text(payload,"mutation_id")
                if (WorkspacePresentationProtocol.replyId(payload) != null && clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION) fail("operation_unsupported")
                val body=payload.opt("body")
                if(body !is String || body.isBlank() || body.length>4000 || body.toByteArray(Charsets.UTF_8).size>16000) fail("request_invalid")
                val author=payload.optJSONObject("author") ?: fail("request_invalid")
                for(key in listOf("actor_id","actor_kind","display_name","source_device_id","source_workspace_id")) text(author,key)
                if(author.getString("actor_kind")!="human" || !author.has("avatar_data_url")) fail("request_invalid")
            }
            "receipt" -> text(payload,"mutation_id")
            "profile" -> {
                text(payload,"actor_id");text(payload,"source_device_id");text(payload,"source_workspace_id")
                if(!payload.has("revision")) fail("request_invalid")
            }
            "profile_publish" -> {
                text(payload,"revision");text(payload,"display_name",128)
                if(!payload.has("avatar_data_url") || (!payload.isNull("avatar_data_url") && payload.opt("avatar_data_url") !is String)) fail("request_invalid")
            }
            "ack" -> {
                val ids=payload.optJSONArray("event_ids") ?: fail("request_invalid")
                if(ids.length() !in 1..40) fail("request_invalid")
                val seen=HashSet<String>()
                for(i in 0 until ids.length()) {val id=ids.opt(i);if(id !is String || id.isEmpty() || id.length>256 || !seen.add(id)) fail("request_invalid")}
            }
            "ai_publish" -> {
                text(payload,"publication_id");text(payload,"event_id");text(payload,"conversation_id")
                if(!text(payload,"output_sha256").matches(Regex("[0-9a-f]{64}"))) fail("request_invalid")
                if(payload.optJSONObject("output")==null) fail("request_invalid")
            }
            "ai_receipt" -> text(payload,"publication_id")
            "start_accepting" -> if(payload.opt("accepting")!=true) fail("request_invalid")
            "stop_accepting" -> if(payload.opt("accepting")!=false) fail("request_invalid")
        }
    }

    // JSONObject is permissive; reject duplicate keys, non-JSON syntax and deep input first.
    private class StrictJson(private val source: String) {
        private var offset=0
        private var nodes=0
        private fun invalid():Nothing=fail("frame_invalid")
        private fun whitespace() {while(offset<source.length && source[offset] in " \t\r\n") offset++}
        private fun expect(c:Char) {whitespace();if(offset>=source.length || source[offset++]!=c) invalid()}
        fun validate() {whitespace();if(source.getOrNull(offset)!='{') invalid();value(0);whitespace();if(offset!=source.length) invalid()}
        private fun value(depth:Int) {
            if(depth>32 || ++nodes>16_384) invalid()
            whitespace()
            when(source.getOrNull(offset)) {
                '{' -> {
                    offset++;whitespace();val keys=HashSet<String>()
                    if(source.getOrNull(offset)=='}') {offset++;return}
                    while(true) {
                        whitespace();if(source.getOrNull(offset)!='"') invalid()
                        val key=string();if(!keys.add(key)) invalid();expect(':');value(depth+1);whitespace()
                        when(source.getOrNull(offset++)) {'}'->return;','->Unit;else->invalid()}
                    }
                }
                '[' -> {
                    offset++;whitespace();if(source.getOrNull(offset)==']') {offset++;return}
                    while(true) {value(depth+1);whitespace();when(source.getOrNull(offset++)) {']'->return;','->Unit;else->invalid()}}
                }
                '"' -> string()
                't' -> literal("true")
                'f' -> literal("false")
                'n' -> literal("null")
                '-', in '0'..'9' -> number()
                else -> invalid()
            }
        }
        private fun literal(text:String) {if(!source.startsWith(text,offset)) invalid();offset+=text.length}
        private fun number() {
            val start=offset
            if(source.getOrNull(offset)=='-') offset++
            if(source.getOrNull(offset)=='0') offset++ else {
                if(source.getOrNull(offset) !in '1'..'9') invalid()
                while(source.getOrNull(offset) in '0'..'9') offset++
            }
            if(source.getOrNull(offset)=='.') {offset++;if(source.getOrNull(offset) !in '0'..'9') invalid();while(source.getOrNull(offset) in '0'..'9') offset++}
            if(source.getOrNull(offset) in listOf('e','E')) {
                offset++;if(source.getOrNull(offset) in listOf('+','-')) offset++
                if(source.getOrNull(offset) !in '0'..'9') invalid();while(source.getOrNull(offset) in '0'..'9') offset++
            }
            if(offset-start>128) invalid()
        }
        private fun string():String {
            expect('"');val output=StringBuilder()
            while(offset<source.length) {
                val c=source[offset++]
                when {
                    c=='"' -> {
                        val value=output.toString();var index=0
                        while(index<value.length) {
                            val character=value[index++]
                            if(character.isHighSurrogate()) {if(index>=value.length || !value[index++].isLowSurrogate()) invalid()}
                            else if(character.isLowSurrogate()) invalid()
                        }
                        return value
                    }
                    c.code<32 -> invalid()
                    c=='\\' -> {
                        when(val escaped=source.getOrNull(offset++)) {
                            '"','\\','/' -> output.append(escaped)
                            'b' -> output.append('\b')
                            'f' -> output.append('\u000c')
                            'n' -> output.append('\n')
                            'r' -> output.append('\r')
                            't' -> output.append('\t')
                            'u' -> {
                                if(offset+4>source.length) invalid()
                                val code=source.substring(offset,offset+4).toIntOrNull(16) ?: invalid()
                                offset+=4;output.append(code.toChar())
                            }
                            else -> invalid()
                        }
                    }
                    else -> output.append(c)
                }
            }
            invalid()
        }
    }
}
