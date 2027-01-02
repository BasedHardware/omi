package com.friend.ios.phonecalls

import android.media.AudioRecord
import android.media.AudioTrack
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AudioPumpPolicyTest {
    @Test
    fun errorCodesStopTheLoopInsteadOfSpinning() {
        for (code in listOf(
            AudioRecord.ERROR,
            AudioRecord.ERROR_BAD_VALUE,
            AudioRecord.ERROR_INVALID_OPERATION,
            AudioRecord.ERROR_DEAD_OBJECT,
            AudioTrack.ERROR_DEAD_OBJECT,
        )) {
            assertNull("code $code", AudioPumpPolicy.nextDelayMs(code))
        }
    }

    @Test
    fun onlyTerminalResultsReportTheFailingSide() {
        val faults = mutableListOf<String>()
        for (side in listOf("capture", "render")) {
            for (result in listOf(0, 960, -1)) {
                val delay = AudioPumpPolicy.handlePumpResult(result, side) { faults.add(it) }
                assertEquals(AudioPumpPolicy.nextDelayMs(result), delay)
            }
        }
        assertEquals(listOf("capture", "render"), faults)
        assertEquals(
            mapOf("type" to "error", "code" to "audio_device_fault", "message" to "Audio capture failed"),
            AudioPumpPolicy.faultEvent("capture"),
        )
    }

    @Test
    fun simultaneousAndStaleFaultsEmitOncePerCall() {
        val queue = mutableListOf<() -> Unit>()
        val events = mutableListOf<String>()
        val faults = CallPumpFaults({ queue.add(it) }, { events.add(it) })
        val old = faults.beginCall()
        old("capture")
        faults.endCall()
        val first = faults.beginCall()
        old("render")
        first("render")
        first("capture")
        assertEquals(emptyList<String>(), events)
        queue.forEach { it() }
        queue.clear()
        assertEquals(listOf("render"), events)
        faults.endCall()
        faults.beginCall()("capture")
        queue.single()()
        assertEquals(listOf("render", "capture"), events)
    }

    @Test
    fun emptyPassBacksOffAndDataContinuesImmediately() {
        assertEquals(AudioPumpPolicy.IDLE_BACKOFF_MS, AudioPumpPolicy.nextDelayMs(0))
        assertEquals(0L, AudioPumpPolicy.nextDelayMs(960))
    }
}
