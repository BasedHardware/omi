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

    @Test fun versionedAnswersMatchSharedFixtureAcrossRestart() {
        val fixture = AndroidBatchJournalHandoverFixtures.fixtureFile().parentFile!!.parentFile!!
            .resolve("custody_sidecar_envelope_v1.json")
        val data = JSONObject(fixture.readText())
        val now = data.getLong("now_ms")
        val digest = data.getString("sha256")
        val cases = data.getJSONArray("cases")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            if (!case.has("status")) continue
            val name = case.getString("name")
            val answer = state.envelope(case.getInt("status"), case.getJSONObject("body"), digest, now)
            val expected = case.optJSONObject("envelope")
            if (expected == null) {
                assertNull(name, answer)
                continue
            }
            assertTrue(name, expected.similar(answer))
            val file = state.withJob(JSONObject(), "old", 42).put("upload_sha256", digest)
            state.applyAnswer(file, answer!!, now)
            val restored = JSONObject(file.toString())
            assertTrue(name, expected.similar(restored.getJSONObject("custody")))
            assertEquals(name, expected.optString("job_id"), state.persistedJob(restored))
            val deadline = expected.optLong("next_attempt_at_ms")
            assertEquals(name, deadline > now, state.deferred(restored, now))
            if (deadline > now) {
                assertTrue(name, state.deferred(restored, deadline - 1))
                assertFalse(name, state.deferred(restored, deadline))
            }
        }
    }

    @Test fun unreadableConflictStillDefersOnlyThisFileForOneDay() {
        val now = 1_800_000_000_000L
        val file = JSONObject()
        state.applyAnswer(file, state.envelope(409, null, "a".repeat(64), now)!!, now)
        assertTrue(state.deferred(file, now + 86_399_999))
        assertFalse(state.deferred(file, now + 86_400_000))
        assertFalse(state.deferred(JSONObject(), now))
        assertTrue(state.deferred(JSONObject().put("conflict_retry_at_ms", now + 1000), now))
    }

    @Test fun polledKeepOnDeviceDropsTheJobAndNeverDeletesOrRetries() {
        for (body in listOf("""{"status":"kept_on_device"}""", """{"status":"failed","reason_code":"keep_on_device"}""")) {
            val job = JSONObject(body).put("job_id", "job").put("audio_disposition", "stored")
            assertEquals(NativeBatchUploadState.StartReceipt.KeptOnDevice, state.receipt(job, 200))
            assertFalse(state.mayDelete(job))
            val file = state.withJob(JSONObject(), "job", 42)
            state.keepOnDevice(file)
            val saved = JSONObject(file.toString())
            assertEquals("", state.persistedJob(saved))
            assertTrue(saved.getBoolean("on_device_only"))
            assertTrue(saved.getBoolean("kept_for_allowance"))
            assertFalse(saved.getBoolean("captured_on_device_only"))
        }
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
