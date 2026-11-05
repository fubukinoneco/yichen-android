package com.yichen.android

import android.content.Context
import android.os.Looper

/** One application-owned library per live local scope; no view or worker lifetime is owned here. */
internal class MobilePixelAppearanceOwner(context: Context) {
    data class Selection(val scope: MobilePixelBinding, val store: MobilePixelAppearanceStore,
        val snapshot: PixelAppearanceLibrary.Snapshot, val source: MobilePixelSource)

    private val app = context.applicationContext
    private val gate = Any()
    @Volatile private var active: BoundScope? = null

    private inner class BoundScope(original: MobilePixelBinding) {
        val scope = MobilePixelBinding(original.root.absoluteFile, original.session, original.generation) {
            active === this && original.current()
        }
        // Only background load accesses this lazy. bind/clear never wait for
        // filesystem work, and UI/publication readers get the same instance.
        val store by lazy(LazyThreadSafetyMode.SYNCHRONIZED) { MobilePixelAppearanceStore(app, scope) }
    }

    fun bind(next: MobilePixelBinding?) = synchronized(gate) {
        if (next == null || !next.current()) {
            active = null
            return@synchronized
        }
        val previous = active
        if (previous != null && previous.scope.root == next.root.absoluteFile &&
            previous.scope.session == next.session && previous.scope.generation == next.generation &&
            previous.scope.current()) return@synchronized
        active = BoundScope(next)
    }

    fun clear() = bind(null)

    fun binding(): MobilePixelBinding? = active?.scope?.takeIf { it.current() }

    fun load(scope: MobilePixelBinding): Selection {
        background()
        val selected = active
        check(selected != null && selected.scope === scope && scope.current()) { "mobile.pixel.scope_changed" }
        val store = selected.store
        check(scope.current()) { "mobile.pixel.scope_changed" }
        val snapshot = store.library.snapshot()
        check(scope.current()) { "mobile.pixel.scope_changed" }
        val source = store.library.selectedSource(snapshot, scope)
        check(scope.current() && source.current()) { "mobile.pixel.scope_changed" }
        return Selection(scope, store, snapshot, source)
    }

    fun selectedSource(): MobilePixelSource? {
        background()
        val scope = binding() ?: return null
        return load(scope).source
    }

    private fun background() {
        check(Looper.myLooper() != Looper.getMainLooper()) { "mobile.pixel.background_required" }
    }
}
