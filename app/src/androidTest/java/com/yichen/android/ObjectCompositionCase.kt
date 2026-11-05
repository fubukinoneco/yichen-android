package com.yichen.android

import android.view.View

/** Actual page Views with isolated literal ports; never a registered workspace. */
internal data class ObjectCompositionCase(
    val name: String,
    val page: View,
    val open: () -> Unit = {},
    val close: () -> Unit = {},
    val afterHeader: () -> Unit = {},
    val verify: () -> Unit = {},
)
