package com.friend.ios.ble

/**
 * Releases the GATT queue when a started read/write/RSSI command never gets its callback.
 * Without it the queue head is held until disconnect and every later operation stalls.
 * The 10 s budget matches the iOS characteristic operation deadline.
 */
internal class GattCommandDeadline(
    private val ownsCommand: (Runnable) -> Boolean,
    private val completeCommand: (Runnable) -> Unit,
    private val schedule: (Runnable, Long) -> Unit,
    private val cancel: (Runnable) -> Unit,
) {
    /** Arms [command]'s deadline and returns its cancel action. A deadline for a command that no longer owns the queue is a no-op. */
    fun arm(command: Runnable, onTimeout: () -> Unit): () -> Unit {
        val deadline = Runnable {
            if (ownsCommand(command)) {
                onTimeout()
                completeCommand(command)
            }
        }
        schedule(deadline, TIMEOUT_MS)
        return { cancel(deadline) }
    }

    companion object {
        const val TIMEOUT_MS = 10_000L
    }
}

/** A queued RSSI read: Android allows one outstanding GATT operation, so RSSI must not bypass the queue. */
internal class QueuedRssiRead(
    val gatt: Any,
    private val read: () -> Boolean,
    private val deadlines: GattCommandDeadline,
    private val completeCommand: (Runnable) -> Unit,
) : Runnable {
    private var cancelDeadline: (() -> Unit)? = null

    override fun run() {
        if (!read()) {
            completeCommand(this)
            return
        }
        cancelDeadline = deadlines.arm(this) {}
    }

    fun onCallback() {
        cancelDeadline?.invoke()
        cancelDeadline = null
        completeCommand(this)
    }
}
