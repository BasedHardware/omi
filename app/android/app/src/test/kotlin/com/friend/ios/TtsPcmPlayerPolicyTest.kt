package com.friend.ios

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TtsPcmPlayerPolicyTest {
    @Test fun repliesUseMediaUsageSoA2dpHeadphonesReceiveThem() {
        // AudioAttributes.USAGE_MEDIA; USAGE_ASSISTANT (16) can bypass A2DP.
        assertEquals(1, TtsPcmPlayerPlugin.AUDIO_USAGE)
    }

    @Test fun drainStopsWaitingWhenPlayingHeadStopsMoving() {
        val progress = TtsPcmDrainProgress(stallTimeoutMs = 2_000, startMs = 0)
        assertFalse(progress.isStalled(head = 0, playing = true, nowMs = 0))
        assertFalse(progress.isStalled(head = 480, playing = true, nowMs = 1_500))
        assertFalse(progress.isStalled(head = 480, playing = true, nowMs = 3_499))
        assertTrue(progress.isStalled(head = 480, playing = true, nowMs = 3_500))
    }

    @Test fun advancingHeadNeverStalls() {
        val progress = TtsPcmDrainProgress(stallTimeoutMs = 2_000, startMs = 0)
        for (step in 0..10L) {
            assertFalse(progress.isStalled(head = step * 100, playing = true, nowMs = step * 1_900))
        }
    }

    @Test fun pausedTrackIsNotStalledAndRestartsTheClockOnResume() {
        val progress = TtsPcmDrainProgress(stallTimeoutMs = 2_000, startMs = 0)
        assertFalse(progress.isStalled(head = 480, playing = true, nowMs = 0))
        assertFalse(progress.isStalled(head = 480, playing = false, nowMs = 10_000))
        assertFalse(progress.isStalled(head = 480, playing = true, nowMs = 11_999))
        assertTrue(progress.isStalled(head = 480, playing = true, nowMs = 12_000))
    }
}
