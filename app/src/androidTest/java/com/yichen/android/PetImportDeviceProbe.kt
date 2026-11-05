package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.app.UiAutomation
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.Switch
import android.widget.TextView
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.security.MessageDigest
import java.util.UUID
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/** Complete bundled v2 is copied into a literal private fixture, never a real identity or an APK-asset replacement. */
internal object PetImportDeviceProbe {
    fun writeCompleteV2Zip(context: Context, destination: File, name: String = "完整 v2 桌宠测试") {
        val manifest = JSONObject().put("id", "fixture-complete-v2").put("displayName", name)
            .put("description", "完整标准 v2 独立测试副本").put("spriteVersionNumber", 2)
            .put("spritesheetPath", "spritesheet.webp").toString().toByteArray(Charsets.UTF_8)
        writeZip(destination, manifest) { output ->
            context.assets.open("desktop-pet/xiaochen/default/spritesheet.webp").use { it.copyTo(output) }
        }
    }

    private fun writeZip(destination: File, manifest: ByteArray, image: (java.io.OutputStream) -> Unit) {
        ZipOutputStream(destination.outputStream()).use { output ->
            output.putNextEntry(ZipEntry("pet.json")); output.write(manifest); output.closeEntry()
            output.putNextEntry(ZipEntry("spritesheet.webp")); image(output); output.closeEntry()
        }
    }

    fun verifyNativeFixture(activity: Activity, instrumentation: Instrumentation, report: JSONObject, evidence: File) {
        val root = File(activity.filesDir, "maintenance-validation/pet-${UUID.randomUUID()}").canonicalFile.apply { check(mkdirs()) }
        var current = true
        var scope: MobilePetBinding? = MobilePetBinding(root, "fixture-pet-session", 1) { current }
        val native = MobilePetLibrary(activity, checkNotNull(scope)) { false }
        val library = native.library
        val before = library.snapshot()
        check(before.revision == 0L && !before.enabled && before.selected == PetLibrary.BUILTIN_ID)
        val source = File(root, "complete-v2.zip")
        writeCompleteV2Zip(activity, source)
        val prepared = source.inputStream().use { library.prepare(it) { current } }
        check(!prepared.decoded && library.snapshot() == before)
        native.verifyDecoded(prepared) { current }
        val imported = library.publish(before, prepared, false) { current }
        check(imported.selected == before.selected && !imported.enabled && imported.entries.size == 1)
        check(MobilePetLibrary(activity, checkNotNull(scope)) { true }.library.snapshot() == imported)
        val selected = library.select(imported, imported.entries.single().id) { current }
        val enabled = library.setEnabled(selected, true) { current }
        check(MobilePetLibrary(activity, checkNotNull(scope)) { false }.library.snapshot() == enabled)
        check(runCatching { library.select(imported, PetLibrary.BUILTIN_ID) { true } }.isFailure)
        check(runCatching { library.select(enabled, PetLibrary.BUILTIN_ID) { false } }.isFailure)
        check(runCatching { ByteArrayInputStream(byteArrayOf(1, 2, 3)).use { library.prepare(it) { true } } }.isFailure)
        check(library.snapshot() == enabled)

        val blank = Bitmap.createBitmap(MobilePetPackage.WIDTH, MobilePetPackage.HEIGHT, Bitmap.Config.ARGB_8888)
        val blankBytes = ByteArrayOutputStream().also { blank.compress(Bitmap.CompressFormat.WEBP_LOSSLESS, 100, it) }.toByteArray()
        blank.recycle()
        val manifest = File(prepared.folder.parentFile, "${enabled.entries.single().materialId}/pet.json").readBytes()
        val incomplete = File(root, "incomplete-v2.zip")
        writeZip(incomplete, manifest) { it.write(blankBytes) }
        val bad = incomplete.inputStream().use { library.prepare(it) { true } }
        check(runCatching { native.verifyDecoded(bad) { true } }.exceptionOrNull()?.message == "mobile.pet.atlas_incomplete")
        library.discard(bad)
        check(library.snapshot() == enabled)

        var copying = true
        val revoked = object : java.io.FileInputStream(source) {
            override fun read(buffer: ByteArray): Int = super.read(buffer).also { copying = false }
        }
        check(runCatching { revoked.use { library.prepare(it) { copying } } }.isFailure)
        check(library.snapshot() == enabled)

        lateinit var controller: MobilePetController
        lateinit var pet: MobilePetView
        lateinit var settings: LinearLayout
        lateinit var frame: FrameLayout
        var cleanupController: MobilePetController? = null
        var cleanupPet: MobilePetView? = null
        try {
        instrumentation.runOnMainSync {
            controller = MobilePetController(activity, { scope }, { true }, { false })
            cleanupController = controller
            pet = MobilePetView(activity)
            cleanupPet = pet
            frame = FrameLayout(activity).apply {
                setBackgroundColor(android.graphics.Color.WHITE)
                addView(pet, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    (192 * resources.displayMetrics.density).toInt()))
            }
            settings = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; addView(frame) }
            controller.attachPreview(pet)
            controller.addSettings(settings, UiDisplayProfile.resolve(100))
            (activity as MaintenanceFixtureActivity).showFixture(settings)
            pet.setForegroundVisible(true)
        }
        val firstFrame = MaintenanceNativeFrames.await(instrumentation, frame, "pet-import-selected") { pet.isPlaying }
        instrumentation.runOnMainSync { verifySelection(settings, activity, enabled.entries.single().name) }
        val startColumn = column(pet, instrumentation)
        val firstPixels = pixels(pet, instrumentation)
        val advanced = MaintenanceNativeFrames.await(instrumentation, frame, "pet-import-advance", 5000) {
            columnOnMain(pet) != startColumn && pet.isPlaying
        }
        val advancedPixels = pixels(pet, instrumentation)
        check(firstPixels != advancedPixels)
        saveScreenshot(instrumentation, evidence, "pet-import-user.png")

