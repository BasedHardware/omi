package com.friend.ios.batch

import org.json.JSONObject
import java.util.Locale

interface NativeBlePreferences {
    fun string(key: String, defaultValue: String = ""): String
    fun boolean(key: String, defaultValue: Boolean = false): Boolean
    fun integer(key: String, defaultValue: Int): Int

    /** Whether a preference key exists, including a present-but-empty value. */
    fun contains(key: String): Boolean = false
}

internal data class NativeBleStreamConfig(
    val deviceId: String,
    val codec: String,
    val sampleRate: Int,
    val source: String,
    val apiBaseUrl: String,
    val serviceUuid: String,
    val characteristicUuid: String,
    val deviceType: String,
    val geolocation: String?,
)

internal data class NativeBleStreamSettings(
    val config: NativeBleStreamConfig,
    val uid: String,
    val token: String,
    val deviceIdHash: String,
    val language: String,
    val sttService: String,
    val timeout: Int,
    val vadGate: Boolean,
)

/** Read security gates synchronously: SharedPreferences listeners can lag BLE callbacks.
 * Only JSON decoding is cached; every use observes the current preference values. */
internal class NativeBleStreamSettingsReader(
    private val prefs: NativeBlePreferences,
    private val flutterAlive: () -> Boolean,
) {
    private var configRaw: String? = null
    private var config: NativeBleStreamConfig? = null
    private var policyRaw: String? = null
    private var allowsForwarding = false

    /**
     * Whether native may stream. Dart clears `nativeBleStreamingEnabled` when the pendant link
     * drops and sets it again when it restarts capture. If the engine dies in between, nobody
     * sets it, and the reconnected pendant stays silent until the app is opened. So without an
     * engine the user's own Background Mode choice decides. A muted pendant and a signed-out
     * phone stay unsubscribed: nobody would send that audio, and the pendant can store it itself.
     */
    fun enabled(): Boolean =
        prefs.boolean("nativeBleStreamingEnabled") ||
            (!flutterAlive() && prefs.boolean("backgroundModeEnabled") && prefs.string("uid").isNotEmpty() &&
                !prefs.boolean("batchModeEnabled") && !prefs.boolean("onDeviceOverflowActive") &&
                !CaptureAdmissionPolicy.load(prefs).muted)

    @Synchronized
    fun config(): NativeBleStreamConfig? {
        if (!enabled()) return null
        val policy = prefs.string("customSttConfig")
        if (policyRaw != policy) {
            allowsForwarding = CustomSttRawAudioPolicy.allowsForwarding(policy)
            policyRaw = policy
        }
        if (!allowsForwarding) return null
        val raw = prefs.string("nativeBleStreamConfig")
        if (raw != configRaw) {
            config = parseConfig(raw)
            configRaw = raw
        }
        // LimitlessFlashDrainEngine owns that device; it has no background stream.
        return config?.takeIf { it.deviceType != "limitless" }
    }

    fun settings(): NativeBleStreamSettings? {
        val config = config() ?: return null
        val uid = prefs.string("uid")
        val token = prefs.string("nativeAuthToken").ifEmpty { prefs.string("authToken") }
        if (uid.isEmpty() || token.isEmpty()) return null
        return NativeBleStreamSettings(
            config, uid, token, prefs.string("deviceIdHash"),
            if (prefs.boolean("hasSetPrimaryLanguage")) {
                prefs.string("userPrimaryLanguage", "multi").ifEmpty { "multi" }
            } else "multi",
            prefs.string("transcriptionModel3", "soniox").ifEmpty { "soniox" },
            prefs.integer("conversationSilenceDuration", 120).takeIf { it > 0 } ?: 120,
            prefs.boolean("vadGateEnabled"),
        )
    }

    private fun parseConfig(raw: String): NativeBleStreamConfig? = try {
        val json = JSONObject(raw)
        val deviceId = json.optString("deviceId")
        val serviceUuid = json.optString("serviceUuid").lowercase(Locale.US)
        val characteristicUuid = json.optString("characteristicUuid").lowercase(Locale.US)
        if (deviceId.isEmpty() || serviceUuid.isEmpty() || characteristicUuid.isEmpty()) null else {
            NativeBleStreamConfig(
                deviceId, json.optString("codec", "pcm8"), json.optInt("sampleRate", 16000),
                json.optString("source"), json.optString("apiBaseUrl"), serviceUuid, characteristicUuid,
                json.optString("deviceType"), json.optJSONObject("geolocation")?.toString(),
            )
        }
    } catch (_: Exception) {
        null
    }
}
