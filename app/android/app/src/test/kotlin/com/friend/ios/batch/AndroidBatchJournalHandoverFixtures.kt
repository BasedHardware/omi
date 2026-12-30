// Owns deterministic generation and verification of the frozen Android background
// batch journal handover fixtures shared with Flutter recovery and SQLite tests.
// Enforces byte-for-byte writer-to-reader parity across both Opus codecs.
package com.friend.ios.batch

import org.json.JSONObject
import java.io.File
import java.util.Base64

internal object AndroidBatchJournalHandoverFixtures {
    const val RELATIVE_FIXTURE_PATH = "test/fixtures/android_background_batch_journal/handover_fixtures.json"

    data class Spec(
        val id: String,
        val codec: String,
        val ownerUid: String,
        val recordingSessionId: String,
        val deviceId: String,
        val startEpochSeconds: Long,
        val fileToken: String,
        val checkpointFrames: Int,
        val tailFrames: Int,
        val tornTailBytes: ByteArray,
        val sealBeforeJob: Boolean,
        val jobId: String?,
        val uploadedAtSeconds: Long?,
    )

    val specs: List<Spec> = listOf(
        Spec(
            id = "opus_fs160_checkpoint_tail_torn",
            codec = "opus",
            ownerUid = "owner-a",
            recordingSessionId = "session-handover-fs160-torn",
            deviceId = "device-android-a",
            startEpochSeconds = 1_766_850_000L,
            fileToken = "11111111111111111111111111111111",
            checkpointFrames = 100,
            tailFrames = 3,
            tornTailBytes = byteArrayOf(9, 0, 0, 0, 0x2A),
            sealBeforeJob = false,
            jobId = null,
            uploadedAtSeconds = null,
        ),
        Spec(
            id = "opus_fs320_checkpoint_tail_torn",
            codec = "opus_fs320",
            ownerUid = "owner-a",
            recordingSessionId = "session-handover-fs320-torn",
            deviceId = "device-android-a",
            startEpochSeconds = 1_766_850_010L,
            fileToken = "22222222222222222222222222222222",
            checkpointFrames = 50,
            tailFrames = 2,
            tornTailBytes = byteArrayOf(7, 0, 0, 0),
            sealBeforeJob = false,
            jobId = null,
            uploadedAtSeconds = null,
        ),
        Spec(
            id = "opus_fs160_persisted_job",
            codec = "opus",
            ownerUid = "owner-a",
            recordingSessionId = "session-handover-fs160-job",
            deviceId = "device-android-a",
            startEpochSeconds = 1_766_850_020L,
            fileToken = "33333333333333333333333333333333",
            checkpointFrames = 100,
            tailFrames = 0,
            tornTailBytes = ByteArray(0),
            sealBeforeJob = true,
            jobId = "bp_native_job_fs160",
            uploadedAtSeconds = 1_766_850_025L,
        ),
        Spec(
            id = "opus_fs320_persisted_job",
            codec = "opus_fs320",
            ownerUid = "owner-a",
            recordingSessionId = "session-handover-fs320-job",
            deviceId = "device-android-a",
            startEpochSeconds = 1_766_850_030L,
            fileToken = "44444444444444444444444444444444",
            checkpointFrames = 50,
            tailFrames = 0,
            tornTailBytes = ByteArray(0),
            sealBeforeJob = true,
            jobId = "bp_native_job_fs320",
            uploadedAtSeconds = 1_766_850_035L,
        ),
    )

    fun fixtureFile(): File {
        var dir: File? = File(System.getProperty("user.dir") ?: ".").absoluteFile
        while (dir != null) {
            if (File(dir, "pubspec.yaml").isFile && File(dir, "test").isDirectory) {
                return File(dir, RELATIVE_FIXTURE_PATH)
            }
            dir = dir.parentFile
        }
        error("Could not locate app/$RELATIVE_FIXTURE_PATH from ${System.getProperty("user.dir")}")
    }

    fun generateAll(workDir: File): JSONObject {
        val fixtures = JSONObject()
        for (spec in specs) {
            val caseDir = File(workDir, spec.id).apply { mkdirs() }
            fixtures.put(spec.id, generateCase(caseDir, spec))
        }
        return JSONObject()
            .put("schema_version", 1)
            .put("source_commit", "b62c4a9b9f0765700697102febeca0ee3d2a6b13")
            .put("cases", fixtures)
    }

    fun generateCase(directory: File, spec: Spec): JSONObject {
        val startMs = spec.startEpochSeconds * 1000L
        val journal = AndroidBackgroundBatchJournal(
            directory = directory,
            ownerUid = spec.ownerUid,
            recordingSessionId = spec.recordingSessionId,
            codec = spec.codec,
            deviceId = spec.deviceId,
            startEpochSeconds = spec.startEpochSeconds,
            nowMs = { startMs },
            availableBytes = { 1024L * 1024L * 1024L },
            fileToken = spec.fileToken,
            checkpointIntervalSeconds = 1L,
        )
        val totalCompleteFrames = spec.checkpointFrames + spec.tailFrames
        for (index in 0 until totalCompleteFrames) {
            val payload = byteArrayOf(
                ((index + 1) and 0xFF).toByte(),
                ((spec.startEpochSeconds + index) and 0xFF).toByte(),
                (0xA0 or (index and 0x0F)).toByte(),
            )
            check(journal.append(payload)) { "Failed appending frame $index for ${spec.id}" }
        }
        if (spec.sealBeforeJob) {
            journal.seal("duration")
        }
        val audioFile = journal.file
        val sidecarFile = File(audioFile.path + ".batch-journal")
        val completeBytes = audioFile.readBytes()
        val rawAudioBytes = completeBytes + spec.tornTailBytes
        val sidecarJson = JSONObject(sidecarFile.readText())
        if (!spec.sealBeforeJob) {
            // Release test lock only after snapshotting the unsealed crash-state sidecar & audio.
            journal.seal("test_cleanup")
        }
        if (spec.jobId != null && spec.uploadedAtSeconds != null) {
            NativeBatchUploadState.withJob(sidecarJson, spec.jobId, spec.uploadedAtSeconds)
        }
        val encoder = Base64.getEncoder()
        return JSONObject()
            .put("audio_filename", audioFile.name)
            .put("journal_filename", sidecarFile.name)
            .put("audio_base64", encoder.encodeToString(rawAudioBytes))
            .put("expected_complete_audio_base64", encoder.encodeToString(completeBytes))
            .put("expected_complete_frames", totalCompleteFrames)
            .put("expected_complete_bytes", completeBytes.size)
            .put("expected_torn_bytes", spec.tornTailBytes.size)
            .put("journal", sidecarJson)
    }

    fun canonicalize(obj: JSONObject): String {
        val sortedKeys = obj.keys().asSequence().toList().sorted()
        val entries = sortedKeys.joinToString(",") { key ->
            val value = obj.get(key)
            val rendered = when (value) {
                is JSONObject -> canonicalize(value)
                JSONObject.NULL -> "null"
                is String -> JSONObject.quote(value)
                else -> value.toString()
            }
            "${JSONObject.quote(key)}:$rendered"
        }
        return "{$entries}"
    }
}
