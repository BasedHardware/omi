package com.friend.ios.batch

import android.os.Handler
import android.os.Looper
import java.util.UUID

import android.content.Context
import android.util.Log
import org.json.JSONObject
import java.io.File

/**
 * Batch (offline) capture sink. When the user enables "batch mode", incoming BLE
 * audio is NOT streamed to the transcription socket — instead each opus/pcm frame
 * is appended to a local `.bin` file with the exact length-prefixed layout the
 * Omi offline-sync backend (`POST /v2/sync-local-files`) expects.
 *
 * Files are named `audio_omibatch_{codec}_{sampleRate}_{channel}_fs{frameSize}_{startSec}_{cutId}_{startSec}.bin`
 * (the `omibatch` device marker distinguishes these from offline-sync WAL files,
 * which share this directory; the backend treats the device segment as a label.)
 * so the backend can parse the codec, frame size and start timestamp. Flutter later
 * scans the directory, registers each finalized file as a WAL and uploads it.
 *
 * This runs entirely native (called from [OmiBleForegroundService]'s characteristic
 * listener) so the Flutter engine does no per-packet work while the app is
 * minimized/closed. It self-gates on the `batchModeEnabled` pref and is mutually
 * exclusive with [OmiBackgroundAudioStreamer] (which is disabled in batch mode via
 * `nativeBleStreamingEnabled=false`).
 *
 * File mechanics (durability, .part promotion, recovery) live in [BaseBatchAudioWriter];
 * this class owns the notification-driven policy: config matching, mute/cut prefs,
 * per-device frame extraction, silence-gap finalize and wall-clock rotation.
 */
