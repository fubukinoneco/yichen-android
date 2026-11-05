package com.yichen.android

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.DocumentsContract

/** Parse only explicit system-share inputs. Routing extras never select a remote recipient. */
internal object AndroidShareIngress {
    data class Selection(val uris: List<Uri>, val text: String, val grantFlags: Int)

    fun isShare(intent: Intent) = intent.action in setOf(Intent.ACTION_SEND, Intent.ACTION_SEND_MULTIPLE)

    fun parse(intent: Intent): Selection {
        require(isShare(intent)) { "mobile.attachments.share_invalid" }
        val streams = when (intent.action) {
            Intent.ACTION_SEND_MULTIPLE -> if (Build.VERSION.SDK_INT >= 33)
                intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java).orEmpty()
            else @Suppress("DEPRECATION") intent.getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM).orEmpty()
            else -> listOfNotNull(if (Build.VERSION.SDK_INT >= 33)
                intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
            else @Suppress("DEPRECATION") intent.getParcelableExtra<Uri>(Intent.EXTRA_STREAM))
        }
        val clip = intent.clipData
        require(streams.size <= MobileUserAttachmentPort.MAX_FILES && (clip?.itemCount ?: 0) <= MobileUserAttachmentPort.MAX_FILES) {
            "mobile.attachments.count_limit"
        }
        val uris = (streams + (0 until (clip?.itemCount ?: 0)).mapNotNull { clip?.getItemAt(it)?.uri }).distinct()
        require(uris.size <= MobileUserAttachmentPort.MAX_FILES && uris.all {
            it.scheme == "content" && !it.authority.isNullOrBlank() && !DocumentsContract.isTreeUri(it)
        }) { "mobile.attachments.share_invalid" }
        val text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString().orEmpty()
        require(text.length <= 32_768 && (uris.isNotEmpty() || text.isNotBlank())) { "mobile.attachments.share_invalid" }
        return Selection(uris, text, intent.flags and (Intent.FLAG_GRANT_READ_URI_PERMISSION or
            Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION))
    }
}
