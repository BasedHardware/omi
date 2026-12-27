package com.friend.ios.batch

import org.json.JSONObject

/** Small state transitions shared by the native uploader and its JVM tests. */
internal object NativeBatchUploadState {
    sealed interface StartReceipt {
        data class Job(val id: String) : StartReceipt
        data object KeptOnDevice : StartReceipt
        data object Retry : StartReceipt
    }

    fun receipt(body: JSONObject): StartReceipt {
        if (body.optString("status") == "kept_on_device" || body.optString("reason_code") == "keep_on_device") {
            return StartReceipt.KeptOnDevice
        }
        val id = body.optString("job_id")
        return if (id.isBlank()) StartReceipt.Retry else StartReceipt.Job(id)
    }

    fun persistedJob(metadata: JSONObject): String =
        metadata.optString("job_id").ifBlank { metadata.optString("syncJobId") }

    fun withJob(metadata: JSONObject, jobId: String, uploadedAtSeconds: Long): JSONObject =
        metadata.put("job_id", jobId).put("syncJobId", jobId).put("status", "uploaded")
            .put("uploaded_at", uploadedAtSeconds)

    fun mayDelete(status: String): Boolean = status == "completed" || status == "synced"

    fun accountMatches(fileOwner: String, firebaseUid: String?, sharedPrefsUid: String, tokenSubject: String?): Boolean =
        fileOwner.isNotBlank() && fileOwner == firebaseUid && fileOwner == sharedPrefsUid && fileOwner == tokenSubject
}
