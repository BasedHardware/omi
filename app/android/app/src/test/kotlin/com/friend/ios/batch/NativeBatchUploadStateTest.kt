package com.friend.ios.batch

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NativeBatchUploadStateTest {
    @Test fun `202 job handle is persisted for restart reconciliation and is not a delete receipt`() {
        val receipt = NativeBatchUploadState.receipt(JSONObject().put("job_id", "bp_job-a"))
        assertTrue(receipt is NativeBatchUploadState.StartReceipt.Job)
        val sidecar = NativeBatchUploadState.withJob(JSONObject().put("file_path", "audio.bin"), "bp_job-a", 123)
        val recovered = JSONObject(sidecar.toString())
        assertEquals("bp_job-a", NativeBatchUploadState.persistedJob(recovered))
        assertEquals("bp_job-a", recovered.getString("syncJobId"))
        assertFalse(NativeBatchUploadState.mayDelete(JSONObject().put("status", "processing")))
        assertFalse(NativeBatchUploadState.mayDelete(JSONObject().put("status", "completed")))
        assertFalse(NativeBatchUploadState.mayDelete(JSONObject().put("status", "synced")))
    }

    @Test fun `kept on device never produces a job or deletion authority`() {
        val receipt = NativeBatchUploadState.receipt(JSONObject()
            .put("status", "kept_on_device").put("reason_code", "keep_on_device"))
        assertEquals(NativeBatchUploadState.StartReceipt.KeptOnDevice, receipt)
        assertFalse(NativeBatchUploadState.mayDelete(JSONObject().put("status", "kept_on_device")))
    }

    @Test fun `every identity authority must match the journal owner`() {
        assertTrue(NativeBatchUploadState.accountMatches("owner-a", "owner-a", "owner-a", "owner-a"))
        assertFalse(NativeBatchUploadState.accountMatches("owner-a", "owner-b", "owner-a", "owner-a"))
        assertFalse(NativeBatchUploadState.accountMatches("owner-a", "owner-a", "owner-b", "owner-a"))
        assertFalse(NativeBatchUploadState.accountMatches("owner-a", "owner-a", "owner-a", "owner-b"))
    }

    @Test fun `upload permission preserves 64-bit grant expiry without 32-bit truncation`() {
        val nowMs = 1_766_850_000_000L
        val validGrantMs = nowMs + 60_000L
        val expiredGrantMs = nowMs - 1L
        val payload = java.util.Base64.getUrlEncoder().withoutPadding()
            .encodeToString("""{"sub":"owner-a","exp":2000000000}""".toByteArray(Charsets.UTF_8))
        val token = "header.$payload.sig"

        fun prefs(grantExpiresAtMs: Long) = object : NativeBlePreferences {
            private val values = mapOf<String, Any>(
                "uid" to "owner-a",
                "autoSyncOfflineRecordings" to true,
                "nativeBackgroundPrivateCloudSyncEnabled" to true,
                "nativeBackgroundPrivateCloudSyncUid" to "owner-a",
                "customSttConfig" to "",
                "nativeLocalPreviewGrantUid" to "owner-a",
                "nativeLocalPreviewGrantExpiresAtMs" to grantExpiresAtMs,
            )
            override fun string(key: String, defaultValue: String) = values[key] as? String ?: defaultValue
            override fun boolean(key: String, defaultValue: Boolean) = values[key] as? Boolean ?: defaultValue
            override fun integer(key: String, defaultValue: Int) = (values[key] as? Number)?.toInt() ?: defaultValue
            override fun long(key: String, defaultValue: Long) = (values[key] as? Number)?.toLong() ?: defaultValue
        }

        assertTrue(AndroidBackgroundBatchUploadWorker.uploadPermitted(prefs(validGrantMs), "owner-a", "owner-a", token, nowMs))
        assertFalse(AndroidBackgroundBatchUploadWorker.uploadPermitted(prefs(expiredGrantMs), "owner-a", "owner-a", token, nowMs))
        assertFalse(AndroidBackgroundBatchUploadWorker.uploadPermitted(prefs(nowMs), "owner-a", "owner-a", token, nowMs))
    }

    @Test fun `frozen persisted-job handover fixtures preserve job identity before polling without inferring completion`() {
        val fixtureFile = AndroidBatchJournalHandoverFixtures.fixtureFile()
        assertTrue("Missing frozen handover fixture at ${fixtureFile.path}", fixtureFile.isFile)
        val cases = JSONObject(fixtureFile.readText()).getJSONObject("cases")
        for (caseId in listOf("opus_fs160_persisted_job", "opus_fs320_persisted_job")) {
            val journal = cases.getJSONObject(caseId).getJSONObject("journal")
            val persisted = NativeBatchUploadState.persistedJob(journal)
            assertTrue("Expected non-blank job id for $caseId", persisted.isNotBlank())
            assertEquals(persisted, journal.getString("job_id"))
            assertEquals(persisted, journal.getString("syncJobId"))
            assertEquals("uploaded", journal.getString("status"))
            assertTrue(journal.getLong("uploaded_at") > 0L)
            assertFalse(NativeBatchUploadState.mayDelete(JSONObject().put("status", journal.getString("status"))))
        }
    }
}
