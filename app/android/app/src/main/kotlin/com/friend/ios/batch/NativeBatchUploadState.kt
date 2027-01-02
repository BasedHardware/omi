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

    private val jobPattern = Regex("[a-zA-Z0-9_-]{1,256}")
    private val kept = setOf("kept_on_device", "keep_on_device")

    private fun job(body: JSONObject): String? =
        (body.opt("job_id") as? String)?.takeIf { jobPattern.matches(it) }

    fun receipt(body: JSONObject, code: Int = 202): StartReceipt {
        if (body.optString("status") in kept || body.optString("reason_code") in kept ||
            body.optString("code") in kept || body.optJSONObject("detail")?.optString("code") in kept ||
            body.optJSONObject("result")?.optString("reason_code") in kept) {
            return StartReceipt.KeptOnDevice
        }
        if (code == 200 && body.optString("status") != "processing" &&
            !(body.length() == 1 && job(body) != null)) {
            return if (body.optString("status", "completed") in terminal) completion(body) else StartReceipt.Retry
        }
        if (code != 202 && code != 200) return StartReceipt.Retry
        return job(body)?.let { StartReceipt.Job(it) } ?: StartReceipt.Retry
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
        body.optString("status") in terminal && receipt(body, 200) == StartReceipt.Proven

    fun finished(body: JSONObject): Boolean =
        body.optString("status") in terminal && completion(body) != StartReceipt.Retry

    /** Same wire format in a park sidecar and under "custody" in the atomic batch journal. */
    fun envelope(code: Int, body: JSONObject?, digest: String, nowMs: Long): JSONObject? {
        val detail = body?.optJSONObject("detail")
        val reason = (body?.opt("code") ?: detail?.opt("code") ?: body?.opt("reason_code")) as? String
        val value = JSONObject().put("schema_version", 1).put("sha256", digest)
        fun state(name: String, why: String? = null) = value.put("state", name).put("reason", why)
        fun waitFor(why: String, delay: Long) =
            state("waitingServer", why).put("next_attempt_at_ms", nowMs + delay)

        if (code == 409 || body?.optString("status") == "privacy_blocked") {
            if (reason?.endsWith("_privacy_blocked") == true || reason == "privacy_blocked" ||
                body?.optString("status") == "privacy_blocked") return state("needsUser", "privacyBlocked")
            if (reason == "sync_content_in_progress" && body != null) {
                val delay = body.optLong("poll_after_ms", 30_000L).coerceIn(1_000L, 30_000L)
                return waitFor("contentInProgress", delay).put("job_id", job(body))
            }
            val why = when (reason) {
                "record_capture_conflict" -> "recordCaptureConflict"
                "record_capture_byok_conflict" -> "byokConflict"
                else -> "unknownAnswer"
            }
            return waitFor(why, 86_400_000L)
        }
        if (code == 503 && reason == "record_capture_pending") {
            val seconds = (body?.opt("retry_after_seconds") as? Number)?.toLong()
                ?.takeIf { it in 1..Int.MAX_VALUE.toLong() } ?: 30L
            return waitFor("recordCapturePending", seconds * 1000)
        }
        if (body == null || (code != 200 && code != 202)) return null
        return when (val answer = receipt(body, code)) {
            StartReceipt.KeptOnDevice -> state("phoneOnly", "keptForAllowance")
            is StartReceipt.Job -> state("serverProcessing").put("job_id", answer.id)
                .put("syncJobId", answer.id).put("uploadedAt", nowMs / 1000)
            StartReceipt.Proven -> state("serverConfirmed").put("proof_digest", digest)
            StartReceipt.Completed -> {
                val result = body.optJSONObject("result")
                val why = when {
                    body.optString("reason_code") == "conversation_deleted" ||
                        result?.optString("reason_code") == "conversation_deleted" -> "conversationDeleted"
                    else -> when (body.opt("audio_disposition") ?: result?.opt("audio_disposition")) {
                        "covered" -> "covered"
                        "silence_proved" -> "silenceProved"
                        else -> "noDisposition"
                    }
                }
                state("settledUnproved", why)
            }
            StartReceipt.Retry -> null
        }
    }

    /** Commit the legacy fields and their replacement in the same rename. */
    fun applyAnswer(metadata: JSONObject, answer: JSONObject, nowMs: Long) {
        val digest = metadata.opt("upload_sha256") as? String
        if (answer.optString("state") == "phoneOnly") keepOnDevice(metadata) else markForRetry(metadata)
        if (answer.has("job_id")) {
            withJob(metadata, answer.getString("job_id"), nowMs / 1000)
            metadata.put("upload_sha256", digest)
        }
        if (answer.has("next_attempt_at_ms")) metadata.put("conflict_retry_at_ms", answer.getLong("next_attempt_at_ms"))
        metadata.put("custody", answer)
    }

    fun deferred(metadata: JSONObject, nowMs: Long): Boolean =
        (metadata.optJSONObject("custody")?.optLong("next_attempt_at_ms")
            ?: metadata.optLong("conflict_retry_at_ms")) > nowMs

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
        metadata.remove("custody")
        metadata.remove("conflict_retry_at_ms")
        metadata.remove("job_id")
        metadata.remove("syncJobId")
        metadata.remove("uploaded_at")
        metadata.remove("upload_sha256")
        metadata.put("status", "miss")
    }

    fun accountMatches(fileOwner: String, firebaseUid: String?, sharedPrefsUid: String, tokenSubject: String?): Boolean =
        fileOwner.isNotBlank() && fileOwner == firebaseUid && fileOwner == sharedPrefsUid && fileOwner == tokenSubject
}
