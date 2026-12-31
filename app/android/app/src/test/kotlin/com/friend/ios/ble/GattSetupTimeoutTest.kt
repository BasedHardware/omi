package com.friend.ios.ble

import com.friend.ios.ble.GattSetupTimeout.Operation
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class GattSetupTimeoutTest {
    @Test
    fun missingDiscoveryCallbackRetiresGattAndAllowsReplacementToSubscribe() {
        val fixture = Fixture()
        val gatt = fixture.connect()
        val command = fixture.startSetup(gatt, Operation.DISCOVER_SERVICES)
        fixture.advance(7_999)
        assertSame(command, fixture.queue.first())
        assertSame(gatt, fixture.connected)

        fixture.advance(1)
        assertEquals(listOf(command), fixture.completed)
        assertTrue(fixture.queue.isEmpty())
        assertEquals(0, gatt.setupResults)
        assertNull(fixture.connected)
        assertTrue(gatt.disconnected && gatt.closed)
        assertEquals(listOf(gatt.hashCode() to OmiBleManager.DISCOVERY_TIMEOUT_STATUS), fixture.disconnects)

        val replacement = fixture.connect()
        val replacementCommand = fixture.startSetup(replacement, Operation.DISCOVER_SERVICES)
        // A callback from the retired link cannot complete the replacement's setup.
        replacementCommand.onCallback(gatt, Operation.DISCOVER_SERVICES, 0)
        assertSame(replacementCommand, fixture.queue.first())
        assertEquals(0, replacement.setupResults)
        replacementCommand.onCallback(replacement, Operation.DISCOVER_SERVICES, 0)
        assertEquals(1, replacement.setupResults)

        fixture.subscribe(replacement)
        assertTrue(replacement.audioSubscribed)
        assertFalse(gatt.audioSubscribed)
        assertTrue(fixture.queue.isEmpty())
    }

    @Test
    fun missingMtuCallbackReleasesQueueAndProceedsAtAvailableMtu() {
        val fixture = Fixture()
        val gatt = fixture.connect()
        val command = fixture.startSetup(gatt, Operation.REQUEST_MTU)
        fixture.advance(7_999)
        assertSame(command, fixture.queue.first())
        assertEquals(0, gatt.setupResults)

        fixture.advance(1)
        assertEquals(listOf(command), fixture.completed)
        assertTrue(fixture.queue.isEmpty())
        assertEquals(1, gatt.setupResults)
        assertSame(gatt, fixture.connected)
        assertFalse(gatt.disconnected || gatt.closed)
        assertTrue(fixture.disconnects.isEmpty())

        // A late onMtuChanged after fallback cannot invoke readiness a second time.
        command.onCallback(gatt, Operation.REQUEST_MTU, 0)
        assertEquals(1, gatt.setupResults)

        // The live link proceeds directly to audio CCCD subscription.
        fixture.subscribe(gatt)
        assertTrue(gatt.audioSubscribed)
        assertTrue(fixture.queue.isEmpty())
    }

    @Test
    fun matchingCallbackCancelsDeadlineAndCompletesOnlyItsOwnCommand() {
        val fixture = Fixture()
        val gatt = fixture.connect()
        val command = fixture.startSetup(gatt, Operation.REQUEST_MTU)
        val deadline = fixture.scheduled.single().task
        val next = Runnable {}
        fixture.queue.add(next)

        command.onCallback(gatt, Operation.DISCOVER_SERVICES, 0)
        assertSame(command, fixture.queue.first())

        command.onCallback(gatt, Operation.REQUEST_MTU, 0)
        assertTrue(fixture.scheduled.isEmpty())
        // Simulate a deadline already dispatched when it was cancelled.
        deadline.run()
        command.onCallback(gatt, Operation.REQUEST_MTU, 0)

        assertEquals(1, gatt.setupResults)
        assertSame(next, fixture.queue.first())
        assertSame(gatt, fixture.connected)
        assertTrue(fixture.disconnects.isEmpty())
    }

    @Test
    fun rejectedMtuRequestReleasesQueueAndKeepsDefaultMtuFallback() {
        val fixture = Fixture()
        val gatt = fixture.connect()
        fixture.startSetup(gatt, Operation.REQUEST_MTU, accepted = false)

        assertEquals(1, gatt.setupResults)
        assertTrue(fixture.queue.isEmpty())
        assertTrue(fixture.scheduled.isEmpty())
        assertSame(gatt, fixture.connected)
    }

    private class FakeGatt {
        var setupResults = 0
        var disconnected = false
        var closed = false
        var audioSubscribed = false
    }

    private class Fixture {
        data class Scheduled(val task: Runnable, val at: Long)

        var connected: FakeGatt? = null
        val queue = ArrayDeque<Runnable>()
        val completed = mutableListOf<Runnable>()
        val disconnects = mutableListOf<Pair<Int, Int>>()
        val scheduled = mutableListOf<Scheduled>()
        private var now = 0L

        private val retire = DiscoveryFailureRetire<FakeGatt>(
            releaseTrackedLink = { gatt ->
                if (connected !== gatt) false else {
                    connected = null
                    true
                }
            },
            cleanupPeripheral = { queue.clear() },
            disconnectLink = { it.disconnected = true },
            closeLink = { it.closed = true },
            notifyDisconnected = { _, hash, status -> disconnects.add(hash to status) },
        )

        fun connect() = FakeGatt().also { connected = it }

        fun startSetup(gatt: FakeGatt, operation: Operation, accepted: Boolean = true): GattSetupTimeout =
            GattSetupTimeout(
                gatt = gatt,
                operation = operation,
                isConnected = { connected === gatt },
                ownsCommand = ::ownsCommand,
                completeCommand = ::completeCommand,
                schedule = ::schedule,
                cancel = ::cancel,
                start = { accepted },
                onResult = { gatt.setupResults++ },
                onTimeout = {
                    if (operation == Operation.REQUEST_MTU) {
                        gatt.setupResults++
                    } else {
                        retire.onDiscoveryFailed(gatt, "AA", gatt.hashCode(), OmiBleManager.DISCOVERY_TIMEOUT_STATUS)
                    }
                },
            ).also {
                queue.add(it)
                queue.first().run()
            }

        fun subscribe(gatt: FakeGatt) {
            val cccdWrites = CccdWriteCoordinator<FakeGatt, Any>(
                isConnected = { connected === it },
                ownsCommand = ::ownsCommand,
                scheduleTimeout = { schedule(it, 15_000) },
                cancelTimeout = ::cancel,
                completeCommand = ::completeCommand,
                retireConnection = { error("Unexpected CCCD timeout") },
            )
            val descriptor = Any()
            lateinit var write: CccdWriteCoordinator.Write<FakeGatt, Any>
            val command = Runnable { cccdWrites.start(write) { true } }
            write = cccdWrites.register(gatt, descriptor, command) { gatt.audioSubscribed = it.isSuccess }
            queue.add(command)
            queue.first().run()
            cccdWrites.onDescriptorWrite(gatt, descriptor, Result.success(Unit))
        }

        fun advance(delta: Long) {
            now += delta
            val due = scheduled.filter { it.at <= now }
            scheduled.removeAll(due)
            due.forEach { it.task.run() }
        }

        private fun ownsCommand(command: Runnable) = queue.firstOrNull() === command

        private fun completeCommand(command: Runnable) {
            if (ownsCommand(command)) {
                completed.add(queue.removeFirst())
            }
        }

        private fun schedule(task: Runnable, delay: Long) {
            scheduled.add(Scheduled(task, now + delay))
        }

        private fun cancel(task: Runnable) {
            scheduled.removeAll { it.task === task }
        }
    }
}
