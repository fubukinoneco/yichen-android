package com.yichen.android

import android.app.Instrumentation
import android.app.UiAutomation
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Intent
import android.net.Uri
import android.os.ParcelFileDescriptor

/** Test-only OS entry selection. No package queries, permissions, target-page navigation or model calls. */
internal object PhoneLiveEntryPreflight {
    class Failure(val code: String) : RuntimeException()
    const val BROWSER = "com.android.chrome"

    fun launchBlank(instrumentation: Instrumentation, browser: String) {
        if (browser != BROWSER) throw Failure("browser_fixed_package_required")
        try {
            instrumentation.targetContext.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("about:blank"))
                .setPackage(BROWSER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (_: ActivityNotFoundException) { throw Failure("browser_activity_unavailable") }
        catch (_: SecurityException) { throw Failure("browser_start_denied") }
    }

    fun launcher(instrumentation: Instrumentation): ComponentName {
        val automation = instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        val text = ParcelFileDescriptor.AutoCloseInputStream(automation.executeShellCommand(
            "cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME"
        )).use { source ->
            val bytes = source.readNBytes(2049)
            if (bytes.size > 2048) throw Failure("neutral_launcher_resolution_unbounded")
            String(bytes, Charsets.UTF_8)
        }
        val rows = text.lineSequence().map { it.trim() }
            .filter { it.matches(Regex("[A-Za-z][A-Za-z0-9_.]*/[A-Za-z0-9_.$]+")) }.toList()
        if (rows.size != 1) throw Failure("neutral_launcher_resolution_not_unique")
        val component = ComponentName.unflattenFromString(rows.single())
            ?: throw Failure("neutral_launcher_component_invalid")
        if (component.packageName in setOf("android", BROWSER, instrumentation.context.packageName,
                instrumentation.targetContext.packageName) || component.className.contains("ResolverActivity") ||
            component.className.contains("ChooserActivity")) throw Failure("neutral_launcher_not_actual_home")
        return component
    }
}
