package com.friend.ios.ble

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class BackgroundServerRetryTest {
    private var now = 91_234L
    private var reads = 0
    private val main = ArrayDeque<Runnable>()
    private val attempts = mutableListOf<Long>()
    private val retry = BackgroundServerRetry({ reads++; now }, main::addLast) { attempts.add(now) }

    @Test fun `normal streaming does not read the clock or post per packet`() {
        repeat(100) { retry.onPacket("AA") }
        assertEquals(0, reads)
        assertTrue(main.isEmpty())
    }

    @Test fun `only the paused pendant can wake the service at ten minutes`() {
        val due = retry.start("AA")
        assertEquals(now + 600_000L, due)
        now = due - 1
        retry.onPacket("AA")
        retry.retryIfDue() // Network available again.
        assertTrue(retry.waiting)
        assertTrue(attempts.isEmpty())
        assertEquals(due, retry.start("AA"))

        now = due
        retry.onPacket("BB")
        assertTrue(main.isEmpty())
        repeat(100) { retry.onPacket("aa") }
        assertEquals(1, main.size)
        assertTrue(attempts.isEmpty())
        main.removeFirst().run()
        retry.retryIfDue() // Delayed alarm.
        assertEquals(listOf(due), attempts)
        assertFalse(retry.waiting)
    }

    @Test fun `a late alarm still retries without any notifications`() {
        retry.start("AA")
        now += 1_050_000L
        retry.retryIfDue()
        retry.onPacket("AA")
        assertTrue(main.isEmpty())
        assertEquals(listOf(now), attempts)
    }

    @Test fun `engine handover respects the deadline and keeps the subscription handover on retry`() {
        val handovers = mutableListOf<Boolean>()
        val gate = BackgroundServerRetry({ now }, main::addLast) { handovers.add(it) }
        val due = gate.start("AA")
        assertFalse(gate.retryIfDue(engineEnded = true))
        now = due
        gate.onPacket("AA")
        assertTrue(gate.retryIfDue(engineEnded = true))
        main.removeFirst().run()
        assertEquals(listOf(true), handovers)
    }

    @Test fun `alarm wins the race and a queued packet cannot consume the next pause`() {
        val first = retry.start("AA")
        now = first
        retry.onPacket("AA")
        retry.retryIfDue()
        val second = retry.start("AA")
        assertEquals(first + 600_000L, second)
        now = second - 1
        retry.retryIfDue()
        now = second
        main.removeFirst().run()
        assertEquals(listOf(first), attempts)
        assertTrue(retry.waiting)
        retry.onPacket("AA")
        main.removeFirst().run()
        assertEquals(listOf(first, second), attempts)
    }

    @Test fun `service destruction invalidates both queued notifications and alarms`() {
        now = retry.start("AA")
        retry.onPacket("AA")
        retry.cancel()
        main.removeFirst().run()
        retry.retryIfDue()
        assertFalse(retry.waiting)
        assertTrue(attempts.isEmpty())
    }
}
