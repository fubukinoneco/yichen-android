package com.yichen.android

import android.content.Context
import android.app.KeyguardManager
import android.os.Build
import android.provider.Settings
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import android.system.Os
import android.system.OsConstants
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.security.KeyStore
import java.security.MessageDigest
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONObject

class MobileIdentityStoreException(val errorCode: Int) : RuntimeException("identity.protected_store.$errorCode")
class MobileIdentitySecretResult(val code: Int, val secret: ByteArray?)

/** Only encrypted wrappers enter files. Original identity secrets are transient software buffers. */
class MobileIdentitySecretStore @JvmOverloads constructor(context: Context, private val secretDomain: String = "identity") {
    private val app = context.applicationContext
    init { require(secretDomain in setOf("identity", "channels")) }
    private val directory = File(app.noBackupFilesDir, "$secretDomain-protected-secrets-v1")
    private val keyAlias = if (secretDomain == "identity") KEY_ALIAS else "yichen.channels.protected.wrap.v1"

    fun providerName(): String = if (secretDomain == "identity") "android-keystore-aes-gcm-v1" else "android-channel-keystore-aes-gcm-v1"
    fun protocolVersion(): Int = 1
    fun nativeLibraryPath(): String = File(app.applicationInfo.nativeLibraryDir, "libyichen_identity_bridge.so").absolutePath
    fun deviceType(): String = if (app.resources.configuration.smallestScreenWidthDp >= 600) "tablet" else "phone"
    fun resumeVault(): MobileIdentityResumeVault = MobileIdentityResumeVault(app)

    fun hardwareFingerprint(): String {
        val androidId = Settings.Secure.getString(app.contentResolver, Settings.Secure.ANDROID_ID)
        if (androidId.isNullOrBlank()) throw MobileIdentityStoreException(UNAVAILABLE)
        val material = "yichen.android.device.v1\u0000$androidId\u0000${Build.MANUFACTURER}\u0000${Build.MODEL}"
        return digest(material.toByteArray(Charsets.UTF_8))
    }

