package com.yichen.android

import android.content.Context
import android.os.Process
import android.system.Os
import com.chaquo.python.Python
import org.json.JSONObject
import java.io.File

/** Fixed signed-APK resources, without AndroidPlatform or application-data extraction. */
internal object MobileSequenceReadonlyBootstrap {
    const val PROFILE = "signed_apk_v1"
    private val nativeModules = setOf("_bz2", "_ctypes", "_datetime", "_lzma", "_opcode",
        "_random", "_struct", "binascii", "math", "mmap", "zlib", "java.chaquopy")

    class Platform internal constructor(context: Context) : Python.Platform() {
        private val path: String

        init {
            check(Process.isIsolated()) { "bootstrap_requires_isolated_process" }
            val info = context.applicationInfo
            check(File(info.sourceDir).isFile && File(info.nativeLibraryDir).isDirectory) {
                "bootstrap_installed_resources_unavailable"
            }
            val nativePaths = JSONObject()
            for (name in nativeModules) {
                val library = File(info.nativeLibraryDir, "libsequence_py_${name.replace('.', '_')}.so")
                check(library.isFile) { "bootstrap_native_module_missing" }
                nativePaths.put(name, library.absolutePath)
            }
            Os.setenv("YICHEN_SEQUENCE_NATIVE_LIBRARIES", nativePaths.toString(), true)
            Os.setenv("PYTHONDONTWRITEBYTECODE", "1", true)
            // STORED .py/.pyc entries allow encodings to load before the zlib extension.
            path = "${info.sourceDir}/assets/sequence_isolation/python"
            for (library in listOf("crypto_chaquopy", "ssl_chaquopy", "sqlite3_chaquopy",
                    "crypto_python", "ssl_python", "sqlite3_python", "python3.13", "chaquopy_java")) {
                System.loadLibrary(library)
            }
        }

        override fun getPath(): String = path
        override fun onStart(py: Python) { /* No Application or private-files initialization. */ }
    }
}
