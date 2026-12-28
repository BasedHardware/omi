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
) {
    companion object {
        const val MAX_BYTES = 256L * 1024 * 1024
        const val MAX_FILES = 4096
        const val MIN_FREE_BYTES = 512L * 1024 * 1024
        const val MAX_SECONDS = 60L
        const val MAX_FRAME_BYTES = 1275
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
    private var lastCheckpointMs = nowMs()
    private var frames = 0L
    private var bytes = 0L
    private var sealed = false
    var sealReason: String? = null
        private set

    init {
        require(ownerUid.isNotBlank())
        require(recordingSessionId.isNotBlank())
        require(deviceId.isNotBlank())
        require(fileToken.matches(Regex("[0-9a-f]{32}"))) { "Invalid batch journal token: $fileToken" }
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
            ensureOpen()
            val encoded = ByteArray(frame.size + 4)
            encoded[0] = frame.size.toByte()
            encoded[1] = (frame.size ushr 8).toByte()
            encoded[2] = (frame.size ushr 16).toByte()
            encoded[3] = (frame.size ushr 24).toByte()
            frame.copyInto(encoded, 4)
            NativeBatchFileFlock.lock(File(directory, ".budget.lock")).use {
                if (!hasBudget(encoded.size.toLong())) {
                    seal("disk_budget")
                    return false
                }
                val before = output!!.length()
                try {
                    output!!.write(encoded)
                } catch (_: Exception) {
                    output!!.setLength(before)
                    output!!.fd.sync()
                    seal("write_error")
                    return false
                }
            }
            digest.update(encoded)
            frames += 1
            bytes += encoded.size
            if (frames % framesPerSecond == 0L || nowMs() - lastCheckpointMs >= 1000L) {
                output!!.fd.sync()
                checkpoint()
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

    private fun ensureOpen() {
        if (output != null) return
        directory.mkdirs()
        val budgetFile = File(directory, ".budget.lock")
        NativeBatchFileFlock.lock(budgetFile).use {
            if (!hasBudget(0)) {
                throw IllegalStateException("batch journal disk budget exhausted")
            }
            // Publish the owner-stamped sidecar durably before creating or writing frame zero.
            writeJournal()
            val lockFile = File(audio.path + ".lock")
            heldLock = NativeBatchFileFlock.lock(lockFile)
            output = openAudio(audio)
            lastCheckpointMs = nowMs()
        }
    }

    /** Caller holds .budget.lock. Audio and sidecars use the same ceiling as MobileBatchBuffer. */
    private fun hasBudget(additionalBytes: Long): Boolean {
        val entries = directory.listFiles().orEmpty()
        val files = entries.count { it.isFile && (it.name.endsWith(".bin") || it.name.endsWith(".bin.torn")) }
        val usedBytes = entries.filter {
            it.isFile && (it.name.endsWith(".bin") || it.name.endsWith(".bin.torn") || it.name.endsWith(".batch-journal"))
        }.sumOf { it.length() }
        val hasFileSlot = if (audio.exists()) files <= MAX_FILES else files < MAX_FILES
        return hasFileSlot && usedBytes + additionalBytes <= MAX_BYTES && availableBytes() >= MIN_FREE_BYTES
    }

    private fun checkpoint(jobId: String? = null, keptOnDevice: Boolean = false) {
        val metadata = metadata(jobId, keptOnDevice)
        val temp = File(journal.path + ".tmp")
        FileOutputStream(temp).use { stream ->
            stream.write(metadata.toString().toByteArray(Charsets.UTF_8))
            stream.flush()
            stream.fd.sync()
        }
        if (!temp.renameTo(journal)) throw java.io.IOException("batch journal checkpoint rename failed")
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
            .put("recording_session_id", recordingSessionId)
            .put("owner_uid", ownerUid)
            .put("sealed_at_ms", if (sealed) nowMs() else JSONObject.NULL)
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
