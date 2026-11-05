package com.yichen.android

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Message
import android.os.Messenger
import org.json.JSONObject
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/** Tests platform isolation, never a candidate or a publication approval. */
internal object SequenceIsolationDeviceProbe {
    fun verify(context: Context, readonlyBootstrap: Boolean = true): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper())
        val main = Handler(Looper.getMainLooper())
        val done = CountDownLatch(1)
        val answer = AtomicReference<JSONObject?>()
        val endpoint = AtomicReference<Messenger?>()
        val bound = CountDownLatch(1)
        val marker = File(context.filesDir, MobileSequenceIsolationService.PRIVATE_MARKER)
        check(marker.createNewFile()) { "sequence_probe_marker_already_exists" }
        marker.writeText("public diagnostic marker; no identity or credentials")
        val reply = Messenger(object : Handler(Looper.getMainLooper()) {
            override fun handleMessage(message: Message) {
                if (message.what != MobileSequenceIsolationService.PROBE) return
                answer.set(JSONObject().apply {
                    for (key in message.data.keySet()) put(key, message.data.get(key))
                })
                done.countDown()
            }
        })
        val connection = object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName, binder: IBinder) {
                val remote = Messenger(binder)
                endpoint.set(remote)
                runCatching { remote.send(Message.obtain(null, MobileSequenceIsolationService.PROBE).apply {
                    replyTo = reply
                    if (readonlyBootstrap) data = android.os.Bundle().apply {
                        putString("bootstrap_mode", MobileSequenceReadonlyBootstrap.PROFILE)
                    }
                }) }
                    .onFailure { answer.set(JSONObject().put("transport_failed", true)); done.countDown() }
            }
            override fun onServiceDisconnected(name: ComponentName) { done.countDown() }
            override fun onNullBinding(name: ComponentName) { done.countDown() }
            override fun onBindingDied(name: ComponentName) { done.countDown() }
        }
        val registered = AtomicReference(false)
        try {
            main.post {
                try {
                    registered.set(context.bindService(Intent(context, MobileSequenceIsolationService::class.java), connection, Context.BIND_AUTO_CREATE))
                    if (!registered.get()) done.countDown()
                } finally { bound.countDown() }
            }
            check(bound.await(5, TimeUnit.SECONDS)) { "sequence_probe_bind_timeout" }
            check(done.await(20, TimeUnit.SECONDS)) { "sequence_probe_response_timeout" }
            val result = checkNotNull(answer.get()) { "sequence_probe_no_result" }
            check(result.optBoolean("isolated")) { "sequence_probe_not_isolated" }
            check(result.optInt("uid") != android.os.Process.myUid()) { "sequence_probe_same_uid" }
            check(!result.optBoolean("internet_permission")) { "sequence_probe_has_network" }
            check(!result.optBoolean("microphone_permission")) { "sequence_probe_has_microphone" }
            check(!result.optBoolean("private_probe_readable")) { "sequence_probe_can_read_private_files" }
            check(!result.optBoolean("candidate_executed")) { "sequence_probe_executed_candidate" }
            check(!result.optBoolean("publication_test_passed")) { "sequence_probe_issued_publication_receipt" }
            result.put("probe_passed", true)
            result.put("production_sandbox_ready", false)
            return result
        } finally {
            val released = CountDownLatch(1)
            main.post {
                runCatching { endpoint.get()?.send(Message.obtain(null, MobileSequenceIsolationService.STOP)) }
                if (registered.get()) runCatching { context.unbindService(connection) }
                released.countDown()
            }
            check(released.await(5, TimeUnit.SECONDS)) { "sequence_probe_unbind_timeout" }
            check(marker.delete()) { "sequence_probe_marker_cleanup_failed" }
        }
    }
}