        instrumentation.runOnMainSync {
            (frame.parent as? ViewGroup)?.removeView(frame)
            settings = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; addView(frame) }
            pet.setDisplayProfile(UiDisplayProfile.resolve(150))
            controller.addSettings(settings, UiDisplayProfile.resolve(150))
            (activity as MaintenanceFixtureActivity).showFixture(settings)
        }
        val rebuiltFrame = MaintenanceNativeFrames.await(instrumentation, frame, "pet-settings-rebuilt150") { pet.isPlaying }
        instrumentation.runOnMainSync { verifySelection(settings, activity, enabled.entries.single().name) }
        saveScreenshot(instrumentation, evidence, "pet-import-user-rebuilt150.png")

        instrumentation.runOnMainSync {
            val oldColumn = columnOnMain(pet)
            controller.refresh(); check(columnOnMain(pet) == oldColumn && pet.isPlaying)
        }
        val replacement = source.inputStream().use { library.prepare(it) { true } }
        native.verifyDecoded(replacement) { true }
        val oldImage = File(root, "native_preferences/desktop_pets/${enabled.entries.single().materialId}/spritesheet.webp")
        check(runCatching { library.publish(enabled, replacement, false) { true } }.isFailure)
        check(oldImage.isFile && library.snapshot() == enabled)
        val replaced = library.publish(enabled, replacement, true) { true }
        check(replaced.selected == enabled.selected && replaced.enabled && !oldImage.exists())
        check(MobilePetLibrary(activity, checkNotNull(scope)) { false }.library.snapshot() == replaced)
        instrumentation.runOnMainSync { controller.refresh() }
        MaintenanceNativeFrames.await(instrumentation, frame, "pet-replaced-render") { pet.isPlaying }

        instrumentation.runOnMainSync {
            settings.findViewWithTag<Spinner>("pet:selection").setSelection(0)
        }
        val deadline = SystemClock.elapsedRealtime() + 5000
        while (library.snapshot().selected != PetLibrary.BUILTIN_ID && SystemClock.elapsedRealtime() < deadline) Thread.sleep(20)
        check(library.snapshot().selected == PetLibrary.BUILTIN_ID)
        MaintenanceNativeFrames.await(instrumentation, frame, "pet-builtin-reselected") { pet.isPlaying }
        saveScreenshot(instrumentation, evidence, "pet-import-builtin.png")
        instrumentation.runOnMainSync { settings.findViewWithTag<Spinner>("pet:selection").setSelection(1) }
        val userDeadline = SystemClock.elapsedRealtime() + 5000
        while (library.snapshot().selected != enabled.selected && SystemClock.elapsedRealtime() < userDeadline) Thread.sleep(20)
        check(library.snapshot().selected == enabled.selected)
        val userSelected = library.snapshot()
        instrumentation.runOnMainSync {
            check(settings.findViewWithTag<Switch>("pet:enabled").isChecked)
            current = false; scope = null; controller.refresh()
            check(!pet.isPlaying && !controller.enabled())
            check(atlas(pet) == null)
            controller.release()
        }
        val removed = library.remove(userSelected, enabled.selected) { true }
        check(removed.entries.isEmpty() && removed.selected == PetLibrary.BUILTIN_ID && source.isFile)
        val head = File(root, "native_preferences/desktop_pets/catalog.json")
        val oldHead = head.readBytes()
        val future = JSONObject(String(oldHead)).put("schema_version", 2).toString().toByteArray()
        head.writeBytes(future)
        check(runCatching { library.snapshot() }.isFailure && head.readBytes().contentEquals(future))
        val legacyBackup = File(head.path + ".bak")
        legacyBackup.writeBytes(oldHead)
        val atomicHead = AtomicPetCatalogFile(head)
        check(runCatching { atomicHead.read() }.isFailure && runCatching { atomicHead.write(oldHead) }.isFailure)
        check(head.readBytes().contentEquals(future) && legacyBackup.readBytes().contentEquals(oldHead))
        check(head.delete())
        check(runCatching { atomicHead.read() }.isFailure && runCatching { atomicHead.write(oldHead) }.isFailure)
        check(!head.exists() && legacyBackup.readBytes().contentEquals(oldHead))
        check(legacyBackup.delete())
        head.writeBytes(oldHead)
        val pendingHead = File(head.path + ".new")
        pendingHead.writeText("unconfirmed-own-fixture")
        check(runCatching { library.snapshot() }.isFailure && pendingHead.readText() == "unconfirmed-own-fixture")
        report.put("pet_import", JSONObject().put("complete_v2_native_decode", true).put("all_required_slots_present", true)
            .put("incomplete_atlas_rejected", true).put("cold_identity_library_preserved", true)
            .put("native_selected_render", true).put("native_idle_frame_advanced", true).put("same_key_preserves_timer", true)
            .put("initial_selection_label_present", true).put("rebuilt150_selection_label_present", true)
            .put("replacement_preserves_selection", true).put("builtin_user_reselect", true).put("identity_clear", true)
            .put("invalid_cancel_cas_preserves", true).put("future_and_unconfirmed_head_preserved", true)
            .put("future_plus_legacy_backup_preserved", true).put("legacy_backup_only_preserved", true)
            .put("original_import_source_preserved", true).put("native_frame", firstFrame).put("advanced_frame", advanced)
            .put("rebuilt150_frame", rebuiltFrame)
            .put("complete_v2_fixture_zip", source.path).put("scope", "literal_private_fixture_no_user_identity")
            .put("animation_coverage", "idle row0 six frames only; no nine-action or sixteen-direction playback claim"))
        } finally {
            instrumentation.runOnMainSync {
                cleanupPet?.setForegroundVisible(false)
                cleanupPet?.setPresentationEnabled(false)
                cleanupController?.release()
            }
        }
    }

    private fun verifySelection(settings: LinearLayout, activity: Activity, expectedName: String) {
        val spinner = checkNotNull(settings.findViewWithTag<Spinner>("pet:selection"))
        val adapter = checkNotNull(spinner.adapter) { "pet_selection_adapter_missing" }
        check(adapter.count == 2 && adapter.getItem(0) == activity.getString(R.string.ui_pet_library_builtin) &&
            adapter.getItem(1) == expectedName) { "pet_selection_labels_missing" }
        check(spinner.selectedItemPosition == 1 && spinner.selectedItem == expectedName) { "pet_selection_not_restored" }
        val selectedText = (spinner.selectedView as? TextView)?.text?.toString()
        check(!selectedText.isNullOrBlank() && selectedText == expectedName) { "pet_selection_initial_text_blank" }
    }

    private fun column(pet: MobilePetView, instrumentation: Instrumentation): Int {
        var value = -1
        instrumentation.runOnMainSync { value = columnOnMain(pet) }
        return value
    }
    private fun columnOnMain(pet: MobilePetView) = pet.javaClass.getDeclaredField("breathingColumn").apply { isAccessible = true }.getInt(pet)
    private fun atlas(pet: MobilePetView) = pet.javaClass.getDeclaredField("atlas").apply { isAccessible = true }.get(pet) as? Bitmap
    private fun pixels(pet: MobilePetView, instrumentation: Instrumentation): String {
        var result = ""
        instrumentation.runOnMainSync {
            check(pet.width > 0 && pet.height > 0)
            val image = Bitmap.createBitmap(pet.width, pet.height, Bitmap.Config.ARGB_8888)
            try {
                pet.draw(Canvas(image))
                val values = IntArray(image.width * image.height)
                image.getPixels(values, 0, image.width, 0, 0, image.width, image.height)
                check(values.any { it ushr 24 > 0 })
                val digest = MessageDigest.getInstance("SHA-256")
                val row = java.nio.ByteBuffer.allocate(image.width * 4)
                for (y in 0 until image.height) {
                    row.clear()
                    for (x in 0 until image.width) row.putInt(values[y * image.width + x])
                    digest.update(row.array())
                }
                result = digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
            } finally { image.recycle() }
        }
        return result
    }
    private fun saveScreenshot(instrumentation: Instrumentation, evidence: File, name: String) {
        val image = checkNotNull(instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).takeScreenshot())
        try { File(evidence, name).outputStream().use { check(image.compress(Bitmap.CompressFormat.PNG, 100, it)) } }
        finally { image.recycle() }
    }
}