class OmiBatchAudioWriter(
    private val context: Context,
    private val enqueuePark: (Context, File, JSONObject) -> Unit = OmiLockedParkUploader.Companion::enqueue,
) : BaseBatchAudioWriter(context, TAG, "audio_omibatch_") {
    companion object {
        private const val TAG = "OmiBle.BatchWriter"
        private const val MAX_FILE_BYTES = 32L * 1024 * 1024 // ~32 MB per file
        private const val MAX_FILE_SECONDS = 900L // 15 min per file
        private const val GAP_MS = 30_000L // close current file after this silence gap
    }

    private var lastFrameMs: Long = 0

    @Volatile
    private var wasEnabled = false

    @Volatile private var park: BatchAudioConfig? = null
    private var upload: JSONObject? = null
    private val parkedFiles = mutableListOf<File>()
    private val timer by lazy { Handler(Looper.getMainLooper()) }
    private val gapCheck = object : Runnable {
        override fun run() = synchronized(lock) {
            if (park == null || !isOpenLocked) return@synchronized
            val now = System.currentTimeMillis()
            val wait = minOf(lastFrameMs + GAP_MS, (currentStartSec + 150) * 1000) - now
            if (wait <= 0) closeCurrentLocked("park_cut") else timer.postDelayed(this, wait)
            Unit
        }
    }

    fun enterLockedPark(args: JSONObject): Boolean = synchronized(lock) {
        val dir = args.optString("dir")
        val config = parseBatchAudioConfig(args.toString(), dir) ?: return false
        if (park != null || dir.isEmpty() || config.deviceType != "omi" ||
            config.codec !in listOf("opus", "opus_fs320") || config.sampleRate != 16000 ||
            args.optString("recordingSessionId").isEmpty() || args.optString("uid").isEmpty()) return false
        val stt = stringPref("customSttConfig")
        if (stt.isNotEmpty() && runCatching { JSONObject(stt).getString("provider") }.getOrNull() != "omi") return false
        args.put("sttSnapshot", stt)
        if (!permitsPark(args)) return false
        closeCurrentLocked("park_enter")
        wasEnabled = false
        upload = args
        park = config
        true
    }

    private fun permitsPark(args: JSONObject): Boolean =
        stringPref("uid") == args.optString("uid") && boolPref("autoSyncOfflineRecordings", true) &&
            !boolPref("batchModeEnabled", false) && !boolPref("onDeviceOverflowActive", false) &&
            stringPref("customSttConfig") == args.optString("sttSnapshot")

    fun exitLockedPark(): List<File> = synchronized(lock) {
        if (park != null) closeCurrentLocked("park_exit")
        park = null
        upload = null
        parkedFiles.forEach { OmiLockedParkUploader.release(it.name) }
        parkedFiles.toList().also { parkedFiles.clear() }
    }

    val lockedParkActive get() = park != null

    override fun onFinalizedLocked(file: File, reason: String) {
        val args = upload ?: return super.onFinalizedLocked(file, reason)
        parkedFiles.add(file)
        if (reason != "park_exit" && reason != "write_error" && permitsPark(args)) {
            enqueuePark(context, file, args)
        }
    }

    override fun onOpenedLocked(partFile: File) {
        val rawGeolocation = runCatching {
            (upload ?: JSONObject(stringPref("nativeBleStreamConfig")))
                .optJSONObject("geolocation")
                ?.toString()
        }.getOrNull() ?: return
        val audioFile = File(partFile.parentFile, partFile.name.removeSuffix(PART_SUFFIX))
        persistNativeBatchGeolocationSidecar(audioFile, rawGeolocation, TAG)
    }

    /** Audio target for this device if batch mode is on — used by the foreground
     *  service to subscribe to the audio characteristic when Flutter is dead. */
    fun configuredAudioTargetFor(address: String): Pair<String, String>? {
        val config = park ?: loadConfig() ?: return null
        if (!config.deviceId.equals(address, ignoreCase = true)) return null
        return config.serviceUuid to config.characteristicUuid
    }

    fun handleCharacteristic(address: String, serviceUuid: String, characteristicUuid: String, value: ByteArray): Boolean {
        val parked = park
        if (parked != null && parked.deviceId.equals(address, true) && matches(parked, serviceUuid, characteristicUuid)) {
            synchronized(lock) {
                if (park !== parked) return false
                val args = upload ?: return false
                if (permitsPark(args)) {
                    val admission = captureAdmissionPolicy()
                    if (admission.muted) {
                        if (isOpenLocked) lastFrameMs = System.currentTimeMillis()
                        return true
                    }
                    val frames = transformFrames(parked.deviceType, value)
                    if (frames.isEmpty() || runCatching { writeFrames(parked, frames, admission.revision) }.getOrDefault(false)) return true
                }
                Log.w(TAG, "park admission or disk write failed, resuming normal route")
                closeCurrentLocked("park_exit")
                park = null
                upload = null
            }
        }
        val config = loadConfig()
        if (config == null) {
            // Offline mode is off (the common case). Finalize an in-progress file only on the
            // enabled->disabled edge — don't take the lock on every packet when batch mode is off.
            if (wasEnabled) {
                wasEnabled = false
                stop("disabled")
            }
            return false
        }
        wasEnabled = true
        if (config.deviceType == "limitless") return false // LimitlessFlashDrainEngine owns that device
        if (!config.deviceId.equals(address, ignoreCase = true)) return false
        if (!matches(config, serviceUuid, characteristicUuid)) return false

        // Stamp the packet before doing any work. The policy is checked again under
        // the write lock so a packet admitted before mute/revision change cannot
        // cross the native file boundary.
        val admittedRevision = captureAdmissionPolicy().revision
        if (captureAdmissionPolicy().muted) {
            synchronized(lock) { if (isOpenLocked) lastFrameMs = System.currentTimeMillis() }
            return false
        }
        // Manual "New recording": finalize the current file now; this packet opens a fresh one.
        if (boolPref("batchCutRequested", false)) {
            prefs().edit().putBoolean("flutter.batchCutRequested", false).apply()
            stop("manual")
        }

        val frames = transformFrames(config.deviceType, value)
        if (frames.isNotEmpty()) synchronized(lock) {
            if (park == null) writeFrames(config, frames, admittedRevision)
        }
        return false // Preserve the existing non-park notification path.
    }

    private fun writeFrames(config: BatchAudioConfig, frames: List<ByteArray>, admittedRevision: Long): Boolean {
        val now = System.currentTimeMillis()

        val currentPolicy = captureAdmissionPolicy()
        if (!currentPolicy.permits(admittedRevision)) {
            if (isOpenLocked) lastFrameMs = now
            return true
        }

        // Gap finalize: a pause longer than GAP_MS starts a new file (so the
        // backend places resumed audio as a separate conversation).
        if (isOpenLocked && lastFrameMs > 0 && now - lastFrameMs > GAP_MS) {
            closeCurrentLocked("gap")
        }
        // Rotation: bound file size/duration (between packets, never mid-packet).
        if (isOpenLocked && (currentBytes >= MAX_FILE_BYTES || (now / 1000 - currentStartSec) >= (if (park != null) 150L else MAX_FILE_SECONDS))) {
            closeCurrentLocked("rotate")
        }

        if (!isOpenLocked) {
            val startSec = now / 1000
            val frameSize = if (config.codec == "opus_fs320") 320 else 160
            // Tag the device segment as `omibatch` so the Dart scanner can tell batch
            // recordings apart from offline-sync WAL flushes, which share this directory
            // and the same audio_*.bin naming. The backend ignores this segment; keep it
            // in sync with Dart's `batchRecordingDevice`.
            val cutId = UUID.randomUUID().toString().replace("-", "")
            val marker = if (park != null) "omibatchpark$cutId"
                else if (boolPref("onDeviceOverflowActive", false)) "omibatchoverflow" else "omibatch"
            // Keep the timestamp in both reader positions, as on iOS. Park already has a unique marker.
            val cut = if (park == null) "${startSec}_${cutId}_" else ""
            val name = "audio_${marker}_${config.codec}_${config.sampleRate}_1_fs${frameSize}_$cut${startSec}.bin$PART_SUFFIX"
            upload?.let { args ->
                val owner = JSONObject().put("uid", args.getString("uid"))
                if (args.has("recordingSessionId")) owner.put("recordingSessionId", args.getString("recordingSessionId"))
                else owner.put("postHandoff", true)
                val meta = File(config.dir, name.removeSuffix(PART_SUFFIX) + ".park.json")
                meta.parentFile?.mkdirs()
                meta.outputStream().use { it.write(owner.toString().toByteArray()); it.fd.sync() }
            }
            if (!openLocked(config.dir, name, startSec, now)) return false
            if (park != null) timer.postDelayed(gapCheck, GAP_MS)
        }

        // Opening/rotating a file can run arbitrary filesystem work. Re-read
        // immediately before the write so a policy transition during that
        // work cannot admit this packet.
        if (!captureAdmissionPolicy().permits(admittedRevision)) {
            if (isOpenLocked) lastFrameMs = now
            return true
        }
        if (!writeFramesLocked(frames)) return false

        lastFrameMs = now
        maybeFsyncLocked(now)
        return true
    }

    override fun onClosedLocked() {
        if (park != null) {
            timer.removeCallbacks(gapCheck)
            // WorkManager may still hold the handoff config. Never mutate it in place.
            upload?.takeIf { it.has("recordingSessionId") }?.let {
                upload = JSONObject(it.toString()).apply { remove("recordingSessionId") }
            }
        }
        lastFrameMs = 0
    }

    // ── Frame extraction (mirrors OmiBackgroundAudioStreamer.transformFrames) ──

    private fun transformFrames(deviceType: String, value: ByteArray): List<ByteArray> =
        when (deviceType) {
            "omi", "openglass" -> if (value.size <= 3) emptyList() else listOf(value.copyOfRange(3, value.size))
            "friendPendant" -> {
                if (value.size <= 5) {
                    emptyList()
                } else {
                    val payload = value.copyOfRange(0, value.size - 5)
                    val frames = mutableListOf<ByteArray>()
                    var offset = 0
                    while (offset + 30 <= payload.size) {
                        frames.add(payload.copyOfRange(offset, offset + 30))
                        offset += 30
                    }
                    frames
                }
            }
            else -> {
                Log.w(TAG, "unsupported batch device type: $deviceType")
                emptyList()
            }
        }

    private fun matches(config: BatchAudioConfig, serviceUuid: String, characteristicUuid: String): Boolean =
        config.serviceUuid.equals(serviceUuid, ignoreCase = true) &&
            config.characteristicUuid.equals(characteristicUuid, ignoreCase = true)

    // ── Config ──

    private val configCache = BatchAudioConfigCache()

    private fun loadConfig(): BatchAudioConfig? {
        if (!boolPref("batchModeEnabled", false) && !boolPref("onDeviceOverflowActive", false)) return null
        val dir = stringPref("batchAudioDir")
        if (dir.isEmpty()) return null
        val raw = stringPref("nativeBleStreamConfig")
        if (raw.isEmpty()) return null
        return configCache.load(dir, raw)
    }
}
