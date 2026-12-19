package com.friend.ios.ble

import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class GattCommandDeadlineTest {
    @Test
    fun missingCallbackFailsCommandAndReleasesQueueAfterTenSeconds() {
        val fixture = Fixture()
        val timeouts = mutableListOf<String>()
        val command = Runnable {}
        val next = Runnable {}
        fixture.queue.addAll(listOf(command, next))
        fixture.deadlines.arm(command) { timeouts += "read" }

        fixture.advance(9_999)
        assertSame(command, fixture.queue.first())
        assertTrue(timeouts.isEmpty())

        fixture.advance(1)
        assertEquals(listOf("read"), timeouts)
        assertSame(next, fixture.queue.first())
    }

    @Test
    fun callbackCancelsDeadlineAndLateDeadlineCannotReleaseNextCommand() {
        val fixture = Fixture()
        val command = Runnable {}
        val next = Runnable {}
        fixture.queue.addAll(listOf(command, next))
        val cancel = fixture.deadlines.arm(command) { error("timed out after callback") }
        val deadline = fixture.scheduled.single().task

        cancel()
        fixture.complete(command)
        assertTrue(fixture.scheduled.isEmpty())
        // A deadline already dispatched when it was cancelled is a no-op.
        deadline.run()
        assertSame(next, fixture.queue.first())
    }

    @Test
    fun deadlineAfterPeripheralCleanupIsNoOp() {
        val fixture = Fixture()
        val command = Runnable {}
        fixture.queue.add(command)
        fixture.deadlines.arm(command) { error("timed out after cleanup") }
        fixture.queue.clear()
        val replacement = Runnable {}
        fixture.queue.add(replacement)

        fixture.advance(10_000)
        assertSame(replacement, fixture.queue.first())
    }

    @Test
    fun rssiReadHoldsQueueUntilCallback() {
        val fixture = Fixture()
        val write = Runnable {}
        val rssi = QueuedRssiRead(Any(), read = { true }, deadlines = fixture.deadlines, completeCommand = fixture::complete)
        fixture.queue.addAll(listOf(rssi, write))
        rssi.run()

        // The write cannot start while the RSSI read is outstanding.
        assertSame(rssi, fixture.queue.first())
        rssi.onCallback()
        assertSame(write, fixture.queue.first())
        assertTrue(fixture.scheduled.isEmpty())
    }

    @Test
    fun rssiReadWithoutCallbackReleasesQueue() {
        val fixture = Fixture()
        val write = Runnable {}
        val rssi = QueuedRssiRead(Any(), read = { true }, deadlines = fixture.deadlines, completeCommand = fixture::complete)
        fixture.queue.addAll(listOf(rssi, write))
        rssi.run()

        fixture.advance(GattCommandDeadline.TIMEOUT_MS)
        assertSame(write, fixture.queue.first())
    }

    @Test
    fun rejectedRssiReadReleasesQueueAtOnce() {
        val fixture = Fixture()
        val rssi = QueuedRssiRead(Any(), read = { false }, deadlines = fixture.deadlines, completeCommand = fixture::complete)
        fixture.queue.add(rssi)
        rssi.run()

        assertTrue(fixture.queue.isEmpty())
        assertTrue(fixture.scheduled.isEmpty())
    }

    private class Fixture {
        data class Scheduled(val task: Runnable, val at: Long)

        val queue = ArrayDeque<Runnable>()
        val scheduled = mutableListOf<Scheduled>()
        private var now = 0L

        val deadlines = GattCommandDeadline(
            ownsCommand = { queue.firstOrNull() === it },
            completeCommand = ::complete,
            schedule = { task, delay -> scheduled.add(Scheduled(task, now + delay)) },
            cancel = { task -> scheduled.removeAll { it.task === task } },
        )

        fun complete(command: Runnable) {
            if (queue.firstOrNull() === command) queue.removeFirst()
        }

        fun advance(delta: Long) {
            now += delta
            val due = scheduled.filter { it.at <= now }
            scheduled.removeAll(due)
            due.forEach { it.task.run() }
        }
    }
}
