package com.yichen.android

import org.json.JSONObject
import java.math.BigDecimal
import java.math.RoundingMode
import java.util.Locale

internal data class BeichenTokenCount(val tokens: Long, val requests: Long) {
    val reported: Long? get() = tokens.takeIf { requests > 0L }
}

internal data class BeichenTokenUsageWindow(
    val requests: Long,
    val total: BeichenTokenCount,
    val input: BeichenTokenCount,
    val output: BeichenTokenCount,
    val cached: BeichenTokenCount,
    val cacheInputTokens: Long,
    val reasoning: BeichenTokenCount,
) {
    val uncached: BeichenTokenCount get() = BeichenTokenCount(cacheInputTokens - cached.tokens, cached.requests)

    companion object {
        fun parse(value: JSONObject): BeichenTokenUsageWindow {
            fun counter(key: String): Long = when (val raw = value.opt(key)) {
                is Int -> raw.toLong()
                is Long -> raw
                else -> throw IllegalArgumentException("Invalid usage counter: $key")
            }.also { require(it >= 0L) }

            val requests = counter("requests")
            fun count(tokensKey: String, requestsKey: String): BeichenTokenCount {
                val tokens = counter(tokensKey)
                val observed = counter(requestsKey)
                require(observed <= requests && (observed > 0L || tokens == 0L))
                return BeichenTokenCount(tokens, observed)
            }

            val cached = count("cached_tokens", "cache_requests")
            val cacheInput = counter("cache_input_tokens")
            require(cached.tokens <= cacheInput && (cached.requests > 0L || cacheInput == 0L))
            return BeichenTokenUsageWindow(requests, count("total_tokens", "usage_requests"),
                count("input_tokens", "input_requests"), count("output_tokens", "output_requests"),
                cached, cacheInput, count("reasoning_tokens", "reasoning_requests"))
        }
    }
}

internal data class BeichenTokenUsageSnapshot(
    val today: BeichenTokenUsageWindow,
    val lastSevenDays: BeichenTokenUsageWindow,
    val allTime: BeichenTokenUsageWindow,
    val incomplete: Boolean = false,
) {
    companion object {
        fun parse(value: JSONObject) = BeichenTokenUsageSnapshot(
            BeichenTokenUsageWindow.parse(value.getJSONObject("today")),
            BeichenTokenUsageWindow.parse(value.getJSONObject("last_7_days")),
            BeichenTokenUsageWindow.parse(value.getJSONObject("all_time")),
            if (value.has("incomplete")) value.opt("incomplete") as? Boolean
                ?: throw IllegalArgumentException("Invalid usage completeness") else false,
        )
    }
}

internal object BeichenTokenUsageFormat {
    data class Count(val text: String, val approximate: Boolean = false)

    private val units = listOf(1_000_000_000_000L to "\u4e07\u4ebf", 100_000_000L to "\u4ebf", 10_000L to "\u4e07")

    fun exact(value: Long): String = String.format(Locale.SIMPLIFIED_CHINESE, "%,d", value)

    fun compact(value: Long): Count {
        val (scale, unit) = units.firstOrNull { value >= it.first } ?: return Count(exact(value))
        val portion = BigDecimal.valueOf(value).divide(BigDecimal.valueOf(scale), 2, RoundingMode.DOWN)
        // Keep the earned unit. For instance, 99,999,999 never becomes 1 yi.
        return Count(portion.stripTrailingZeros().toPlainString() + unit, value % (scale / 100L) != 0L)
    }

    fun cacheRate(window: BeichenTokenUsageWindow): String? {
        val hits = window.cached.reported ?: return null
        val input = window.cacheInputTokens.takeIf { it > 0L } ?: return null
        val percent = BigDecimal.valueOf(hits).movePointRight(2).divide(BigDecimal.valueOf(input), 1, RoundingMode.DOWN)
        return if (hits > 0L && percent.signum() == 0) "<0.1%" else percent.stripTrailingZeros().toPlainString() + "%"
    }
}

/** A page wait is independent of the underlying request and of the chat runtime. Main-thread only. */
internal class BeichenTokenUsageRead(
    private val read: (MobileBridgeScopeFence.Ticket, (BeichenTokenUsageSnapshot?) -> Unit) -> Unit,
    private val changed: (State) -> Unit,
) {
    sealed interface State {
        data object Hidden : State
        data object IdentityUnavailable : State
        data object Loading : State
        data object Failed : State
        data class Ready(val snapshot: BeichenTokenUsageSnapshot) : State
    }

    private var ticket: MobileBridgeScopeFence.Ticket? = null
    private var pending: Any? = null
    var state: State = State.Hidden
        private set

    fun project(visible: Boolean, authority: MobileBridgeScopeFence.Ticket?) {
        val current = authority.takeIf { visible }
        if (ticket != current) {
            pending = null
            ticket = current
            if (current != null) { refresh(); return }
        }
        if (current == null) update(if (visible) State.IdentityUnavailable else State.Hidden)
    }

    fun refresh() {
        val authority = ticket ?: return
        if (pending != null) return
        val attempt = Any()
        pending = attempt
        update(State.Loading)
        read(authority) { result ->
            if (pending === attempt && ticket == authority) {
                pending = null
                update(result?.let { State.Ready(it) } ?: State.Failed)
            }
        }
    }

    private fun update(next: State) {
        if (state != next) {
            state = next
            changed(next)
        }
    }
}
