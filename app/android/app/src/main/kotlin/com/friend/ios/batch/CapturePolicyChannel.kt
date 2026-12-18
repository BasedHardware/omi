package com.friend.ios.batch

import android.content.Context
import com.friend.ios.ble.OmiBleManager
import org.json.JSONObject
import java.io.File
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

/** Both UI and WorkManager engines reconcile the persisted capture policy during preferences startup. */
object CapturePolicyChannel {
    fun register(context: Context, flutterEngine: FlutterEngine) {
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "com.omi/capture_policy").setMethodCallHandler {
            call, result ->
            if (call.method == "enterLockedPark") {
                result.success(OmiBleManager.isInitialized &&
                    OmiBleManager.instance.enterLockedPark(JSONObject(call.arguments as Map<*, *>)))
                return@setMethodCallHandler
            }
            if (call.method == "exitLockedPark") {
                val files = if (OmiBleManager.isInitialized) OmiBleManager.instance.batchAudioWriter.exitLockedPark() else emptyList()
                result.success(files.map { file ->
                    mapOf("path" to file.path, "receipt" to runCatching { File(file.path + ".uploaded.json").readText() }.getOrDefault(""))
                })
                return@setMethodCallHandler
            }
            if (call.method == "claimLockedPark") {
                val available = !OmiBleManager.isInitialized || !OmiBleManager.instance.batchAudioWriter.lockedParkActive
                if (available) (call.arguments as List<*>).filterIsInstance<String>().forEach(OmiLockedParkUploader::release)
                result.success(available)
                return@setMethodCallHandler
            }
            if (call.method == "getRevision") {
                result.success(CaptureAdmissionLatch.highWaterRevision())
                return@setMethodCallHandler
            }
            if (call.method != "setMuted") {
                result.notImplemented()
                return@setMethodCallHandler
            }
            val muted = call.argument<Boolean>("muted")
            val revision = when (val raw = call.argument<Any>("revision")) {
                is Int -> raw.toLong()
                is Long -> raw
                else -> null
            }
            if (muted == null || revision == null || revision < 0) {
                result.error("invalid_capture_policy", "muted must be bool and revision must be nonnegative", null)
                return@setMethodCallHandler
            }
            val persisted = runCatching {
                context.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
                    .getString("flutter.capturePolicy", null)
            }.getOrNull()?.let(CaptureAdmissionPolicy::parse)
            if (revision < (persisted?.revision ?: 0L)) {
                result.error("stale_capture_policy", "capture policy revision is older than durable state", null)
                return@setMethodCallHandler
            }
            // Release only after the canonical unmuted revision is visible.
            // Mute does not depend on storage succeeding.
            if (!muted && (persisted == null || persisted.muted || persisted.revision != revision)) {
                result.error("capture_policy_not_durable", "unmuted policy is not durably persisted", null)
                return@setMethodCallHandler
            }
            if (!CaptureAdmissionLatch.apply(muted, revision)) {
                result.error("stale_capture_policy", "capture policy revision is older or conflicts", null)
                return@setMethodCallHandler
            }
            result.success(true)
        }
    }
}
