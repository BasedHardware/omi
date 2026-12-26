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
        assertFalse(NativeBatchUploadState.mayDelete("processing"))
        assertTrue(NativeBatchUploadState.mayDelete("completed"))
        assertTrue(NativeBatchUploadState.mayDelete("synced"))
    }

    @Test fun `kept on device never produces a job or deletion authority`() {
        val receipt = NativeBatchUploadState.receipt(JSONObject()
            .put("status", "kept_on_device").put("reason_code", "keep_on_device"))
        assertEquals(NativeBatchUploadState.StartReceipt.KeptOnDevice, receipt)
        assertFalse(NativeBatchUploadState.mayDelete("kept_on_device"))
    }

    @Test fun `every identity authority must match the journal owner`() {
        assertTrue(NativeBatchUploadState.accountMatches("owner-a", "owner-a", "owner-a", "owner-a"))
        assertFalse(NativeBatchUploadState.accountMatches("owner-a", "owner-b", "owner-a", "owner-a"))
        assertFalse(NativeBatchUploadState.accountMatches("owner-a", "owner-a", "owner-b", "owner-a"))
        assertFalse(NativeBatchUploadState.accountMatches("owner-a", "owner-a", "owner-a", "owner-b"))
    }
}
