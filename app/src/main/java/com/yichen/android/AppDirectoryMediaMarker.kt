package com.yichen.android

import java.io.File
import java.nio.channels.FileChannel
import java.nio.file.FileAlreadyExistsException
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.nio.file.StandardOpenOption.READ
import java.nio.file.StandardOpenOption.WRITE

/** Called only with the application's own data directory, never a granted user tree. */
internal object AppDirectoryMediaMarker {
    fun ensure(directory: File) {
        val root = directory.toPath().toAbsolutePath().normalize()
        check(Files.isDirectory(root, NOFOLLOW_LINKS)) { "mobile.app_storage.directory_invalid" }
        val marker = root.resolve(".nomedia")
        try {
            FileChannel.open(marker, CREATE_NEW, WRITE, NOFOLLOW_LINKS).use { it.force(true) }
            if (root.fileSystem.supportedFileAttributeViews().contains("posix")) {
                FileChannel.open(root, READ).use { it.force(true) }
            }
        } catch (_: FileAlreadyExistsException) {
            // An existing regular marker is authoritative; never truncate or replace it.
        }
        check(Files.isRegularFile(marker, NOFOLLOW_LINKS)) { "mobile.app_storage.marker_invalid" }
    }
}
