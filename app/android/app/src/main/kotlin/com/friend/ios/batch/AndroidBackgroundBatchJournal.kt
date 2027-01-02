package com.friend.ios.batch

import android.os.StatFs
import org.json.JSONObject
import java.io.Closeable
import java.io.File
import java.io.FileOutputStream
import java.io.RandomAccessFile
import java.security.MessageDigest
import java.util.UUID

/** Native append-only journal written in the same WAL format as MobileBatchBuffer. */
internal class AndroidBackgroundBatchJournal(
    private val directory: File,
    val ownerUid: String,
    val recordingSessionId: String,
    val codec: String,
    private val deviceId: String,
    private val startEpochSeconds: Long,
    private val nowMs: () -> Long = System::currentTimeMillis,
    private val availableBytes: () -> Long = { StatFs(directory.absolutePath).availableBytes },
    private val openAudio: (File) -> RandomAccessFile = { RandomAccessFile(it, "rw") },
    fileToken: String = UUID.randomUUID().toString().replace("-", ""),
    private val checkpointIntervalSeconds: Long = DEFAULT_CHECKPOINT_INTERVAL_SECONDS,
    private val maxBytes: Long = MAX_BYTES,
    private val postHandoff: Boolean = false,
) {
    companion object {
        fun sha256(file: File): String {
            val hash = MessageDigest.getInstance("SHA-256")
            file.inputStream().buffered().use { input ->
                val buffer = ByteArray(8192)
                while (true) {
                    val n = input.read(buffer)
                    if (n < 0) break
                    hash.update(buffer, 0, n)
                }
            }
            return hash.digest().joinToString("") { "%02x".format(it) }
        }

        // The same lock fences upload, receipt processing and Dart recovery.
        fun finish(file: File, journal: File, metadata: JSONObject, body: JSONObject): Boolean {
            val digest = metadata.optString("upload_sha256")
            val answer = NativeBatchUploadState.envelope(200, body, digest, System.currentTimeMillis()) ?: return false
            if (answer.getString("state") == "serverConfirmed") {
                if (digest != sha256(file)) {
                    // The receipt covers only the bytes sent with the old job.
                    NativeBatchUploadState.markForRetry(metadata)
                    persist(journal, metadata)
                    return false
                }
                // Persist proof under the lock before reclaim. A kill here leaves a readable receipt.
                persist(journal, metadata.put("custody", answer))
                if (!file.delete()) return false
                journal.delete()
                File(file.path + ".lock").delete()
                return true
            }
            if (answer.getString("state") != "settledUnproved") return false
            NativeBatchUploadState.applyAnswer(metadata, answer, System.currentTimeMillis())
            metadata.put("status", "synced").put("synced_at", System.currentTimeMillis() / 1000)
            if (!metadata.has("audio_evidence") && (body.optString("audio_disposition") == "covered" ||
                    body.optJSONObject("result")?.optString("audio_disposition") == "covered")) {
                metadata.put("audio_evidence", "transcript_only")
            }
            persist(journal, metadata)
            return true
        }

        fun persist(journal: File, metadata: JSONObject) {
            val temp = File(journal.path + ".tmp")
            FileOutputStream(temp).use { out ->
                out.write(metadata.toString().toByteArray(Charsets.UTF_8))
                out.flush()
                out.fd.sync()
            }
            if (!temp.renameTo(journal)) throw java.io.IOException("journal update failed")
        }

        const val MAX_BYTES = 256L * 1024 * 1024
        const val MAX_FILES = 4096
        const val MIN_FREE_BYTES = 512L * 1024 * 1024
        const val MAX_SECONDS = 60L
        const val MAX_FRAME_BYTES = 1275
        const val AUDIO_SYNC_INTERVAL_MS = 1000L
        const val DEFAULT_CHECKPOINT_INTERVAL_SECONDS = 10L
        private const val SIDECAR_HEADROOM_RESERVE_BYTES = 2048L
    }

    private val frameSize: Int = when (codec) {
        "opus" -> 160
        "opus_fs320" -> 320
        else -> throw IllegalArgumentException("Unsupported batch journal codec: $codec")
    }
    private val framesPerSecond: Long = when (codec) {
        "opus" -> 100L
        "opus_fs320" -> 50L
        else -> throw IllegalArgumentException("Unsupported batch journal codec: $codec")
    }

    private val fileName = "audio_omimobilebatch${fileToken}_${codec}_16000_1_fs${frameSize}_$startEpochSeconds.bin"
    private val batchDevice = "omimobilebatch${fileName.substringAfter("audio_omimobilebatch").substringBefore('_')}"
    private val audio = File(directory, fileName)
    private val journal = File(directory, "$fileName.batch-journal")
    private val digest = MessageDigest.getInstance("SHA-256")
    private var output: RandomAccessFile? = null
    private var heldLock: Closeable? = null
    private var lastAudioSyncMs = nowMs()
    private var lastCheckpointMs = nowMs()
    private var frames = 0L
    private var bytes = 0L
    private var budgetBytesRemaining = 0L
    private var sealed = false
    var sealReason: String? = null
        private set
    internal var budgetScansForTesting = 0
        private set
    internal var periodicAudioSyncsForTesting = 0
        private set
    internal var periodicCheckpointsForTesting = 0
        private set

    init {
        require(ownerUid.isNotBlank())
        require(recordingSessionId.isNotBlank())
        require(deviceId.isNotBlank())
        require(fileToken.matches(Regex("[0-9a-f]{32}"))) { "Invalid batch journal token: $fileToken" }
        require(checkpointIntervalSeconds > 0L) { "checkpointIntervalSeconds must be positive" }
        require(maxBytes > 0L) { "maxBytes must be positive" }
    }

    val file: File get() = audio
    val isOpen: Boolean get() = output != null && !sealed

    /** Returns false on admission, duration rotation, or disk failure. */
    @Synchronized
    fun append(frame: ByteArray): Boolean {
        if (sealed || frame.isEmpty() || frame.size > MAX_FRAME_BYTES) return false
        if (frames >= MAX_SECONDS * framesPerSecond || (frames > 0 && nowMs() - startEpochSeconds * 1000 >= MAX_SECONDS * 1000)) {
            seal("duration")
            return false
        }
        try {
            val encoded = ByteArray(frame.size + 4)
            encoded[0] = frame.size.toByte()
            encoded[1] = (frame.size ushr 8).toByte()
            encoded[2] = (frame.size ushr 16).toByte()
            encoded[3] = (frame.size ushr 24).toByte()
            frame.copyInto(encoded, 4)
            if (!ensureOpen(encoded.size.toLong())) {
                seal("disk_budget")
                return false
            }
            if (encoded.size.toLong() > budgetBytesRemaining) {
                if (!refreshBudget(encoded.size.toLong())) {
                    seal("disk_budget")
                    return false
                }
            }
            val before = bytes
            try {
                output!!.write(encoded)
            } catch (_: Exception) {
                output!!.setLength(before)
                output!!.fd.sync()
                seal("write_error")
                return false
            }
            budgetBytesRemaining -= encoded.size.toLong()
            digest.update(encoded)
            frames += 1
            bytes += encoded.size
            val now = nowMs()
            val checkpointFrames = framesPerSecond * checkpointIntervalSeconds
            val checkpointIntervalMs = checkpointIntervalSeconds * 1000L
            val shouldCheckpoint = frames % checkpointFrames == 0L || now - lastCheckpointMs >= checkpointIntervalMs
            val shouldSyncAudio = shouldCheckpoint ||
                frames % framesPerSecond == 0L ||
                now - lastAudioSyncMs >= AUDIO_SYNC_INTERVAL_MS
            if (shouldSyncAudio) {
                output!!.fd.sync()
                lastAudioSyncMs = now
                periodicAudioSyncsForTesting += 1
            }
            if (shouldCheckpoint) {
                checkpoint()
                periodicCheckpointsForTesting += 1
            }
            return true
        } catch (_: Exception) {
            seal("write_error")
            return false
        }
    }

    @Synchronized
    fun seal(reason: String) {
        if (sealed) return
        sealed = true
        sealReason = reason
        try {
            output?.fd?.sync()
            if (frames > 0) checkpoint()
        } catch (_: Exception) {
            // A conservative previous journal checkpoint still describes a valid prefix.
        } finally {
            try { output?.close() } catch (_: Exception) { }
            output = null
            try { heldLock?.close() } catch (_: Exception) { }
            heldLock = null
        }
    }

    private fun ensureOpen(firstFrameBytes: Long): Boolean {
        if (output != null) return true
        directory.mkdirs()
        val budgetFile = File(directory, ".budget.lock")
        return NativeBatchFileFlock.lock(budgetFile).use {
            val headroom = measureBudgetHeadroom(firstFrameBytes + SIDECAR_HEADROOM_RESERVE_BYTES)
                ?: return@use false
            // Publish the owner-stamped sidecar durably before creating or writing frame zero.
            writeJournal()
            val lockFile = File(audio.path + ".lock")
            heldLock = NativeBatchFileFlock.lock(lockFile)
            output = openAudio(audio)
            budgetBytesRemaining = (headroom - maxOf(journal.length(), SIDECAR_HEADROOM_RESERVE_BYTES)).coerceAtLeast(0L)
            val openNow = nowMs()
            lastAudioSyncMs = openNow
            lastCheckpointMs = openNow
            true
        }
    }

    private fun refreshBudget(additionalBytes: Long): Boolean {
        val budgetFile = File(directory, ".budget.lock")
        return NativeBatchFileFlock.lock(budgetFile).use {
            val headroom = measureBudgetHeadroom(additionalBytes + SIDECAR_HEADROOM_RESERVE_BYTES)
                ?: return@use false
            budgetBytesRemaining = (headroom - SIDECAR_HEADROOM_RESERVE_BYTES).coerceAtLeast(0L)
            true
        }
    }

    /**
     * Caller holds .budget.lock. Scans retained audio + sidecar bytes once per
     * segment open (or when cached headroom runs out) instead of on every BLE frame.
     * Returns remaining byte headroom bounded by both [maxBytes] and free disk space
     * above [MIN_FREE_BYTES], or null when over budget.
     */
    private fun measureBudgetHeadroom(additionalBytes: Long): Long? {
        budgetScansForTesting += 1
        val entries = directory.listFiles().orEmpty()
        var files = 0
        var usedBytes = 0L
        for (entry in entries) {
            if (!entry.isFile) continue
            val name = entry.name
            if (name.endsWith(".bin") || name.endsWith(".bin.torn")) {
                files += 1
                usedBytes += entry.length()
            } else if (name.endsWith(".batch-journal")) {
                usedBytes += entry.length()
            }
        }
        val hasFileSlot = if (audio.exists()) files <= MAX_FILES else files < MAX_FILES
        val quotaRemaining = maxBytes - usedBytes
        val freeReserveHeadroom = availableBytes() - MIN_FREE_BYTES
        val remaining = minOf(quotaRemaining, freeReserveHeadroom)
        if (!hasFileSlot || remaining < additionalBytes) {
            return null
        }
        return remaining
    }

    private fun checkpoint(jobId: String? = null, keptOnDevice: Boolean = false) {
        val metadata = metadata(jobId, keptOnDevice)
        persist(journal, metadata)
        lastCheckpointMs = nowMs()
    }

    private fun writeJournal(jobId: String? = null) = checkpoint(jobId)

    private fun metadata(jobId: String?, keptOnDevice: Boolean): JSONObject {
        val value = JSONObject()
            .put("timer_start", startEpochSeconds)
            .put("codec", codec)
            .put("channel", 1)
            .put("sample_rate", 16000)
            .put("status", if (jobId == null) "miss" else "uploaded")
            .put("storage", "disk")
            .put("on_device_only", keptOnDevice)
            .put("captured_on_device_only", if (keptOnDevice) false else JSONObject.NULL)
            .put("kept_for_allowance", keptOnDevice)
            .put("file_path", fileName)
            .put("seconds", ((frames + framesPerSecond - 1) / framesPerSecond).coerceAtLeast(1))
            .put("device", batchDevice)
            .put("device_model", "Omi")
            .put("storage_offset", 0)
            .put("storage_total_bytes", bytes)
            .put("file_num", 1)
            .put("total_frames", frames)
            .put("frame_size", frameSize)
            .put("synced_frame_offset", 0)
            .put("owner_uid", ownerUid)
            .put("sealed_at_ms", if (sealed) nowMs() else JSONObject.NULL)
        // Keep the source key in memory for rotation, but only bind the handoff file.
        if (postHandoff) value.put("post_handoff", true)
        else value.put("recording_session_id", recordingSessionId)
        if (frames > 0) value.put("file_sha256", digest.cloneDigest())
        if (!jobId.isNullOrBlank()) {
            value.put("job_id", jobId).put("syncJobId", jobId).put("uploaded_at", nowMs() / 1000)
        }
        return value
    }

    @Synchronized
    fun recordKeptOnDevice() {
        checkpoint(keptOnDevice = true)
    }

    private fun MessageDigest.cloneDigest(): String = try {
        (clone() as MessageDigest).digest().joinToString("") { "%02x".format(it) }
    } catch (_: CloneNotSupportedException) {
        ""
    }
}
