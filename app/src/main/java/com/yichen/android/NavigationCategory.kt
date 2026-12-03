package com.yichen.android

import android.graphics.Color

/** Stable destination categories, independent of ordering and execution state. */
internal enum class NavigationCategory(val ink: Int, val surface: Int) {
    PERSONAL(Color.rgb(57, 125, 177), Color.rgb(234, 243, 250)),
    KNOWLEDGE(Color.rgb(48, 94, 143), Color.rgb(234, 241, 249)),
    CREATIVE(Color.rgb(128, 100, 176), Color.rgb(244, 240, 250)),
    ORGANIZATION(Color.rgb(148, 106, 30), Color.rgb(250, 244, 230)),
    WORKSPACE(Color.rgb(66, 139, 135), Color.rgb(233, 245, 242)),
    SYSTEM(Color.rgb(91, 100, 111), Color.rgb(238, 241, 244));

    companion object {
        fun forRoute(route: String?) = when (route) {
            "personal", "identity" -> PERSONAL
            "planning", "automation", "experimental_auto" -> ORGANIZATION
            "framework", "workspaces", "storage" -> WORKSPACE
            "memory", "cognition_backup", "memory_browser", "memory_maintenance",
            "social_directory", "social_governance", "notebook", "skill", "tools", "framework_catalog" -> KNOWLEDGE
            "beichen", "model", "workbench", "inspiration", "persona", "avatar", "appearance", "background", "voice", "device_voice" -> CREATIVE
            else -> SYSTEM
        }

        fun iconForRoute(route: String?, fallback: Int): Int = when (route) {
            "identity", "personal", "persona" -> R.drawable.ic_category_identity
            "framework", "module_preview", "framework_catalog" -> R.drawable.ic_category_framework
            "beichen", "furnace" -> R.drawable.ic_category_beichen
            "workbench" -> R.drawable.ic_category_workbench
            "planning", "automation", "experimental_auto" -> R.drawable.ic_category_plan
            "workspaces", "storage", "notebook" -> R.drawable.ic_category_workspace
            "model" -> R.drawable.ic_category_model
            "memory_browser", "social_directory" -> R.drawable.ic_category_search
            "voice", "device_voice" -> R.drawable.ic_category_voice
            else -> fallback
        }
    }
}
