package com.friend.ios.ble

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.ConcurrentHashMap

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

    @Test
    fun overlappingWritesOnSameKeyCompleteOnceEachWithZeroTimeoutReply() {
        val fixture = CharacteristicQueueFixture()
        val results1 = mutableListOf<Result<Unit>>()
        val results2 = mutableListOf<Result<Unit>>()

        fixture.enqueueWrite("aa:bb:svc:char", results1)
        fixture.enqueueWrite("aa:bb:svc:char", results2)

        assertEquals(listOf("aa:bb:svc:char"), fixture.started)
        assertTrue(results1.isEmpty())
        assertTrue(results2.isEmpty())

        assertTrue(fixture.ackWrite("aa:bb:svc:char", Result.success(Unit)))
        assertEquals(1, results1.size)
        assertTrue(results1.single().isSuccess)
        assertTrue(results2.isEmpty())
        assertEquals(2, fixture.started.size)

        assertTrue(fixture.ackWrite("aa:bb:svc:char", Result.success(Unit)))
        assertEquals(1, results2.size)
        assertTrue(results2.single().isSuccess)
        assertTrue(fixture.queue.isEmpty())
        assertTrue(fixture.writeSlots.isEmpty())

        fixture.advance(GattCommandDeadline.TIMEOUT_MS)
        assertEquals(1, results1.size)
        assertEquals(1, results2.size)
    }

    @Test
    fun overlappingReadsOnSameKeyCompleteOnceEachWithZeroTimeoutReply() {
        val fixture = CharacteristicQueueFixture()
        val results1 = mutableListOf<Result<ByteArray>>()
        val results2 = mutableListOf<Result<ByteArray>>()

        fixture.enqueueRead("aa:bb:svc:char", results1)
        fixture.enqueueRead("aa:bb:svc:char", results2)

        assertEquals(1, fixture.started.size)
        assertTrue(fixture.ackRead("aa:bb:svc:char", Result.success(byteArrayOf(1))))
        assertEquals(1, results1.size)
        assertEquals(1, results1.single().getOrThrow().single().toInt())
        assertEquals(2, fixture.started.size)

        assertTrue(fixture.ackRead("aa:bb:svc:char", Result.success(byteArrayOf(2))))
        assertEquals(1, results2.size)
        assertEquals(2, results2.single().getOrThrow().single().toInt())
        assertTrue(fixture.queue.isEmpty())
        assertTrue(fixture.readSlots.isEmpty())

        fixture.advance(GattCommandDeadline.TIMEOUT_MS)
        assertEquals(1, results1.size)
        assertEquals(1, results2.size)
    }

    @Test
    fun timedOutCommandSettlesOnceAndLateAckCannotDoubleReplyOrReleaseNextCommand() {
        val fixture = CharacteristicQueueFixture()
        val results1 = mutableListOf<Result<Unit>>()
        val results2 = mutableListOf<Result<Unit>>()

        fixture.enqueueWrite("aa:bb:svc:char1", results1)
        val cmd2 = fixture.enqueueWrite("aa:bb:svc:char2", results2)

        fixture.advance(GattCommandDeadline.TIMEOUT_MS)
        assertEquals(1, results1.size)
        assertTrue(results1.single().isFailure)
        assertEquals("Write timed out", results1.single().exceptionOrNull()?.message)
        assertSame(cmd2, fixture.queue.firstOrNull())

        // Late ACK for cmd1 arrives while cmd2 is in flight: must not double-reply cb1 or release cmd2.
        assertFalse(fixture.ackWrite("aa:bb:svc:char1", Result.success(Unit)))
        assertEquals(1, results1.size)
        assertTrue(results2.isEmpty())
        assertSame(cmd2, fixture.queue.firstOrNull())

        assertTrue(fixture.ackWrite("aa:bb:svc:char2", Result.success(Unit)))
        assertEquals(1, results2.size)
        assertTrue(results2.single().isSuccess)
        assertTrue(fixture.queue.isEmpty())

        fixture.advance(GattCommandDeadline.TIMEOUT_MS)
        assertEquals(1, results1.size)
        assertEquals(1, results2.size)
    }

    @Test
    fun cleanupWhileInFlightAndQueuedSettlesBothOnceAndCancelsDeadlines() {
        val fixture = CharacteristicQueueFixture()
        val inFlightRead = mutableListOf<Result<ByteArray>>()
        val queuedWrite = mutableListOf<Result<Unit>>()
        val queuedRead = mutableListOf<Result<ByteArray>>()

        fixture.enqueueRead("aa:bb:svc:diag", inFlightRead)
        fixture.enqueueWrite("aa:bb:svc:ctrl", queuedWrite)
        fixture.enqueueRead("aa:bb:svc:diag", queuedRead)
        assertEquals(1, fixture.started.size)

        fixture.cleanupPeripheral("AA:BB")

        assertEquals(1, inFlightRead.size)
        assertEquals(1, queuedWrite.size)
        assertEquals(1, queuedRead.size)
        assertEquals("Peripheral disconnected", inFlightRead.single().exceptionOrNull()?.message)
        assertEquals("Peripheral disconnected", queuedWrite.single().exceptionOrNull()?.message)
        assertEquals("Peripheral disconnected", queuedRead.single().exceptionOrNull()?.message)
        assertTrue(fixture.readSlots.isEmpty())
        assertTrue(fixture.writeSlots.isEmpty())
        assertTrue(fixture.queue.isEmpty())
        assertTrue(fixture.scheduled.isEmpty())

        fixture.advance(GattCommandDeadline.TIMEOUT_MS)
        assertEquals(1, inFlightRead.size)
        assertEquals(1, queuedWrite.size)
        assertEquals(1, queuedRead.size)
    }

    @Test
    fun immediateRejectionSettlesOnceAndAdvancesQueueWithoutTouchingOtherCallbacksOnSameKey() {
        val fixture = CharacteristicQueueFixture()
        val results1 = mutableListOf<Result<Unit>>()
        val results2 = mutableListOf<Result<Unit>>()

        fixture.enqueueWrite("aa:bb:svc:char", results1, acceptStart = false)
        fixture.enqueueWrite("aa:bb:svc:char", results2, acceptStart = true)

        assertEquals(1, results1.size)
        assertTrue(results1.single().isFailure)
        assertEquals("Write request rejected", results1.single().exceptionOrNull()?.message)
        assertTrue(results2.isEmpty())

        assertTrue(fixture.ackWrite("aa:bb:svc:char", Result.success(Unit)))
        assertEquals(1, results2.size)
        assertTrue(results2.single().isSuccess)
        assertTrue(fixture.queue.isEmpty())
        assertTrue(fixture.scheduled.isEmpty())
    }

    @Test
    fun rejectedWriteDoesNotClobberUnrelatedActiveSlotOnSameKey() {
        val fixture = CharacteristicQueueFixture()
        val foreignResults = mutableListOf<Result<Unit>>()
        val foreignCmd = fixture.createWrite("aa:bb:svc:char", foreignResults)
        fixture.writeSlots["aa:bb:svc:char"] = foreignCmd

        val rejectedResults = mutableListOf<Result<Unit>>()
        val rejectedCmd = fixture.createWrite("aa:bb:svc:char", rejectedResults, registerSlot = false, acceptStart = false)
        fixture.queue.add(rejectedCmd)
        fixture.isProcessing = true
        rejectedCmd.run()

        // A no-response rejection does not touch writeCompletions[key] and releases the queue.
        assertSame(foreignCmd, fixture.writeSlots["aa:bb:svc:char"])
        assertTrue(foreignResults.isEmpty())
        assertTrue(rejectedResults.isEmpty())
        assertTrue(fixture.queue.isEmpty())
    }

    @Test
    fun noResponseWriteRejectionCallsOnStartRejectedDoesNotTouchWriteSlotsAndAdvancesQueue() {
        val fixture = CharacteristicQueueFixture()
        val activeResults = mutableListOf<Result<Unit>>()
        val nextResults = mutableListOf<Result<Unit>>()
        val noResponseResults = mutableListOf<Result<Unit>>()
        var rejectedHookCalls = 0

        val active = fixture.createWrite("aa:bb:svc:char", activeResults)
        fixture.writeSlots["aa:bb:svc:char"] = active

        val noResponse = fixture.createWrite(
            key = "aa:bb:svc:char",
            results = noResponseResults,
            registerSlot = false,
            acceptStart = false,
            onStartRejected = { rejectedHookCalls++ },
        )
        val next = fixture.createWrite("aa:bb:svc:other", nextResults)
        fixture.queue.addAll(listOf(noResponse, next))
        fixture.isProcessing = true
        noResponse.run()

        assertEquals(1, rejectedHookCalls)
        assertSame(active, fixture.writeSlots["aa:bb:svc:char"])
        assertTrue(activeResults.isEmpty())
        assertTrue(noResponseResults.isEmpty())
        assertSame(next, fixture.queue.firstOrNull())
    }

    @Test
    fun singleShotGuardUnderSynchronousAndConcurrentSettlementRaces() {
        // Case 1: callback fires synchronously inside start() before start() returns true.
        val fixture = CharacteristicQueueFixture()
        val syncSuccess = mutableListOf<Result<Unit>>()
        lateinit var cmd1: QueuedCharacteristicCommand<Unit>
        cmd1 = QueuedCharacteristicCommand(
            address = "AA:BB",
            key = "aa:bb:svc:sync1",
            gatt = fixture.gatt,
            isConnected = { fixture.connectedGatts["AA:BB"] === fixture.gatt },
            slots = fixture.writeSlots,
            deadlines = fixture.deadlines,
            completeCommand = fixture::complete,
            rejectedMessage = "Write request rejected",
            timeoutMessage = "Write timed out",
            start = {
                assertTrue(
                    QueuedCharacteristicCommand.completeMatching(
                        fixture.writeSlots,
                        "aa:bb:svc:sync1",
                        fixture.gatt,
                        Result.success(Unit),
                    ),
                )
                true
            },
            onSettle = { syncSuccess.add(it) },
        )
        fixture.enqueueRaw(cmd1)
        assertEquals(1, syncSuccess.size)
        assertTrue(syncSuccess.single().isSuccess)
        assertTrue(fixture.scheduled.isEmpty())
        assertTrue(fixture.queue.isEmpty())

        // Case 2: callback fires synchronously inside start() even though start() returns false.
        val syncFalse = mutableListOf<Result<Unit>>()
        var rejectedHookCalls = 0
        val cmd2 = QueuedCharacteristicCommand<Unit>(
            address = "AA:BB",
            key = "aa:bb:svc:sync2",
            gatt = fixture.gatt,
            isConnected = { fixture.connectedGatts["AA:BB"] === fixture.gatt },
            slots = fixture.writeSlots,
            deadlines = fixture.deadlines,
            completeCommand = fixture::complete,
            rejectedMessage = "Write request rejected",
            timeoutMessage = "Write timed out",
            start = {
                assertTrue(
                    QueuedCharacteristicCommand.completeMatching(
                        fixture.writeSlots,
                        "aa:bb:svc:sync2",
                        fixture.gatt,
                        Result.success(Unit),
                    ),
                )
                false
            },
            onStartRejected = { rejectedHookCalls++ },
            onSettle = { syncFalse.add(it) },
        )
        fixture.enqueueRaw(cmd2)
        assertEquals(1, syncFalse.size)
        assertTrue(syncFalse.single().isSuccess)
        assertEquals(0, rejectedHookCalls)
        assertTrue(fixture.scheduled.isEmpty())
        assertTrue(fixture.queue.isEmpty())

        // Case 3: cleanup races with callback and deadline on the same command.
        val raceResults = mutableListOf<Result<Unit>>()
        val cmd3 = fixture.enqueueWrite("aa:bb:svc:race", raceResults)
        val deadline = fixture.scheduled.single().task
        fixture.cleanupPeripheral("AA:BB")
        assertFalse(fixture.ackWrite("aa:bb:svc:race", Result.success(Unit)))
        cmd3.onCallback(Result.success(Unit))
        deadline.run()
        assertEquals(1, raceResults.size)
        assertEquals("Peripheral disconnected", raceResults.single().exceptionOrNull()?.message)
    }

    @Test
    fun staleGattCallbackDoesNotSettleReplacementLinkSlot() {
        val fixture = CharacteristicQueueFixture()
        val oldGatt = fixture.gatt
        val newGatt = Any()
        val newResults = mutableListOf<Result<Unit>>()

        fixture.connectedGatts["AA:BB"] = newGatt
        fixture.enqueueWrite("aa:bb:svc:char", newResults, gatt = newGatt)

        assertFalse(
            QueuedCharacteristicCommand.completeMatching(
                fixture.writeSlots,
                "aa:bb:svc:char",
                oldGatt,
                Result.success(Unit),
            ),
        )
        assertTrue(newResults.isEmpty())
        assertNull(newResults.firstOrNull())

        assertTrue(
            QueuedCharacteristicCommand.completeMatching(
                fixture.writeSlots,
                "aa:bb:svc:char",
                newGatt,
                Result.success(Unit),
            ),
        )
        assertEquals(1, newResults.size)
        assertTrue(newResults.single().isSuccess)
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

    private class CharacteristicQueueFixture {
        data class Scheduled(val task: Runnable, val at: Long)

        val gatt = Any()
        val connectedGatts = mutableMapOf<String, Any>("AA:BB" to gatt)
        val queue = ArrayDeque<Runnable>()
        val readSlots = ConcurrentHashMap<String, QueuedCharacteristicCommand<ByteArray>>()
        val writeSlots = ConcurrentHashMap<String, QueuedCharacteristicCommand<Unit>>()
        val scheduled = mutableListOf<Scheduled>()
        val started = mutableListOf<String>()
        var isProcessing = false
        private var now = 0L

        val deadlines = GattCommandDeadline(
            ownsCommand = { isProcessing && queue.firstOrNull() === it },
            completeCommand = ::complete,
            schedule = { task, delay -> scheduled.add(Scheduled(task, now + delay)) },
            cancel = { task -> scheduled.removeAll { it.task === task } },
        )

        fun enqueueRaw(command: Runnable) {
            queue.add(command)
            processNext()
        }

        fun createWrite(
            key: String,
            results: MutableList<Result<Unit>>,
            gatt: Any = this.gatt,
            registerSlot: Boolean = true,
            acceptStart: Boolean = true,
            onStartRejected: (() -> Unit)? = null,
        ): QueuedCharacteristicCommand<Unit> = QueuedCharacteristicCommand(
            address = "AA:BB",
            key = key,
            gatt = gatt,
            isConnected = { connectedGatts["AA:BB"] === gatt },
            slots = writeSlots,
            deadlines = deadlines,
            completeCommand = ::complete,
            registerSlot = registerSlot,
            rejectedMessage = "Write request rejected",
            timeoutMessage = "Write timed out",
            start = {
                started += key
                acceptStart
            },
            onStartRejected = onStartRejected,
            onSettle = { if (registerSlot) results.add(it) },
        )

        fun enqueueWrite(
            key: String,
            results: MutableList<Result<Unit>>,
            gatt: Any = this.gatt,
            acceptStart: Boolean = true,
        ): QueuedCharacteristicCommand<Unit> =
            createWrite(key, results, gatt = gatt, acceptStart = acceptStart).also(::enqueueRaw)

        fun enqueueRead(
            key: String,
            results: MutableList<Result<ByteArray>>,
            gatt: Any = this.gatt,
            acceptStart: Boolean = true,
        ): QueuedCharacteristicCommand<ByteArray> = QueuedCharacteristicCommand<ByteArray>(
            address = "AA:BB",
            key = key,
            gatt = gatt,
            isConnected = { connectedGatts["AA:BB"] === gatt },
            slots = readSlots,
            deadlines = deadlines,
            completeCommand = ::complete,
            rejectedMessage = "Read request rejected",
            timeoutMessage = "Read timed out",
            start = {
                started += key
                acceptStart
            },
            onSettle = { results.add(it) },
        ).also(::enqueueRaw)

        fun ackWrite(key: String, result: Result<Unit>, gatt: Any = this.gatt): Boolean =
            QueuedCharacteristicCommand.completeMatching(writeSlots, key, gatt, result)

        fun ackRead(key: String, result: Result<ByteArray>, gatt: Any = this.gatt): Boolean =
            QueuedCharacteristicCommand.completeMatching(readSlots, key, gatt, result)

        fun cleanupPeripheral(address: String) {
            val addr = address.uppercase()
            val queued = queue.toList()
            queue.clear()
            isProcessing = false
            val disconnectError = Exception("Peripheral disconnected")
            QueuedCharacteristicCommand.failAddress(readSlots, addr, disconnectError)
            QueuedCharacteristicCommand.failAddress(writeSlots, addr, disconnectError)
            for (cmd in queued) {
                if (cmd is QueuedCharacteristicCommand<*>) cmd.fail(disconnectError)
            }
        }

        fun complete(command: Runnable) {
            if (isProcessing && queue.firstOrNull() === command) {
                queue.removeFirst()
                isProcessing = false
                processNext()
            }
        }

        fun advance(delta: Long) {
            now += delta
            val due = scheduled.filter { it.at <= now }
            scheduled.removeAll(due)
            due.forEach { it.task.run() }
        }

        private fun processNext() {
            if (isProcessing) return
            val cmd = queue.firstOrNull() ?: return
            isProcessing = true
            cmd.run()
        }
    }
}
