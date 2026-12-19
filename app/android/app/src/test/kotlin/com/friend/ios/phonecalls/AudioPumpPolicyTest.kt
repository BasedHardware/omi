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
    fun emptyPassBacksOffAndDataContinuesImmediately() {
        assertEquals(AudioPumpPolicy.IDLE_BACKOFF_MS, AudioPumpPolicy.nextDelayMs(0))
        assertEquals(0L, AudioPumpPolicy.nextDelayMs(960))
    }
}
