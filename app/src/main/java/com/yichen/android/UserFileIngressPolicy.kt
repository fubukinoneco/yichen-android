package com.yichen.android

/** Product attachments stay copied; source code, archives and media use the original file. */
internal object UserFileIngressPolicy {
    private val documents = setOf("pdf", "doc", "docx", "wps", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp",
        "rtf", "txt", "md", "csv", "tsv", "html", "htm", "epub")
    private val documentMimes = setOf("application/pdf", "application/msword", "application/rtf", "text/rtf",
        "application/vnd.ms-excel", "application/vnd.ms-powerpoint", "application/epub+zip",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.oasis.opendocument.text", "application/vnd.oasis.opendocument.spreadsheet",
        "application/vnd.oasis.opendocument.presentation")

    fun copies(filename: String, mime: String): Boolean {
        val suffix = filename.substringAfterLast('.', "").lowercase()
        if (ChatMediaMime.preview(mime, filename).startsWith("image/")) return true
        if (suffix == "json") return mime == "application/json" || mime == "text/plain"
        if (suffix in documents) return true
        // A generic text/plain label must not turn a selected .py/.js/.kt into a document upload.
        return mime in documentMimes
    }

    fun mimeWhenUnknown(filename: String): String =
        if (filename.substringAfterLast('.', "").equals("json", ignoreCase = true)) "application/json"
        else "application/octet-stream"
}
