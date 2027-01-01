package com.friend.ios.ble

/** A queued setup operation whose callback and deadline belong to this GATT and command. */
internal class GattSetupTimeout(
    private val gatt: Any,
    private val operation: Operation,
    private val isConnected: () -> Boolean,
    private val ownsCommand: (Runnable) -> Boolean,
    private val completeCommand: (Runnable) -> Unit,
    private val schedule: (Runnable, Long) -> Unit,
    private val cancel: (Runnable) -> Unit,
    private val start: () -> Boolean,
    private val onResult: (Int?) -> Unit,
    private val onTimeout: () -> Unit,
) : Runnable {
    enum class Operation { DISCOVER_SERVICES, REQUEST_MTU }

    private var awaitingCallback = false
    private val deadline = Runnable {
        if (awaitingCallback && ownsCommand(this)) {
            awaitingCallback = false
            completeCommand(this)
            if (isConnected()) onTimeout()
        }
    }

    override fun run() {
        if (!isConnected()) {
            completeCommand(this)
            return
        }
        if (!start()) {
            completeCommand(this)
            if (isConnected()) onResult(null)
            return
        }
        awaitingCallback = true
        schedule(deadline, TIMEOUT_MS)
    }

    fun onCallback(gatt: Any, operation: Operation, status: Int) {
        if (!awaitingCallback || !matches(gatt, operation) || !ownsCommand(this)) return
        awaitingCallback = false
        cancelDeadline()
        completeCommand(this)
        if (isConnected()) onResult(status)
    }

    fun matches(gatt: Any, operation: Operation): Boolean = this.gatt === gatt && this.operation == operation

    fun cancelDeadline() {
        cancel(deadline)
    }

    companion object {
        private const val TIMEOUT_MS = 8_000L
    }
}