    fun storeNew(reference: String, secret: ByteArray): Int = synchronized(mutationLock) {
        var temporary: File? = null
        var published: File? = null
        var committed = false
        var encrypted: ByteArray? = null
        try {
            requireUnlockedDevice()
            if (secret.isEmpty() || secret.size > MAX_SECRET_BYTES) return@synchronized INVALID_SECRET
            val target = wrapper(reference)
            if (target.exists()) return@synchronized ALREADY_EXISTS
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, wrappingKey(create = true))
            cipher.updateAAD(associatedData(reference))
            encrypted = cipher.doFinal(secret)
            val iv = cipher.iv
            if (iv.size != 12) return@synchronized UNAVAILABLE
            val blob = ByteBuffer.allocate(8 + iv.size + encrypted.size)
                .putInt(FORMAT_VERSION).putInt(iv.size).put(iv).put(encrypted).array()
            val staged = File(directory, ".${target.name}.${UUID.randomUUID()}.tmp")
            temporary = staged
            if (!staged.createNewFile()) return@synchronized UNAVAILABLE
            FileOutputStream(staged).use { output -> output.write(blob); output.fd.sync() }
            blob.fill(0)
            val publishError = MobileIdentityFilePublisher.publishNoReplace(
                staged.absolutePath.toByteArray(Charsets.UTF_8), target.absolutePath.toByteArray(Charsets.UTF_8))
            if (publishError != 0) return@synchronized if (publishError == OsConstants.EEXIST) ALREADY_EXISTS else UNAVAILABLE
            published = target
            syncDirectory()
            committed = true
            SUCCESS
        } catch (_: MobileIdentityStoreException) {
            UNAVAILABLE
        } catch (_: Exception) {
            UNAVAILABLE
        } finally {
            secret.fill(0)
            encrypted?.fill(0)
            temporary?.delete()
            if (!committed) published?.delete()
        }
    }

    /** Private native Server login storage; never replaces device/identity secrets. */
    fun replaceServerAccountGrant(reference: String, secret: ByteArray): Int = synchronized(mutationLock) {
        var temporary: File? = null
        var encrypted: ByteArray? = null
        var blob: ByteArray? = null
        try {
            if (secretDomain != "identity" || !SERVER_ACCOUNT_REFERENCE.matches(reference) ||
                secret.isEmpty() || secret.size > MAX_SECRET_BYTES) return@synchronized INVALID_SECRET
            requireUnlockedDevice()
            val target = wrapper(reference)
            if (target.exists() && !target.isFile) return@synchronized UNAVAILABLE
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, wrappingKey(create = true))
            cipher.updateAAD(associatedData(reference))
            encrypted = cipher.doFinal(secret)
            val iv = cipher.iv
            if (iv.size != 12) return@synchronized UNAVAILABLE
            val wrapperBytes = ByteBuffer.allocate(8 + iv.size + encrypted.size)
                .putInt(FORMAT_VERSION).putInt(iv.size).put(iv).put(encrypted).array()
            blob = wrapperBytes
            val staged = File(target.parentFile, ".${target.name}.${UUID.randomUUID()}.tmp")
            temporary = staged
            if (!staged.createNewFile()) return@synchronized UNAVAILABLE
            FileOutputStream(staged).use { output -> output.write(wrapperBytes); output.fd.sync() }
            Os.rename(staged.absolutePath, target.absolutePath)
            // After rename, even a directory fsync failure must retain the new wrapper.
            syncDirectory()
            SUCCESS
        } catch (_: Exception) {
            UNAVAILABLE
        } finally {
            secret.fill(0)
            encrypted?.fill(0)
            blob?.fill(0)
            temporary?.delete()
        }
    }

    fun loadSecret(reference: String): ByteArray = synchronized(mutationLock) {
        var bytes: ByteArray? = null
        try {
            requireUnlockedDevice()
            val target = wrapper(reference)
            if (!target.isFile) throw MobileIdentityStoreException(NOT_FOUND)
            if (target.length() !in 37L..(MAX_SECRET_BYTES + 64L)) throw MobileIdentityStoreException(INVALID_SECRET)
            bytes = target.readBytes()
            val buffer = ByteBuffer.wrap(bytes)
            if (buffer.int != FORMAT_VERSION || buffer.int != 12 || buffer.remaining() < 29) throw MobileIdentityStoreException(INVALID_SECRET)
            val iv = ByteArray(12)
            buffer.get(iv)
            val encrypted = ByteArray(buffer.remaining())
            buffer.get(encrypted)
            try {
                val cipher = Cipher.getInstance("AES/GCM/NoPadding")
                cipher.init(Cipher.DECRYPT_MODE, wrappingKey(create = false), GCMParameterSpec(128, iv))
                cipher.updateAAD(associatedData(reference))
                val result = cipher.doFinal(encrypted)
                if (result.isEmpty() || result.size > MAX_SECRET_BYTES) { result.fill(0); throw MobileIdentityStoreException(INVALID_SECRET) }
                result
            } finally { encrypted.fill(0); iv.fill(0) }
        } catch (error: MobileIdentityStoreException) {
            throw error
        } catch (_: javax.crypto.AEADBadTagException) {
            throw MobileIdentityStoreException(INVALID_SECRET)
        } catch (_: Exception) {
            throw MobileIdentityStoreException(UNAVAILABLE)
        } finally { bytes?.fill(0) }
    }

    fun deleteSecret(reference: String): Int = synchronized(mutationLock) {
        try {
            val file = wrapper(reference)
            if (!file.exists()) NOT_FOUND else if (file.isFile && file.delete()) { syncDirectory(); SUCCESS } else UNAVAILABLE
        } catch (_: Exception) { UNAVAILABLE }
    }

    fun loadSecretResult(reference: String): MobileIdentitySecretResult = try {
        MobileIdentitySecretResult(SUCCESS, loadSecret(reference))
    } catch (error: MobileIdentityStoreException) {
        MobileIdentitySecretResult(error.errorCode, null)
    } catch (_: Exception) {
        MobileIdentitySecretResult(UNAVAILABLE, null)
    }

    fun forgetSecret(secret: ByteArray) { secret.fill(0) }

    fun protectionInfo(): String = synchronized(mutationLock) {
        try {
            val key = wrappingKey(create = false)
            val factory = SecretKeyFactory.getInstance(key.algorithm, "AndroidKeyStore")
            val info = factory.getKeySpec(key, KeyInfo::class.java) as KeyInfo
            JSONObject().put("provider", "android_keystore").put("available", true)
                .put("security_level", info.securityLevel)
                .put("hardware_backed", info.securityLevel == KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT || info.securityLevel == KeyProperties.SECURITY_LEVEL_STRONGBOX).toString()
        } catch (_: Exception) {
            JSONObject().put("provider", "android_keystore").put("available", false).toString()
        }
    }

    private fun wrapper(reference: String): File {
        if (reference.length !in 3..128 || !reference.matches(Regex("[a-z0-9]+(?:\\.[a-z0-9]+)+"))) throw MobileIdentityStoreException(INVALID_SECRET)
        if (!directory.isDirectory && !directory.mkdirs()) throw MobileIdentityStoreException(UNAVAILABLE)
        val root = app.noBackupFilesDir.canonicalFile
        val actual = directory.canonicalFile
        if (actual.parentFile != root) throw MobileIdentityStoreException(UNAVAILABLE)
        return File(actual, digest(reference.toByteArray(Charsets.US_ASCII)) + ".ysecret")
    }

    private fun wrappingKey(create: Boolean): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore")
        store.load(null)
        if (store.containsAlias(keyAlias)) return store.getKey(keyAlias, null) as? SecretKey ?: throw MobileIdentityStoreException(UNAVAILABLE)
        if (!create || directory.listFiles()?.any { it.name.endsWith(".ysecret") } == true) throw MobileIdentityStoreException(UNAVAILABLE)
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(KeyGenParameterSpec.Builder(keyAlias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setKeySize(256).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setRandomizedEncryptionRequired(true).build())
        return generator.generateKey()
    }

    private fun requireUnlockedDevice() {
        val keyguard = app.getSystemService(KeyguardManager::class.java)
        if (keyguard == null || keyguard.isDeviceLocked) throw MobileIdentityStoreException(UNAVAILABLE)
    }

    private fun syncDirectory() {
        val descriptor = Os.open(directory.absolutePath, OsConstants.O_RDONLY, 0)
        try { Os.fsync(descriptor) } finally { Os.close(descriptor) }
    }

    private fun associatedData(reference: String): ByteArray =
        ((if (secretDomain == "identity") "yichen.android.protected-secret.v1\u0000" else "yichen.android.protected-channel.v1\u0000") + reference)
            .toByteArray(Charsets.UTF_8)
    private fun digest(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it.toInt() and 0xff) }

    companion object {
        private val mutationLock = Any()
        private const val KEY_ALIAS = "yichen.identity.protected.wrap.v1"
        private const val FORMAT_VERSION = 1
        private const val MAX_SECRET_BYTES = 65_536
        private val SERVER_ACCOUNT_REFERENCE = Regex("serveraccount\\.[0-9a-f]{64}")
        const val SUCCESS = 0
        const val NOT_FOUND = 1
        const val ALREADY_EXISTS = 2
        const val UNAVAILABLE = 3
        const val INVALID_SECRET = 4
    }
}
