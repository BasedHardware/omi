// Owns parsed Limitless flash-drain config cached across BLE notifications.
// Constraint: observe preference toggles on the next packet without prefs().all copies.
package com.friend.ios.limitless

import com.friend.ios.batch.SingleSlotCache
import org.json.JSONObject
import java.util.Locale

internal data class LimitlessDrainConfig(
    val deviceId: String,
    val serviceUuid: String,
    val characteristicUuid: String,
)

internal fun parseLimitlessDrainConfig(raw: String): LimitlessDrainConfig? = try {
    val json = JSONObject(raw)
    if (json.optString("deviceType") != "limitless") {
        null
    } else {
        val deviceId = json.optString("deviceId")
        val serviceUuid = json.optString("serviceUuid").lowercase(Locale.US)
        val characteristicUuid = json.optString("characteristicUuid").lowercase(Locale.US)
        if (deviceId.isEmpty() || serviceUuid.isEmpty() || characteristicUuid.isEmpty()) {
            null
        } else {
            LimitlessDrainConfig(deviceId, serviceUuid, characteristicUuid)
        }
    }
} catch (_: Exception) {
    null
}

/**
 * Batch-mode drain config. Disabled or empty input does not parse. The same
 * config text is parsed once.
 */
internal class LimitlessDrainConfigCache {
    private val cache = SingleSlotCache<String, LimitlessDrainConfig?>()

    fun load(enabled: Boolean, raw: String?): LimitlessDrainConfig? {
        if (!enabled || raw.isNullOrEmpty()) return null
        return cache.get(raw) { parseLimitlessDrainConfig(raw) }
    }
}
