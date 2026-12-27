package com.friend.ios.ble

import java.util.concurrent.atomic.AtomicBoolean

/** One elapsed-time deadline per pause. Only onPacket runs off the service's main thread. */
internal class BackgroundServerRetry(
    private val elapsedMs: () -> Long,
    private val post: (Runnable) -> Unit,
    private val retry: (engineEnded: Boolean) -> Unit,
) {
    private class Pause(val address: String, val dueMs: Long) {
        val posted = AtomicBoolean()
    }

    @Volatile private var pause: Pause? = null
    val waiting: Boolean get() = pause != null

    fun start(address: String): Long {
        pause?.let { return it.dueMs }
        val due = elapsedMs() + 10 * 60_000L
        pause = Pause(address, due)
        return due
    }

    // The audio subscription is off. Battery, button and other notifications may still arrive.
    fun onPacket(address: String) {
        val current = pause ?: return
        if (!current.address.equals(address, ignoreCase = true) || elapsedMs() < current.dueMs) return
        if (current.posted.compareAndSet(false, true)) {
            post(Runnable { if (pause === current) retryIfDue() })
        }
    }

    fun retryIfDue(engineEnded: Boolean = false): Boolean {
        val current = pause ?: return false
        if (elapsedMs() < current.dueMs) return false
        pause = null
        retry(engineEnded)
        return true
    }

    fun cancel() {
        pause = null
    }
}
