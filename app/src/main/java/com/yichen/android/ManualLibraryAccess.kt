package com.yichen.android

/** Manual views share the organizer's activity projection, not its execution authority. */
internal object ManualLibraryAccess {
    val routes = setOf("memory_browser", "social_directory", "social_governance", "notebook", "cognition_backup")
    private val modules = setOf("memory_browser", "notebook", "social")
    const val deferredCode = "xingshi.formal.read_deferred_organizing"

    fun blocksRoute(route: String, organizing: Boolean) = organizing && route in routes
    fun blocksRequest(module: String, organizing: Boolean) = organizing && module in modules
}
