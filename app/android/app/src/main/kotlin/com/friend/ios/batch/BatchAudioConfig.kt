// Owns parsed Android batch-audio config snapshots cached across BLE packets.
// Constraint: preserve exact JSON field defaults and fail-closed parse handling.
package com.friend.ios.batch

import android.util.Log
import org.json.JSONObject
import java.util.Locale

internal data class BatchAudioConfig(
    val deviceId: String,
    val codec: String,
    val sampleRate: Int,
    val serviceUuid: String,
    val characteristicUuid: String,
    val deviceType: String,
    val dir: String,
)

internal fun parseBatchAudioConfig(raw: String, dir: String): BatchAudioConfig? = try {
    val json = JSONObject(raw)
    val deviceId = json.optString("deviceId")
    val serviceUuid = json.optString("serviceUuid").lowercase(Locale.US)
    val characteristicUuid = json.optString("characteristicUuid").lowercase(Locale.US)
    if (deviceId.isEmpty() || serviceUuid.isEmpty() || characteristicUuid.isEmpty()) {
        null
    } else {
        BatchAudioConfig(
            deviceId = deviceId,
            codec = json.optString("codec", "opus"),
            sampleRate = json.optInt("sampleRate", 16000),
            serviceUuid = serviceUuid,
            characteristicUuid = characteristicUuid,
            deviceType = json.optString("deviceType", "omi"),
            dir = dir,
        )
    }
} catch (e: Exception) {
    Log.w("OmiBle.BatchWriter", "invalid batch config: ${e.message}")
    null
}

/** Parses [raw] once per distinct directory and config text. */
internal class BatchAudioConfigCache {
    private val cache = SingleSlotCache<Pair<String, String>, BatchAudioConfig?>()

    fun load(dir: String, raw: String): BatchAudioConfig? =
        cache.get(dir to raw) { parseBatchAudioConfig(raw, dir) }
}
