package com.friend.ios.ble

/**
 * Ordinary drops use the service retry count with a 3 s floor. Discovery retirements
 * have a separate ladder starting at 1 s, reset only by successful discovery (#19453).
 * Neither path spends the durable [CccdReconnectPolicy] budget.
 */
internal class DiscoveryReconnectPolicy(
    private val baseDelayMs: Long = 1_000L,
    private val longTailDelayMs: Long = 60_000L,
) {
    private val consecutiveFailures = mutableMapOf<String, Int>()
    private val pendingRetirement = mutableSetOf<String>()

    /** Keep the first two ordinary retries fast, then back off to the saved-reconnect long tail. */
    fun ordinaryDelayMs(attempt: Int): Long {
        val step = minOf(longTailDelayMs, baseDelayMs shl minOf((attempt - 1).coerceAtLeast(0), SHIFT_CAP))
        return maxOf(3_000L, step)
    }

    /**
     * Counts one latch-confirmed discovery failure and arms the marker consumed while
     * the resulting disconnect is processed. Duplicate or late discovery failures never
     * reach here ([DiscoveryFailureRetire] rejects them before notifying).
     */
    fun onDiscoveryRetirement(address: String) {
        val key = address.uppercase()
        consecutiveFailures[key] = (consecutiveFailures[key] ?: 0) + 1
        pendingRetirement.add(key)
    }

    /**
     * The backoff delay for the disconnect the caller is now processing, or null when
     * that disconnect is ordinary (radio drop, CCCD retirement). Non-null exactly once
     * per retirement, so a later genuine disconnect of the retried link keeps its own
     * path. The original GATT status is unaffected: diagnostics never see this policy.
     */
    fun consumeRetirementBackoffMs(address: String): Long? {
        val key = address.uppercase()
        if (!pendingRetirement.remove(key)) return null
        val attempt = consecutiveFailures[key] ?: 1
        // min(60 s, 2^min(attempt-1, 6)) — the iOS OmiBleConnectionPolicy.savedRetryDelay ladder.
        return minOf(longTailDelayMs, baseDelayMs shl minOf(attempt - 1, SHIFT_CAP))
    }

    /** A complete successful discovery clears the ladder and any stale marker. */
    fun onDiscoverySucceeded(address: String) {
        val key = address.uppercase()
        consecutiveFailures.remove(key)
        pendingRetirement.remove(key)
    }

    /** A fresh connect attempt invalidates any unconsumed marker but keeps the ladder. */
    fun onConnectAttempt(address: String) {
        pendingRetirement.remove(address.uppercase())
    }

    private companion object {
        const val SHIFT_CAP = 6
    }
}
