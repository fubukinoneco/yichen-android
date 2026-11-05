package com.yichen.android.workspace

import android.content.Context
import android.content.ContextWrapper
import android.content.res.Configuration
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import com.yichen.android.ChatAppearanceValues
import com.yichen.android.UiDisplayProfile
import org.json.JSONObject
import java.io.File
import java.util.UUID

/** Explicit synthetic render fixture. Never opens registered identity, ConversationStore, ports, network or models. */
internal object WorkspaceClientUiFixture {
    fun verify(context: Context): JSONObject {
        val fixtureRoot = File(context.cacheDir, "workspace-ui-fixture-${UUID.randomUUID()}").canonicalFile
        check(fixtureRoot.toPath().startsWith(context.cacheDir.canonicalFile.toPath()))
        check(fixtureRoot.mkdirs())
        var checks = 0
        for ((widthDp, scale, profile) in listOf(Triple(360, 1f, 100), Triple(320, 2f, 100), Triple(360, 1f, 50), Triple(600, 1.3f, 150))) {
            val configuration = Configuration(context.resources.configuration).apply { fontScale = scale }
            val configured = context.createConfigurationContext(configuration)
            val isolated = object : ContextWrapper(configured) {
                override fun getApplicationContext(): Context = this
                override fun getNoBackupFilesDir(): File = File(fixtureRoot, "$widthDp-$scale-$profile").also { it.mkdirs() }
            }
            // Construct an isolated owner without touching the application singleton.
            val constructor = WorkspaceClientOwner::class.java.getDeclaredConstructor(Context::class.java).apply { isAccessible = true }
            val owner = constructor.newInstance(isolated)
            val author = WorkspaceAuthor("fixture-actor", "human", "发信时的昵称 Fixture Author", "fixture-device", "fixture-workspace", null)
            val peer = WorkspacePeer("fixture-peer", "非常长的来源工作区名称 Workspace Identity", "https://fixture.invalid:28450",
                "fixture-source", "fixture-source-workspace", "{}")
            val publicContact = WorkspaceContact(null, "source-public", "公屏", peer.deviceId, peer.workspaceId, "1", null, true)
            val ai = WorkspaceContact("source-ai", "source-direct", "真实来源DTO夹具，不是生产联系人", "other-fixture-device",
                "other-fixture-workspace", "2", null)
            val pending = WorkspacePending("fixture-identity", peer.id, peer.deviceId, peer.workspaceId, "source-public", "fixture-stable-id",
                "离线人工待发正文，不允许重连自动发布。".repeat(12), 1, author, WorkspacePublication.PUBLICATION_UNCERTAIN)
            val state = WorkspaceSnapshot(identity = "fixture-identity", selectedPeerId = peer.id, receivePeerId = peer.id,
                peers = listOf(peer), online = true, acceptedOnlineUntilElapsedMillis = SystemClock.elapsedRealtime() + 60_000,
                contacts = listOf(publicContact, ai), selectedContact = publicContact,
                messages = listOf(WorkspaceMessage("fixture-source-message", null, "source-public", "来自源端的正文夹具。".repeat(20), 1, author)),
                pending = listOf(pending), draft = "Fixture draft remains separate", scopeEpoch = 1)
            WorkspaceClientOwner::class.java.getDeclaredField("current").apply { isAccessible = true }.set(owner, state)
            val ui = WorkspaceUi(isolated, owner, UiDisplayProfile.resolve(profile), {}, {}, openHome = {})
            ui.applyAppearance(ChatAppearanceValues(fontSize = 24))
            val density = configured.resources.displayMetrics.density
            val width = (widthDp * density).toInt()
            val height = (960 * density).toInt()
            ui.chatView.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY))
            ui.chatView.layout(0, 0, width, height)
            check(ui.chatView.findViewWithTag<View>("workspace:composer").isEnabled); checks++
            check(ui.chatView.findViewWithTag<View>("workspace:pending:fixture-stable-id") != null); checks++
            fun walk(view: View): Sequence<View> = sequence {
                yield(view)
                if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(walk(view.getChildAt(index)))
            }
            val targets = walk(ui.chatView).filter { it.isClickable && it.visibility == View.VISIBLE && it !is TextView }.toList()
            check(targets.all { it.measuredWidth >= (48 * density).toInt() && it.measuredHeight >= (48 * density).toInt() }); checks++
            check(!File(isolated.noBackupFilesDir, "workspace_client/workspace_client_v1.json").exists()); checks++
            ui.release()
        }
        return JSONObject().put("checks", checks).put("synthetic_render_only", true).put("registered_identity_touched", false)
            .put("network_or_model_execution", false).put("fixture_directory", fixtureRoot.absolutePath)
    }
}
