package com.friend.ios.ble

/**
 * Unestablished or rapid (status 133 / null connectGatt) failures back off from 3 s to 60 s,
 * while established drops keep the 3 s re-park delay. Discovery retirements have a separate
 * ladder starting at 1 s, reset only by successful discovery (#19453). Neither path spends
 * the durable [CccdReconnectPolicy] budget.
 */
internal class DiscoveryReconnectPolicy(
    private val baseDelayMs: Long = 1_000L,
    private val longTailDelayMs: Long = 60_000L,
) {
    private val consecutiveFailures = mutableMapOf<String, Int>()
    private val pendingRetirement = mutableSetOf<String>()

    /**
     * Back off unestablished or status-133 failures to the 60 s long tail; keep established
     * link drops at the 3 s re-park floor.
     */
    fun ordinaryDelayMs(attempt: Int, established: Boolean = false, status: Int = GATT_ERROR_STATUS): Long {
        if (established && status != GATT_ERROR_STATUS) return ORDINARY_FLOOR_MS
        val step = minOf(longTailDelayMs, baseDelayMs shl minOf((attempt - 1).coerceAtLeast(0), SHIFT_CAP))
        return maxOf(ORDINARY_FLOOR_MS, step)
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
        const val ORDINARY_FLOOR_MS = 3_000L
        const val GATT_ERROR_STATUS = 133
    }
}
