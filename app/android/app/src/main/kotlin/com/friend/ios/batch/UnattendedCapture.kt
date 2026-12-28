package com.friend.ios.batch

// Keep the 1.0.618 reconnect path until real pendant storage and recovery are verified.
internal const val UNATTENDED_CAPTURE_ENABLED = false

/**
 * Background Mode capture while no Flutter engine runs.
 *
 * Dart clears `nativeBleStreamingEnabled` when the pendant link drops and sets it again when it
 * restarts capture. If the engine dies in between, nobody sets it, and the reconnected pendant
 * stays silent until the app is opened. Here native sets the switch itself, so the streamer and
 * its handover back to Dart work as after any other app close.
 *
 * While the phone cannot pass audio on, a subscribed pendant sends it into nothing. Firmware that
 * stores unheard audio is therefore left alone for that time; any other pendant would lose the
 * audio either way and stays subscribed (INV-CAP-1).
 */
internal class UnattendedCapture(
    private val prefs: NativeBlePreferences,
    private val flutterAlive: () -> Boolean,
    private val firmware: (deviceId: String) -> String?,
    private val enabled: Boolean = UNATTENDED_CAPTURE_ENABLED,
    private val setStreaming: (Boolean) -> Unit,
) {
    private val settingsReader = NativeBleStreamSettingsReader(prefs, readConfigUid = enabled)

    /**
     * Sets the streaming switch to [deliverable] where that is allowed. Returns the device to
     * subscribe to or let go of, or null. [engineEnded]: Dart may have died between setting the
     * switch and subscribing, so a switch that is already on is returned too.
     */
    fun reconcile(deliverable: Boolean, engineEnded: Boolean = false): NativeBleStreamConfig? {
        if (!enabled || flutterAlive() || !prefs.boolean("backgroundModeEnabled")) return null
        val unchanged = prefs.boolean("nativeBleStreamingEnabled") == deliverable
        if (unchanged && !(engineEnded && deliverable)) return null
        val config = settingsReader.forwardableConfig() ?: return null
        if (!wanted(config) || (!deliverable && !storesUnheardAudio(firmware(config.deviceId)))) return null
        if (!unchanged) setStreaming(deliverable)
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
