package com.yichen.android

import android.app.Activity
import android.content.Context
import android.content.res.Configuration
import android.graphics.Color
import android.os.Bundle
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.widget.FrameLayout
import android.widget.ScrollView

/** Debug APK only: inert literal UI fixture, with no HubOwner or model. */
class MaintenanceFixtureActivity : Activity() {
    override fun attachBaseContext(newBase: Context) {
        val scale = fixtureFontScale
        val base = if (scale == null) newBase else newBase.createConfigurationContext(
            Configuration().apply { fontScale = scale })
        super.attachBaseContext(base)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setDecorFitsSystemWindows(false)
        window.decorView.setBackgroundColor(Color.WHITE)
    }

    fun showFixture(view: View) {
        val scroll = ScrollView(this).apply {
            setBackgroundColor(Color.WHITE)
            val gap = (16 * resources.displayMetrics.density).toInt()
            setPadding(gap, gap, gap, gap)
            addView(view, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        setContentView(FrameLayout(this).apply {
            // Match MainActivity's safe window area, including landscape bars and the IME.
            setOnApplyWindowInsetsListener { host, insets ->
                val safe = insets.getInsets(WindowInsets.Type.systemBars() or
                    WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
                host.setPadding(safe.left, safe.top, safe.right, safe.bottom)
                insets
            }
            // Insets must size the viewport, not become ScrollView content padding.
            addView(scroll, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT))
            requestApplyInsets()
        })
    }

    companion object {
        @Volatile private var fixtureFontScale: Float? = null
        internal fun setFixtureFontScale(value: Float?) {
            require(value == null || value in setOf(1f, 1.3f))
            fixtureFontScale = value
        }
    }
}
