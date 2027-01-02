package com.friend.ios.ble

import com.friend.ios.ble.BleTransferPriority.Transfer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class BlePowerPolicyTest {
    private class TimerQueue {
        val tasks = linkedMapOf<Runnable, Long>()

        fun schedule(task: Runnable, delay: Long) {
            tasks[task] = delay
        }

        fun cancel(task: Runnable) {
            tasks.remove(task)
        }
    }

    @Test
    fun audioFlushesAtSizeDeadlineAndDisconnectInOrder() {
        val timers = TimerQueue()
        val link = Any()
        val engine = Any()
        val stream = BleAudioBatches.Stream("service", "audio")
        val deliveries = mutableListOf<List<Int>>()
        val audio = BleAudioBatches<Any, Any>(timers::schedule, timers::cancel) { _, _, _, values, _ ->
            deliveries.add(values.map { it.single().toInt() })
        }
        audio.begin("device", link)
        for (i in 0 until 11) audio.append("device", link, engine, stream, byteArrayOf(i.toByte()))
        assertEquals(200L, timers.tasks.values.single())
        audio.append("device", link, engine, stream, byteArrayOf(11))
        assertEquals(0L, timers.tasks.values.single())
        timers.tasks.keys.single().run()
        assertEquals(listOf((0..11).toList()), deliveries)

        audio.append("device", link, engine, stream, byteArrayOf(12))
        timers.tasks.keys.single().run()
        audio.append("device", link, engine, stream, byteArrayOf(13))
        val obsolete = timers.tasks.keys.single()
        audio.end("device", link)
        assertEquals(listOf((0..11).toList(), listOf(12), listOf(13)), deliveries)

        val nextLink = Any()
        audio.begin("device", nextLink)
        audio.append("device", nextLink, engine, stream, byteArrayOf(14))
        audio.append("device", link, engine, stream, byteArrayOf(99))
        obsolete.run()
        assertEquals(3, deliveries.size)
        timers.tasks.keys.single().run()
        assertEquals(listOf(14), deliveries.last())
        assertTrue(timers.tasks.isEmpty())
    }

    @Test
    fun immediateReplyFlushesPrecedingAudioAndKeepsLaterAudioBehindIt() {
        val timers = TimerQueue()
        val link = Any()
        val stream = BleAudioBatches.Stream("plaud", "notify")
        val delivered = mutableListOf<Pair<Boolean, List<Int>>>()
        val audio = BleAudioBatches<Any, Any>(timers::schedule, timers::cancel) { _, _, _, values, batch ->
            delivered.add(batch to values.map { it.single().toInt() })
        }
        audio.begin("device", link)
        audio.append("device", link, link, stream, byteArrayOf(1))
        audio.append("device", link, link, stream, byteArrayOf(2), batchable = false)
        audio.append("device", link, link, stream, byteArrayOf(3))
        assertEquals(0L, timers.tasks.values.single())
        audio.flushStream("device", stream)
        assertEquals(listOf(true to listOf(1), false to listOf(2), true to listOf(3)), delivered)
    }

    @Test
    fun transferTagsOverlapAndStaleTimedLeasesCannotTouchReplacementLinks() {
        val timers = TimerQueue()
        val changes = mutableListOf<Pair<Any, Boolean>>()
        var now = 0L
        val policy = BleTransferPriority<Any>({ now }, timers::schedule, timers::cancel) { link, high ->
            changes.add(link to high)
            true
        }
        val first = Any()
        val second = Any()
        policy.begin("device", first)
        policy.renew("device", first, Transfer.RING)
        policy.renew("device", first, Transfer.OTA)
        policy.release("device", first, Transfer.RING)
        assertEquals(listOf(first to false, first to true), changes)

        val expires = timers.tasks.keys.single()
        now = 1_000
        assertTrue(policy.progress("device", first, Transfer.OTA))
        now = 10_000
        expires.run()
        assertEquals(1_000L, timers.tasks.values.single())
        now = 11_000
        expires.run()
        assertEquals(first to false, changes.last())

        policy.renew("device", first, Transfer.RING)
        val obsolete = timers.tasks.keys.single()
        policy.end("device", first)
        policy.begin("device", second)
        obsolete.run()
        assertFalse(policy.progress("device", first, Transfer.RING))
        assertEquals(second to false, changes.last())
    }

    @Test
    fun onlyRingPayloadRenewsHighAndLateDataCannotRestartIt() {
        val timers = TimerQueue()
        val link = Any()
        var now = 0L
        val changes = mutableListOf<Boolean>()
        val policy = BleTransferPriority<Any>({ now }, timers::schedule, timers::cancel) { _, high ->
            changes.add(high)
            true
        }
        policy.begin("device", link)
        policy.renew("device", link, Transfer.RING)
        now = 9_000
        assertTrue(policy.ringProgress("device", link, 0x03, 445))
        now = 10_000
        timers.tasks.keys.single().run()
        assertEquals(9_000L, timers.tasks.values.single())
        assertFalse(policy.ringProgress("device", link, 0x05, 13))
        assertFalse(policy.ringProgress("device", link, 0x03, 1))
        now = 19_000
        timers.tasks.keys.single().run()
        assertFalse(policy.ringProgress("device", link, 0x03, 445))
        assertEquals(listOf(false, true, false), changes)
    }

    @Test
    fun sparseRssiDoesNotClaimARadioTrajectory() {
        assertEquals("gap", BleRssiDiagnostics.trend(emptyList(), 25_000))
        assertEquals("unknown", BleRssiDiagnostics.trend(listOf(24_000L to -74), 25_000))
        assertEquals("gap", BleRssiDiagnostics.trend(listOf(1L to -74), 25_000))
    }
}
