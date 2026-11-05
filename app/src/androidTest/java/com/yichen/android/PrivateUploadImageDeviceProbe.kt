package com.yichen.android

import android.app.Instrumentation
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.os.Looper
import android.os.Process
import android.system.ErrnoException
import android.system.Os
import android.system.OsConstants
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.file.Files
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Synthetic private files + actual native port; not Core, picker or model authorization evidence. */
internal object PrivateUploadImageDeviceProbe {
    private data class Owned(val path: File, val device: Long, val inode: Long, val type: Int)

    fun run(instrumentation: Instrumentation, activity: MainActivity, fixtureRoot: File): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper())
        val context = instrumentation.targetContext
        val base = context.filesDir.canonicalFile
        val root = fixtureRoot.absoluteFile
        check(root == root.canonicalFile && root.name == "private-image" &&
            root.toPath().startsWith(File(base, "component-validation").toPath()) && !exists(root))
        var parent = requireNotNull(root.parentFile)
        while (true) {
            val stat = Os.lstat(parent.path)
            check(OsConstants.S_ISDIR(stat.st_mode) && stat.st_uid == Process.myUid())
            if (parent == base) break
            check(parent.toPath().startsWith(base.toPath()))
            parent = requireNotNull(parent.parentFile)
        }
        val owner = activity.javaClass.getDeclaredField("owner").apply { isAccessible = true }.get(activity)
        val sessionField = owner.javaClass.getDeclaredField("deviceReadSession").apply { isAccessible = true }
        val identityMethod = owner.javaClass.getDeclaredMethod("currentIdentity").apply { isAccessible = true }
        fun identity(): JSONObject {
            val value = AtomicReference<JSONObject>()
            instrumentation.runOnMainSync { value.set(identityMethod.invoke(owner) as JSONObject) }
            return requireNotNull(value.get())
        }
        val initial = identity()
        check(initial.optBoolean("authenticated") && initial.optBoolean("formal_ready") &&
            !initial.optBoolean("backup_confirmation_required"))
        val session = initial.getString("auth_session_id")
        val generation = initial.getLong("generation")
        check(session.isNotBlank() && generation > 0 && sessionField.get(owner) == session)
        // Only observe Main's existing volatile identity binding; never change its actual native port.
        val port = MobileDeviceReadPort(context, authenticated = { sessionField.get(owner) == session },
            identitySession = { sessionField.get(owner) as? String ?: "" })
        val owned = ArrayList<Owned>()
        val checks = JSONArray()
        val report = JSONObject().put("test_only", true).put("scope", "synthetic_private_native_read_only")
            .put("paid_calls", 0).put("network_calls", 0).put("core_authority_fabricated", false)
            .put("core_business_authority_verified", false).put("picker_verified", false)
            .put("model_projection_verified", false).put("checks", checks).put("root_cleaned", false)
        var phase = "root_creation"
        fun remember(path: File) {
            check(path.toPath().startsWith(root.toPath()) && owned.size < 32)
            val stat = Os.lstat(path.path)
            check(stat.st_uid == Process.myUid())
            owned.add(Owned(path, stat.st_dev, stat.st_ino, stat.st_mode and OsConstants.S_IFMT))
        }
        fun directory(path: File) { Os.mkdir(path.path, 448); remember(path) }
        fun write(path: File, bytes: ByteArray) {
            val descriptor = Os.open(path.path, OsConstants.O_WRONLY or OsConstants.O_CREAT or OsConstants.O_EXCL or
                OsConstants.O_NOFOLLOW or OsConstants.O_CLOEXEC, 384)
            try {
                remember(path)
                var position = 0
                while (position < bytes.size) {
                    val count = Os.write(descriptor, bytes, position, bytes.size - position)
                    check(count > 0); position += count
                }
                Os.fsync(descriptor)
            } finally { Os.close(descriptor) }
        }
        fun mark(value: String) { checks.put(value) }
        fun success(raw: String): JSONObject {
            val value = JSONObject(raw)
            check(value.optString("status") == "succeeded") { "native_success_required" }
            return value.getJSONObject("output")
        }
        fun refuse(raw: String, code: String? = null) {
            val value = JSONObject(raw)
            check(value.optString("status") == "failed" && !value.has("output")) { "native_refusal_required" }
            if (code != null) check(value.optString("error_code") == code) { "native_refusal_code_mismatch" }
        }
        fun hash(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes)
            .joinToString("") { "%02x".format(it.toInt() and 0xff) }
        fun metadata(token: String, extension: String, bytes: ByteArray): JSONObject = JSONObject()
            .put("attachment_id", "att_$token").put("path", "uploads/$token.$extension")
            .put("filename", "synthetic.$extension").put("mime_type", "image/$extension")
            .put("size_bytes", bytes.size).put("sha256", hash(bytes))
        fun listing(run: String, source: JSONObject, auth: String = session, epoch: Long = generation): String =
            port.agentUploadedImagesJson(auth, run, epoch, JSONArray().put(source).toString(), JSONObject().put("limit", 1).toString())
        fun resource(run: String, source: JSONObject): String {
            val output = success(listing(run, source))
            check(output.getString("system_scope") == "task_uploads" && !output.has("encoded_base64"))
            val entries = output.getJSONArray("entries")
            check(entries.length() == 1)
            val entry = entries.getJSONObject(0)
            check(!entry.has("encoded_base64") && !entry.has("content") && !entry.has("uri") && !entry.has("path"))
            return entry.getString("resource_ref")
        }
        fun read(run: String, reference: String, auth: String = session) =
            port.agentReadJson(auth, run, "image_read", JSONObject().put("resource_ref", reference).toString())
        fun noOpenFixtureDescriptors() {
            val names = requireNotNull(File("/proc/self/fd").list())
            check(names.size < 4096)
            for (name in names) {
                val target = try { Os.readlink("/proc/self/fd/$name") } catch (error: ErrnoException) {
                    if (error.errno == OsConstants.ENOENT) continue else throw error
                }
                check(target != root.path && !target.startsWith(root.path + "/")) { "fixture_descriptor_leak" }
            }
        }
        try {
            directory(root)
            val documents = File(root, "documents"); directory(documents)
            val uploads = File(documents, "uploads"); directory(uploads)
            instrumentation.runOnMainSync { port.bindPrivateUploadRoot(root, session, generation) }
            val run = "run_" + UUID.randomUUID().toString().replace("-", "")
            var firstSource: JSONObject? = null
            var firstRef = ""
            for ((extension, format) in listOf("png" to Bitmap.CompressFormat.PNG,
                    "jpeg" to Bitmap.CompressFormat.JPEG, "webp" to Bitmap.CompressFormat.WEBP_LOSSLESS)) {
                phase = "explicit_$extension"
                val bitmap = Bitmap.createBitmap(800, 400, Bitmap.Config.ARGB_8888)
                val bytes = try {
                    bitmap.eraseColor(Color.rgb(28, 132, 92))
                    ByteArrayOutputStream().use { output -> check(bitmap.compress(format, 90, output)); output.toByteArray() }
                } finally { bitmap.recycle() }
                val token = UUID.randomUUID().toString().replace("-", "")
                write(File(uploads, "$token.$extension"), bytes)
                val source = metadata(token, extension, bytes)
                val ref = resource(run, source)
                mark("$extension:list_metadata_only")
                val image = success(read(run, ref))
                val encoded = Base64.decode(image.getString("encoded_base64"), Base64.DEFAULT)
                check(encoded.size in 1..256 * 1024 && image.getInt("size_bytes") == encoded.size &&
                    hash(encoded) == image.getString("sha256") && image.getString("mime_type") == "image/jpeg")
                val decoded = requireNotNull(BitmapFactory.decodeByteArray(encoded, 0, encoded.size))
                try {
                    check(decoded.width in 1..640 && decoded.height in 1..640 &&
                        image.getInt("width") == decoded.width && image.getInt("height") == decoded.height)
                    val pixel = decoded.getPixel(decoded.width / 2, decoded.height / 2)
                    check(Color.green(pixel) > Color.red(pixel) + 50) { "decoded_fixture_blank_or_wrong" }
                } finally { decoded.recycle() }
                noOpenFixtureDescriptors()
                mark("$extension:explicit_native_decode_digest_and_fd_release")
                if (firstSource == null) { firstSource = source; firstRef = ref }
            }
            val source = requireNotNull(firstSource)
            phase = "binding_refusals"
            refuse(read("run_" + UUID.randomUUID().toString().replace("-", ""), firstRef), "resource_binding_invalid")
            refuse(listing(run, source, epoch = generation + 1), "private_upload_scope_changed")
            refuse(read(run, firstRef, auth = session + "-not-current"), "identity_session_changed")
            mark("actual_identity_wrong_session_generation_and_cross_run_denied")
            phase = "source_refusals"
            refuse(read(run, resource(run, JSONObject(source.toString()).put("sha256", "0".repeat(64)))), "private_upload_source_changed")
            refuse(read(run, resource(run, JSONObject(source.toString()).put("size_bytes", source.getLong("size_bytes") + 1))),
                "private_upload_source_changed")
            refuse(listing(run, JSONObject(source.toString()).put("path", "../identity/formal.yid")), "private_upload_binding_invalid")
            val linkToken = UUID.randomUUID().toString().replace("-", "")
            val link = File(uploads, "$linkToken.png")
            Os.symlink(File(documents, source.getString("path")).path, link.path); remember(link)
            val linkedSource = JSONObject(source.toString()).put("attachment_id", "att_$linkToken").put("path", "uploads/$linkToken.png")
            refuse(read(run, resource(run, linkedSource)))
            mark("digest_size_traversal_and_actual_symlink_denied")
            val overBudget = JSONObject(source.toString()).put("size_bytes", 16L * 1024 * 1024 + 1)
            refuse(listing(run, overBudget), "private_upload_budget_exceeded")
            mark("source_budget_denied_before_decode")
            phase = "lifecycle_refusals"
            port.cancelRun(session, run)
            refuse(read(run, firstRef), "run_cancelled")
            instrumentation.runOnMainSync { port.bindPrivateUploadRoot(null, "", 0) }
            val nextRun = "run_" + UUID.randomUUID().toString().replace("-", "")
            refuse(listing(nextRun, source), "private_uploads_unavailable")
            port.close()
            refuse(listing(nextRun, source), "identity_session_changed")
            mark("cancel_private_binding_revocation_and_close_denied")
            noOpenFixtureDescriptors()
            val after = identity()
            for (key in listOf("auth_session_id", "generation", "formal_person_id", "workspace_database_key"))
                check(after.get(key) == initial.get(key)) { "actual_identity_changed" }
            check(after.optBoolean("authenticated") && sessionField.get(owner) == session)
            report.put("actual_identity_unchanged", true).put("actual_native_port_unchanged", true).put("passed", true)
        } catch (error: Exception) {
            report.put("passed", false).put("failed_phase", phase).put("error_type", error.javaClass.simpleName)
        } finally {
            port.close()
            try {
                for (entry in owned.asReversed()) {
                    val stat = Os.lstat(entry.path.path)
                    check(stat.st_dev == entry.device && stat.st_ino == entry.inode &&
                        stat.st_uid == Process.myUid() && (stat.st_mode and OsConstants.S_IFMT) == entry.type)
                    Files.delete(entry.path.toPath())
                }
                report.put("root_cleaned", !exists(root)).put("cleanup_unknown", false)
            } catch (_: Exception) {
                report.put("passed", false).put("root_cleaned", false).put("cleanup_unknown", true)
            }
        }
        return report
    }

    private fun exists(path: File): Boolean = try { Os.lstat(path.path); true } catch (error: ErrnoException) {
        if (error.errno == OsConstants.ENOENT) false else throw error
    }
}
