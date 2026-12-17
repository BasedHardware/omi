package com.friend.ios.sync

/**
 * Constants and pure policy for the recording-transfer keep-alive.
 *
 * The service holds a dataSync FGS + PARTIAL_WAKE_LOCK only while Dart reports
 * an in-flight BLE/cloud transfer (#5221). Lifetime decisions live here so
 * they can be unit-tested without Robolectric.
 */
internal object SyncTransferKeepAlivePolicy {
    const val METHOD_CHANNEL = "com.friend.ios/sync_transfer"
    const val NOTIFICATION_CHANNEL_ID = "omi_sync_transfer_channel"
    const val NOTIFICATION_CHANNEL_NAME = "Omi Recording Sync"
    const val NOTIFICATION_ID = 2003 // BLE 2001, phone-mic 2002
    const val WAKE_LOCK_TAG = "omi:sync-transfer"
    const val WAKE_LOCK_TIMEOUT_MS = 5 * 60 * 1000L
    const val WAKE_LOCK_ROLLBACK_TIMEOUT_MS = 3 * 60 * 60 * 1000L
    const val WAKE_LOCK_RENEW_INTERVAL_MS = 60 * 1000L
    const val DEFAULT_NOTIFICATION_TITLE = "Omi"
    const val DEFAULT_NOTIFICATION_TEXT = "Syncing recordings"

    fun resolveNotificationText(requested: String?): String {
        val trimmed = requested?.trim().orEmpty()
        return trimmed.ifEmpty { DEFAULT_NOTIFICATION_TEXT }
    }
}

/** One service instance owns the wake lock. Binder-side progress only queues renewal. */
internal class SyncTransferWakeLock(
    private val boundedWakeLockEnabled: Boolean,
    private val acquire: (timeoutMs: Long) -> Unit,
    private val release: () -> Unit,
) {
    class Progress internal constructor(val observedAtMs: Long)

    private var isServiceRunning = false
    private var renewAfter = Long.MAX_VALUE
    private var pending: Progress? = null

    @Synchronized
    fun start(nowMs: Long) {
        isServiceRunning = true
        pending = null
        val timeout = if (boundedWakeLockEnabled) {
            SyncTransferKeepAlivePolicy.WAKE_LOCK_TIMEOUT_MS
        } else {
            SyncTransferKeepAlivePolicy.WAKE_LOCK_ROLLBACK_TIMEOUT_MS
        }
        acquire(timeout)
        renewAfter = nowMs + SyncTransferKeepAlivePolicy.WAKE_LOCK_RENEW_INTERVAL_MS
    }

    @Synchronized
    fun claimProgress(nowMs: Long): Progress? {
        if (!isServiceRunning || !boundedWakeLockEnabled || pending != null || nowMs < renewAfter) return null
        return Progress(nowMs).also { pending = it }
    }

    @Synchronized
    fun renew(ticket: Progress, nowMs: Long) {
        if (pending !== ticket) return
        pending = null
        if (nowMs - ticket.observedAtMs >= SyncTransferKeepAlivePolicy.WAKE_LOCK_TIMEOUT_MS) return
        acquire(SyncTransferKeepAlivePolicy.WAKE_LOCK_TIMEOUT_MS)
        renewAfter = nowMs + SyncTransferKeepAlivePolicy.WAKE_LOCK_RENEW_INTERVAL_MS
    }

    @Synchronized
    fun stop() {
        isServiceRunning = false
        renewAfter = Long.MAX_VALUE
        pending = null
        release()
    }
}
