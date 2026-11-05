package com.yichen.android

import android.app.KeyguardManager
import android.content.Context
import android.os.SystemClock
import android.provider.Settings
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import android.system.Os
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.security.KeyStore
import java.util.Date
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONObject

/** Fixed app-private policy. Recovery plaintext is accessible only to the bound native JNI path. */
class MobileIdentityResumeVault(context: Context) {
    private val app = context.applicationContext
    private val directory = File(app.noBackupFilesDir, "identity-resume-v1")

    fun attach(hostHandle: Long): Int = nativeAttach(hostHandle)
    private external fun nativeAttach(hostHandle: Long): Int

    private fun clockSnapshot(): LongArray {
        val boot = Settings.Global.getInt(app.contentResolver, Settings.Global.BOOT_COUNT)
        val wall = System.currentTimeMillis()
        val elapsed = SystemClock.elapsedRealtime()
        if (boot < 0 || wall <= 0 || elapsed < 0) throw MobileIdentityStoreException(UNAVAILABLE)
        return longArrayOf(boot.toLong(), wall, elapsed)
    }

    private fun storeRecovery(grantId: String, expiry: Long, material: ByteArray): Int = synchronized(mutationLock) {
        var temporary: File? = null
        var published = false
        var committed = false
        var keyCreated = false
        var ciphertext: ByteArray? = null
        var blob: ByteArray? = null
        try {
            requireUnlockedDevice()
            if (!validGrant(grantId) || expiry <= System.currentTimeMillis() || material.size !in 1..MAX_BYTES) return@synchronized INVALID
            if (revokeRecovery() != SUCCESS) return@synchronized UNAVAILABLE
            if (keystore().containsAlias(alias(grantId))) return@synchronized UNAVAILABLE
            val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
            generator.init(KeyGenParameterSpec.Builder(alias(grantId), KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setKeySize(256).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true).setKeyValidityForConsumptionEnd(Date(expiry)).build())
            val key = generator.generateKey()
            keyCreated = true
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, key)
            cipher.updateAAD(aad(grantId))
            ciphertext = cipher.doFinal(material)
            val iv = cipher.iv
            if (iv.size != 12) return@synchronized UNAVAILABLE
            blob = ByteBuffer.allocate(56 + ciphertext.size).putInt(VERSION).putInt(32)
                .put(grantId.toByteArray(Charsets.US_ASCII)).putInt(12).put(iv).put(ciphertext).array()
            val staged = File(root(), ".${UUID.randomUUID()}.tmp")
            temporary = staged
            if (!staged.createNewFile()) return@synchronized UNAVAILABLE
            Os.chmod(staged.absolutePath, 384)
            FileOutputStream(staged).use { it.write(blob); it.fd.sync() }
            if (MobileIdentityFilePublisher.publishNoReplace(staged.absolutePath.toByteArray(Charsets.UTF_8), wrapper().absolutePath.toByteArray(Charsets.UTF_8)) != 0) return@synchronized UNAVAILABLE
            published = true
            syncDirectory()
            committed = true
            SUCCESS
        } catch (error: MobileIdentityStoreException) {
            error.errorCode
        } catch (_: Exception) {
            UNAVAILABLE
        } finally {
            material.fill(0)
            ciphertext?.fill(0)
            blob?.fill(0)
            temporary?.delete()
            if (!committed) {
                if (published) wrapper().delete()
                if (keyCreated) try { keystore().deleteEntry(alias(grantId)) } catch (_: Exception) { markRevocation() }
            }
        }
    }

    private fun loadRecovery(): MobileIdentitySecretResult = synchronized(mutationLock) {
        var blob: ByteArray? = null
        var encrypted: ByteArray? = null
        try {
            requireUnlockedDevice()
            if (marker().exists()) return@synchronized MobileIdentitySecretResult(UNAVAILABLE, null)
            val file = wrapper()
            if (!file.isFile) return@synchronized MobileIdentitySecretResult(NOT_FOUND, null)
            blob = boundedRead(file)
            val buffer = ByteBuffer.wrap(blob)
            val grant = readGrant(buffer)
            if (buffer.remaining() < 32 || buffer.int != 12) return@synchronized MobileIdentitySecretResult(INVALID, null)
            val iv = ByteArray(12)
            buffer.get(iv)
            encrypted = ByteArray(buffer.remaining())
            buffer.get(encrypted)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, key(grant), GCMParameterSpec(128, iv))
            cipher.updateAAD(aad(grant))
            val plaintext = cipher.doFinal(encrypted)
            if (plaintext.size !in 1..MAX_BYTES) {
                plaintext.fill(0)
                MobileIdentitySecretResult(INVALID, null)
            } else MobileIdentitySecretResult(SUCCESS, plaintext)
        } catch (_: javax.crypto.AEADBadTagException) {
            MobileIdentitySecretResult(INVALID, null)
        } catch (error: MobileIdentityStoreException) {
            MobileIdentitySecretResult(error.errorCode, null)
        } catch (_: Exception) {
            MobileIdentitySecretResult(UNAVAILABLE, null)
        } finally {
            blob?.fill(0)
            encrypted?.fill(0)
        }
    }

    private fun revokeRecovery(): Int = synchronized(mutationLock) {
        // A durable nonsecret marker blocks restart recovery if Keystore deletion fails.
        markRevocation()
        try {
            val store = keystore()
            val names = store.aliases().toList().filter { it.startsWith(KEY_PREFIX) }
            names.forEach { store.deleteEntry(it) }
            if (names.any { store.containsAlias(it) }) return@synchronized UNAVAILABLE
            val file = wrapper()
            if (file.exists() && (!file.isFile || !file.delete())) return@synchronized UNAVAILABLE
            syncDirectory()
            val pending = marker()
            if (pending.exists() && !pending.delete()) return@synchronized UNAVAILABLE
            syncDirectory()
            SUCCESS
        } catch (_: Exception) { UNAVAILABLE }
    }

    private fun checkRecovery(grantId: String): Int = synchronized(mutationLock) {
        try {
            if (!validGrant(grantId)) return@synchronized INVALID
            if (marker().exists()) return@synchronized UNAVAILABLE
            val file = wrapper()
            if (!file.isFile) return@synchronized NOT_FOUND
            if (readGrantHeader(file) != grantId) return@synchronized INVALID
            if (!keystore().containsAlias(alias(grantId))) return@synchronized UNAVAILABLE
            SUCCESS
        } catch (error: MobileIdentityStoreException) {
            error.errorCode
        } catch (_: Exception) { UNAVAILABLE }
    }

    private fun protectionInfo(): String = synchronized(mutationLock) {
        try {
            val bytes = boundedRead(wrapper())
            val grant = try { readGrant(ByteBuffer.wrap(bytes)) } finally { bytes.fill(0) }
            val key = key(grant)
            val info = SecretKeyFactory.getInstance(key.algorithm, "AndroidKeyStore").getKeySpec(key, KeyInfo::class.java) as KeyInfo
            JSONObject().put("provider", "android_keystore").put("available", true)
                .put("security_level", info.securityLevel)
                .put("hardware_backed", info.securityLevel == KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT || info.securityLevel == KeyProperties.SECURITY_LEVEL_STRONGBOX).toString()
        } catch (_: Exception) {
            JSONObject().put("provider", "android_keystore").put("available", false).put("security_level", JSONObject.NULL).put("hardware_backed", false).toString()
        }
    }

    private fun readGrant(buffer: ByteBuffer): String {
        if (buffer.remaining() < 40 || buffer.int != VERSION || buffer.int != 32) throw MobileIdentityStoreException(INVALID)
        val bytes = ByteArray(32)
        buffer.get(bytes)
        return String(bytes, Charsets.US_ASCII).also { if (!validGrant(it)) throw MobileIdentityStoreException(INVALID) }
    }

    private fun readGrantHeader(file: File): String {
        if (!file.isFile || file.length() !in 72L..(MAX_BYTES + 128L)) throw MobileIdentityStoreException(INVALID)
        // Only the current nonsecret ID is read; Session owns the authenticated deadline.
        val bytes = ByteArray(40)
        FileInputStream(file).use { input ->
            var offset = 0
            while (offset < bytes.size) {
                val size = input.read(bytes, offset, bytes.size - offset)
                if (size <= 0) throw MobileIdentityStoreException(INVALID)
                offset += size
            }
        }
        return readGrant(ByteBuffer.wrap(bytes))
    }

    private fun boundedRead(file: File): ByteArray {
        if (!file.isFile || file.length() !in 72L..(MAX_BYTES + 128L)) throw MobileIdentityStoreException(INVALID)
        return FileInputStream(file).use { input ->
            val output = ByteArrayOutputStream()
            val buffer = ByteArray(1024)
            while (true) {
                val size = input.read(buffer)
                if (size < 0) break
                if (output.size() + size > MAX_BYTES + 128) throw MobileIdentityStoreException(INVALID)
                output.write(buffer, 0, size)
            }
            output.toByteArray()
        }
    }

    private fun markRevocation() {
        try {
            val file = marker()
            if (!file.exists() && !file.createNewFile()) return
            FileOutputStream(file).use { it.write(1); it.fd.sync() }
            syncDirectory()
        } catch (_: Exception) { /* Key deletion still runs, and its result remains authoritative. */ }
    }

    private fun root(): File {
        if (!directory.isDirectory && !directory.mkdirs()) throw MobileIdentityStoreException(UNAVAILABLE)
        if (directory.canonicalFile.parentFile != app.noBackupFilesDir.canonicalFile) throw MobileIdentityStoreException(UNAVAILABLE)
        return directory.canonicalFile
    }
    private fun wrapper(): File = File(root(), "current.yresume")
    private fun marker(): File = File(root(), "revocation.pending")
    private fun keystore(): KeyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    private fun key(grant: String): SecretKey = keystore().getKey(alias(grant), null) as? SecretKey ?: throw MobileIdentityStoreException(UNAVAILABLE)
    private fun alias(grant: String): String = KEY_PREFIX + grant
    private fun validGrant(value: String): Boolean = value.matches(Regex("[0-9a-f]{32}"))
    private fun aad(grant: String): ByteArray = ("yichen.android.protected-resume.v1\u0000" + grant).toByteArray(Charsets.US_ASCII)
    private fun requireUnlockedDevice() {
        val keyguard = app.getSystemService(KeyguardManager::class.java)
            ?: throw MobileIdentityStoreException(UNAVAILABLE)
        if (keyguard.isDeviceLocked) throw MobileIdentityStoreException(DEVICE_LOCKED)
    }
    private fun syncDirectory() {
        val descriptor = Os.open(root().absolutePath, android.system.OsConstants.O_RDONLY, 0)
        try { Os.fsync(descriptor) } finally { Os.close(descriptor) }
    }
    companion object {
        private val mutationLock = Any()
        private const val KEY_PREFIX = "yichen.identity.resume.v1."
        private const val VERSION = 1
        private const val MAX_BYTES = 8192
        private const val SUCCESS = 0
        private const val NOT_FOUND = 1
        private const val UNAVAILABLE = 3
        private const val INVALID = 4
        private const val DEVICE_LOCKED = 5
        init { System.loadLibrary("yichen_identity_bridge") }
    }
}
