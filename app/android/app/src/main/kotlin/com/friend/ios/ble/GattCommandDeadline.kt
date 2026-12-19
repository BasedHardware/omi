package com.friend.ios.ble

import java.util.concurrent.atomic.AtomicBoolean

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

/**
 * Queued GATT characteristic read/write command with single-shot settlement.
 *
 * Slot registration in [slots] happens only when [run] executes at the head of the GATT queue
 * (never at enqueue time), preventing overlapping calls for the same characteristic key from
 * overwriting each other's completion callbacks.
 */
internal class QueuedCharacteristicCommand<T>(
    val address: String,
    val key: String,
    val gatt: Any,
    private val isConnected: () -> Boolean,
    private val slots: MutableMap<String, QueuedCharacteristicCommand<T>>,
    private val deadlines: GattCommandDeadline,
    private val completeCommand: (Runnable) -> Unit,
    private val registerSlot: Boolean = true,
    private val rejectedMessage: String,
    private val timeoutMessage: String,
    private val start: () -> Boolean,
    private val onStartRejected: (() -> Unit)? = null,
    private val onTimeout: (() -> Unit)? = null,
    private val onSettle: (Result<T>) -> Unit,
) : Runnable {
    private val settled = AtomicBoolean(false)

    @Volatile
    private var cancelDeadline: (() -> Unit)? = null

    override fun run() {
        if (settled.get()) {
            completeCommand(this)
            return
        }
        if (!isConnected()) {
            fail(Exception("Peripheral disconnected"))
            completeCommand(this)
            return
        }
        if (registerSlot) {
            // Arm before publishing the slot so an immediate/concurrent callback cancels this exact timer.
            cancelDeadline = deadlines.arm(this) {
                if (slots.remove(key, this)) {
                    onTimeout?.invoke()
                    settle(Result.failure(Exception(timeoutMessage)))
                }
            }
            slots[key] = this
            if (settled.get()) {
                slots.remove(key, this)
                cancelDeadline?.invoke()
                cancelDeadline = null
                completeCommand(this)
                return
            }
        }
        val accepted = try {
            start()
        } catch (e: Exception) {
            if (registerSlot) slots.remove(key, this)
            if (!settled.get()) {
                onStartRejected?.invoke()
                settle(Result.failure(e))
            }
            completeCommand(this)
            return
        }
        if (!accepted) {
            if (registerSlot) slots.remove(key, this)
            if (!settled.get()) {
                onStartRejected?.invoke()
                settle(Result.failure(Exception(rejectedMessage)))
            }
            completeCommand(this)
            return
        }
        if (!registerSlot) {
            completeCommand(this)
        }
    }

    fun onCallback(result: Result<T>) {
        settle(result)
        completeCommand(this)
    }

    fun fail(error: Exception) {
        if (registerSlot) slots.remove(key, this)
        settle(Result.failure(error))
    }

    private fun settle(result: Result<T>): Boolean {
        if (!settled.compareAndSet(false, true)) return false
        cancelDeadline?.invoke()
        cancelDeadline = null
        onSettle(result)
        return true
    }

    companion object {
        fun <T> completeMatching(
            slots: MutableMap<String, QueuedCharacteristicCommand<T>>,
            key: String,
            gatt: Any,
            result: Result<T>,
        ): Boolean {
            val command = slots[key] ?: return false
            if (command.gatt !== gatt || !slots.remove(key, command)) return false
            command.onCallback(result)
            return true
        }

        fun <T> failAddress(
            slots: MutableMap<String, QueuedCharacteristicCommand<T>>,
            address: String,
            error: Exception,
        ) {
            for (entry in slots.entries.toList()) {
                if (entry.value.address == address && slots.remove(entry.key, entry.value)) {
                    entry.value.fail(error)
                }
            }
        }
    }
}
