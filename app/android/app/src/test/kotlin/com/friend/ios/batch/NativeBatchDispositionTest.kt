package com.friend.ios.batch

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class NativeBatchDispositionTest {
    private val state = NativeBatchUploadState

    @Test fun completionKeepsAudioUnlessStoredDigestMatches() {
        val dir = kotlin.io.path.createTempDirectory().toFile()
        try {
            for (reason in listOf("stored", "covered", "conversation_deleted", "silence_proved", "unproved", null)) {
                for (matches in listOf(true, false)) {
                    val audio = java.io.File(dir, "audio.bin").apply { writeBytes(ByteArray(16)) }
                    val journal = java.io.File(dir, "journal").apply { writeText("{}") }
                    val metadata = state.withJob(JSONObject(), "job", 42)
                        .put("upload_sha256", AndroidBackgroundBatchJournal.sha256(audio))
                    if (!matches) audio.appendBytes(byteArrayOf(1))
                    val before = audio.readBytes()
                    val result = JSONObject("""{"new_memories":[],"updated_memories":[]}""")
                    result.put(if (reason == "conversation_deleted") "reason_code" else "audio_disposition", reason)
                    val job = JSONObject().put("result", result).put("status", "completed")
                    assertTrue(state.finished(job))
                    assertFalse(state.dropFinishedJob(metadata, 200, job))
                    val retry = reason == "stored" && !matches
                    assertEquals(!retry, AndroidBackgroundBatchJournal.finish(audio, journal, metadata, job))
                    val kept = reason != "stored" || !matches
                    assertEquals(kept, audio.exists())
                    assertEquals(kept, journal.exists())
                    if (kept) {
                        assertArrayEquals(before, audio.readBytes())
                        val saved = JSONObject(journal.readText())
                        assertEquals(if (retry) "miss" else "synced", saved.getString("status"))
                        assertEquals("", state.persistedJob(saved))
                    }
                }
            }
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test fun storedReceiptForEarlierBytesLeavesAppendedAudioRetryable() {
        val dir = kotlin.io.path.createTempDirectory().toFile()
        try {
            val audio = java.io.File(dir, "audio.bin").apply { writeBytes(byteArrayOf(1)) }
            val journal = java.io.File(dir, "journal")
            val metadata = state.withJob(JSONObject(), "old", 42)
                .put("upload_sha256", AndroidBackgroundBatchJournal.sha256(audio))
            audio.appendBytes(byteArrayOf(2))
            val receipt = JSONObject().put("audio_disposition", "stored")
            assertFalse(AndroidBackgroundBatchJournal.finish(audio, journal, metadata, receipt))
            assertArrayEquals(byteArrayOf(1, 2), audio.readBytes())
            val saved = JSONObject(journal.readText())
            assertEquals("miss", saved.getString("status"))
            assertEquals("", state.persistedJob(saved))
            assertFalse(saved.has("synced_at"))
            assertFalse(saved.has("uploaded_at"))
            assertFalse(saved.has("upload_sha256"))
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test fun onlyExplicitProofReleasesImmediateAndPolledAudio() {
        for (value in listOf("stored", "covered", "silence_proved", "unproved", "future", JSONObject.NULL, null)) {
            val result = JSONObject().put("audio_disposition", value)
            val expected = value == "stored"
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
        assertEquals(NativeBatchUploadState.StartReceipt.Retry, state.receipt(JSONObject(), 200))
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

    @Test fun deadOrGoneDropsBothHandlesButTransientKeepsThem() {
        for ((code, status) in listOf(404 to null, 410 to null, 200 to "expired", 200 to "dead",
            200 to "failed")) {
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
