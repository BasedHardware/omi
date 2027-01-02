package com.friend.ios.batch

import org.json.JSONObject

/** Small state transitions shared by the native uploader and its JVM tests. */
internal object NativeBatchUploadState {
    sealed interface StartReceipt {
        data class Job(val id: String) : StartReceipt
        data object KeptOnDevice : StartReceipt
        data object Proven : StartReceipt
        data object Completed : StartReceipt
        data object Retry : StartReceipt
    }

    fun receipt(body: JSONObject, code: Int = 202): StartReceipt {
        if (body.optString("status") == "kept_on_device" || body.optString("reason_code") == "keep_on_device") {
            return StartReceipt.KeptOnDevice
        }
        if (code == 200) {
            return if (body.optString("status", "completed") in terminal) completion(body) else StartReceipt.Retry
        }
        if (code != 202) return StartReceipt.Retry
        val id = body.opt("job_id") as? String ?: return StartReceipt.Retry
        return if (id.isBlank()) StartReceipt.Retry else StartReceipt.Job(id)
    }

    fun persistedJob(metadata: JSONObject): String =
        (metadata.opt("job_id") as? String).orEmpty().ifBlank { (metadata.opt("syncJobId") as? String).orEmpty() }

    fun withJob(metadata: JSONObject, jobId: String, uploadedAtSeconds: Long): JSONObject =
        metadata.put("job_id", jobId).put("syncJobId", jobId).put("status", "uploaded")
            .put("uploaded_at", uploadedAtSeconds)

    private val terminal = setOf("completed", "synced")

    private fun clean(body: JSONObject): Boolean =
        (body.isNull("held_audio") || body.opt("held_audio") == false) && body.isNull("error") &&
            (!body.has("failed_segments") || body.opt("failed_segments") == 0) &&
            (!body.has("errors") || body.optJSONArray("errors")?.length() == 0)

    private fun completion(body: JSONObject): StartReceipt {
        val result = body.optJSONObject("result")
        if (!clean(body) || (result == null && !body.isNull("result")) ||
            (result != null && !clean(result))) return StartReceipt.Retry
        if (body.optString("reason_code") == "conversation_deleted" ||
            result?.optString("reason_code") == "conversation_deleted") return StartReceipt.Completed
        val key = "audio_disposition"
        if (body.has(key) && result?.has(key) == true && body.opt(key) != result.opt(key)) return StartReceipt.Retry
        return when (if (body.has(key)) body.opt(key) else result?.opt(key)) {
            "stored" -> StartReceipt.Proven
            "covered", "silence_proved", "unproved", JSONObject.NULL -> StartReceipt.Completed
            null -> if (body.optString("status") in terminal ||
                (body.optJSONArray("new_memories") != null && body.optJSONArray("updated_memories") != null)
            ) StartReceipt.Completed else StartReceipt.Retry
            else -> StartReceipt.Retry
        }
    }

    fun mayDelete(body: JSONObject): Boolean =
        body.optString("status") in terminal && completion(body) == StartReceipt.Proven

    fun finished(body: JSONObject): Boolean =
        body.optString("status") in terminal && completion(body) != StartReceipt.Retry

    /** Waits a day after a 409, readable or not, unless the server is still processing the same audio. */
    fun deferConflict(metadata: JSONObject, code: Int, body: JSONObject?, nowMs: Long): Boolean {
        if (code != 409 || body?.optString("code") == "sync_content_in_progress") return false
        metadata.put("conflict_retry_at_ms", nowMs + 86_400_000L)
        return true
    }

    fun deferred(metadata: JSONObject, nowMs: Long): Boolean = metadata.optLong("conflict_retry_at_ms") > nowMs

    fun dropFinishedJob(metadata: JSONObject, code: Int, body: JSONObject?): Boolean {
        val status = body?.optString("status")
        val retryable = (body != null && status in terminal && !finished(body)) ||
            status in setOf("failed", "partial_failure", "expired", "dead", "not_found")
        if (code != 404 && code != 410 && !(code == 200 && retryable)) return false
        markForRetry(metadata)
        return true
    }

    /** The server kept nothing. Clears any job handle so the worker never polls or uploads the file again. */
    fun keepOnDevice(metadata: JSONObject) {
        markForRetry(metadata)
        metadata.put("on_device_only", true).put("captured_on_device_only", false).put("kept_for_allowance", true)
    }

    fun markForRetry(metadata: JSONObject) {
        metadata.remove("job_id")
        metadata.remove("syncJobId")
        metadata.remove("uploaded_at")
        metadata.remove("upload_sha256")
        metadata.put("status", "miss")
    }

    fun accountMatches(fileOwner: String, firebaseUid: String?, sharedPrefsUid: String, tokenSubject: String?): Boolean =
        fileOwner.isNotBlank() && fileOwner == firebaseUid && fileOwner == sharedPrefsUid && fileOwner == tokenSubject
}
