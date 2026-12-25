package com.friend.ios.batch

/**
 * Background Mode capture while no Flutter engine runs.
 *
 * Dart clears `nativeBleStreamingEnabled` when the pendant link drops and sets it again when it
 * restarts capture. If the engine dies in between, nobody sets it, and the reconnected pendant
 * stays silent until the app is opened. Here native sets the switch itself, so the streamer and
 * its handover back to Dart work as after any other app close.
 *
 * Without a network a subscribed pendant sends its audio to a phone that cannot pass it on. Firmware
 * that stores unheard audio is therefore left alone until the network is back; any other pendant
 * would lose that audio either way and stays subscribed (INV-CAP-1).
 */
internal class UnattendedCapture(
    private val prefs: NativeBlePreferences,
    private val flutterAlive: () -> Boolean,
    private val firmware: (deviceId: String) -> String?,
    private val setStreaming: (Boolean) -> Unit,
) {
    /** UNPROVEN: there is a network, but Android has not confirmed that it reaches the internet. */
    enum class Network { NONE, UNPROVEN, VALIDATED }

    private val settingsReader = NativeBleStreamSettingsReader(prefs)

    /** Returns the device whose streaming switch changed, or null. The new value is in the prefs. */
    fun reconcile(network: Network): NativeBleStreamConfig? {
        if (flutterAlive() || !prefs.boolean("backgroundModeEnabled") || network == Network.UNPROVEN) return null
        val streaming = network == Network.VALIDATED
        if (prefs.boolean("nativeBleStreamingEnabled") == streaming) return null
        val config = settingsReader.forwardableConfig() ?: return null
        if (!wanted(config) || (!streaming && !storesUnheardAudio(firmware(config.deviceId)))) return null
        setStreaming(streaming)
        return config
    }

    /** The conditions under which Dart itself would stream this pendant in the background. */
    private fun wanted(config: NativeBleStreamConfig): Boolean {
        val uid = prefs.string("uid")
        return uid.isNotEmpty() && config.uid == uid &&
            // LimitlessFlashDrainEngine owns that device; it has no background stream.
            config.deviceType != "limitless" &&
            !prefs.boolean("batchModeEnabled") && !prefs.boolean("onDeviceOverflowActive") &&
            !CaptureAdmissionPolicy.load(prefs).muted && !mutedBeforePhoneRecording(uid)
    }

    /** A phone recording lifts the mute for its own time; Dart restores it when it ends or next starts. */
    private fun mutedBeforePhoneRecording(uid: String): Boolean =
        prefs.string("captureMicrophonePriorPolicy:$uid") == "muted" ||
            (prefs.boolean("capturePhoneRestorePending") && prefs.boolean("capturePhoneRestoreMuted"))
}

/**
 * CV1 firmware 3.0.23 is the first release that stores audio while a phone is connected but not
 * subscribed. 3.0.21 and older store only while disconnected. An unknown version counts as old.
 */
internal fun storesUnheardAudio(firmware: String?): Boolean {
    val parts = firmware.orEmpty().trim().split(".").map { it.toIntOrNull() ?: return false }
    if (parts.size != 3) return false
    val (major, minor, patch) = parts
    return major > 3 || (major == 3 && (minor > 0 || patch >= 23))
}
