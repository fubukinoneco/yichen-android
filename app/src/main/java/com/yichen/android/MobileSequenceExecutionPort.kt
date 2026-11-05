package com.yichen.android

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Bundle
import android.os.IBinder
import android.os.Looper
import android.os.Message
import android.os.Messenger
import android.os.ParcelFileDescriptor
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Data-only transport. It does not grant Sequence publication or tool permissions. */
class MobileSequenceExecutionPort internal constructor(context: Context) {
    private val context = context.applicationContext
    private val active = AtomicReference<Active?>()
    private class Active(val operation: String) {
        val cancelled = AtomicBoolean(false)
        val endpoint = AtomicReference<Messenger?>()
    }

    fun cancel(operation: String) {
        val current = active.get()?.takeIf { it.operation == operation } ?: return
        current.cancelled.set(true)
        runCatching { current.endpoint.get()?.send(Message.obtain(null, MobileSequenceIsolationService.STOP)) }
    }

    fun execute(operation: String, payload: String, timeoutMs: Long): String {
        check(Looper.myLooper() != Looper.getMainLooper()) { "sequence_execution_requires_worker" }
        require(operation.matches(Regex("[A-Za-z0-9_.:-]{1,192}")))
        require(timeoutMs in 1_000L..180_000L)
        val bytes = payload.toByteArray(Charsets.UTF_8)
        require(bytes.size <= MobileSequenceIsolationService.MAX_REQUEST_BYTES)
        val current = Active(operation)
        check(active.compareAndSet(null, current)) { "sequence_isolated_owner_busy" }
        try {
            return executeIsolated(current, bytes, timeoutMs)
        } finally {
            cancel(operation)
            active.compareAndSet(current, null)
        }
    }

    private fun executeIsolated(current: Active, bytes: ByteArray, timeoutMs: Long): String {
        val operation = current.operation
        val input = ParcelFileDescriptor.createPipe()
        val output = try { ParcelFileDescriptor.createPipe() } catch (error: Throwable) {
            input.forEach { runCatching { it.close() } }
            throw error
        }
        val io = Executors.newFixedThreadPool(2)
        val completed = CountDownLatch(1)
        val result = AtomicReference<String?>()
        val error = AtomicReference<String?>()
        var registered = false
        val connection = object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName, binder: IBinder) {
                val endpoint = Messenger(binder)
                current.endpoint.set(endpoint)
                if (current.cancelled.get()) {
                    cancel(operation)
                    completed.countDown()
                    return
                }
                try {
                    endpoint.send(Message.obtain(null, MobileSequenceIsolationService.EXECUTE).apply {
                        data = Bundle().apply {
                            putParcelable("input", input[0])
                            putParcelable("output", output[1])
                            putLong("timeout_ms", timeoutMs)
                        }
                    })
                } catch (failure: Throwable) {
                    error.set(failure.javaClass.simpleName)
                    completed.countDown()
                } finally {
                    runCatching { input[0].close() }
                    runCatching { output[1].close() }
                }
            }
            // EOF is the result boundary; a process exit may race the completed pipe read.
            override fun onServiceDisconnected(name: ComponentName) = Unit
            override fun onBindingDied(name: ComponentName) = Unit
            override fun onNullBinding(name: ComponentName) {
                error.set("NullBinding")
                completed.countDown()
            }
        }
        try {
            registered = context.bindIsolatedService(
                Intent(context, MobileSequenceIsolationService::class.java), Context.BIND_AUTO_CREATE,
                "sequence_" + UUID.randomUUID().toString().replace("-", ""), context.mainExecutor, connection)
            check(registered) { "sequence_isolated_bind_failed" }
            io.execute {
                try {
                    ParcelFileDescriptor.AutoCloseOutputStream(input[1]).use { it.write(bytes) }
                } catch (failure: Throwable) {
                    error.compareAndSet(null, failure.javaClass.simpleName)
                    completed.countDown()
                }
            }
            io.execute {
                try {
                    val value = ParcelFileDescriptor.AutoCloseInputStream(output[0]).use { source ->
                        val buffer = ByteArrayOutputStream()
                        val chunk = ByteArray(32 * 1024)
                        while (true) {
                            val count = source.read(chunk)
                            if (count < 0) break
                            check(buffer.size() + count <= MobileSequenceIsolationService.MAX_ENVELOPE_BYTES)
                            buffer.write(chunk, 0, count)
                        }
                        buffer.toString(Charsets.UTF_8.name())
                    }
                    check(value.isNotEmpty())
                    result.set(value)
                } catch (failure: Throwable) {
                    error.compareAndSet(null, failure.javaClass.simpleName)
                } finally { completed.countDown() }
            }
            check(completed.await(timeoutMs + 2_000L, TimeUnit.MILLISECONDS)) { "sequence_isolated_timeout" }
            check(!current.cancelled.get()) { "sequence_isolated_cancelled" }
            check(error.get() == null) { "sequence_isolated_transport_failed" }
            val answer = checkNotNull(result.get()) { "sequence_isolated_no_result" }
            val decoded = JSONObject(answer)
            check(decoded.getBoolean("isolated") && decoded.getInt("uid") != android.os.Process.myUid())
            check(!decoded.getBoolean("internet_permission") && !decoded.getBoolean("microphone_permission"))
            check(decoded.getString("runner_profile") == MobileSequenceReadonlyBootstrap.PROFILE)
            return answer
        } finally {
            cancel(operation)
            if (registered) runCatching { context.unbindService(connection) }
            (input + output).forEach { runCatching { it.close() } }
            io.shutdownNow()
        }
    }
}
