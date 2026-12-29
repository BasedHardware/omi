package com.friend.ios.batch

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class NativeBatchDispositionTest {
    private val state = NativeBatchUploadState

    @Test fun onlyExplicitProofReleasesImmediateAndPolledAudio() {
        for (value in listOf("stored", "covered", "silence_proved", "unproved", "future", JSONObject.NULL, null)) {
            val result = JSONObject().put("audio_disposition", value)
            val expected = value in listOf("stored", "covered", "silence_proved")
            assertEquals(expected, state.receipt(result, 200) == NativeBatchUploadState.StartReceipt.Proven)
            for (status in listOf("completed", "synced", "processing", "failed")) {
                val job = JSONObject().put("status", status)
                val allowed = expected && status in listOf("completed", "synced")
                assertEquals(allowed, state.mayDelete(job.put("result", result)))
                assertEquals(allowed, state.mayDelete(JSONObject(result.toString()).put("status", status)))
            }
        }
    }

    @Test fun conflictingOrPartialReceiptsKeepAudio() {
        val job = JSONObject().put("status", "completed").put("audio_disposition", "stored")
        assertFalse(state.mayDelete(job.put("result", JSONObject().put("audio_disposition", "unproved"))))
        assertFalse(state.mayDelete(job.put("result", JSONObject().put("held_audio", true))))
        assertFalse(state.mayDelete(job.put("result", JSONObject().put("failed_segments", 1))))
        assertEquals(NativeBatchUploadState.StartReceipt.Retry, state.receipt(job, 200))
    }

    @Test fun captureConflictSurvivesRestartAndOnlyDelaysThisFile() {
        val file = JSONObject()
        val conflict = JSONObject().put("code", "record_capture_conflict")
        val now = 1_800_000_000_000L
        assertFalse(state.deferConflict(file, 409, JSONObject(), now))
        assertFalse(state.deferConflict(file, 503, conflict, now))
        assertTrue(state.deferConflict(file, 409, conflict, now))
        val restored = JSONObject(file.toString())
        assertTrue(state.deferred(restored, now + 86_399_999))
        assertFalse(state.deferred(JSONObject(), now))
        assertFalse(state.deferred(restored, now + 86_400_000))
    }

    @Test fun terminalWithoutProofOrGoneDropsBothHandlesButTransientKeepsThem() {
        for ((code, status) in listOf(404 to null, 410 to null, 200 to "expired", 200 to "dead",
            200 to "failed", 200 to "completed")) {
            val file = state.withJob(JSONObject(), "job", 42)
            assertFalse(state.dropFinishedJob(file, 503, null))
            assertFalse(state.dropFinishedJob(file, 200, JSONObject().put("status", "processing")))
            assertEquals("job", state.persistedJob(file))
            assertTrue(state.dropFinishedJob(file, code, status?.let { JSONObject().put("status", it) }))
            assertEquals("", state.persistedJob(JSONObject(file.toString())))
            assertFalse(file.has("uploaded_at"))
            assertEquals("miss", file.getString("status"))
        }
    }
}
