package com.friend.ios.batch

/**
 * Background Mode capture while no Flutter engine runs.
 *
 * Dart clears `nativeBleStreamingEnabled` when the pendant link drops and sets it again when it
 * restarts capture. If the engine dies in between, nobody sets it, and the reconnected pendant
 * stays silent until the app is opened. Here native sets the switch itself, so the streamer and
 * its handover back to Dart work as after any other app close.
 *
 * A pendant that nobody listens to stores its own audio and a subscribed one does not, so without
 * a network the switch goes off again.
 */
internal class UnattendedCapture(
    private val prefs: NativeBlePreferences,
    private val flutterAlive: () -> Boolean,
    private val setStreaming: (Boolean) -> Unit,
) {
    /** UNPROVEN: there is a network, but Android has not confirmed that it reaches the internet. */
    enum class Network { NONE, UNPROVEN, VALIDATED }

    private val settingsReader = NativeBleStreamSettingsReader(prefs)

    /** Returns the device whose streaming switch changed, or null. The new value is in the prefs. */
    fun reconcile(network: Network): NativeBleStreamConfig? {
        if (flutterAlive() || !prefs.boolean("backgroundModeEnabled")) return null
        val streaming = when (network) {
            Network.NONE -> false
            Network.UNPROVEN -> return null
            Network.VALIDATED -> true
        }
        if (prefs.boolean("nativeBleStreamingEnabled") == streaming) return null
        val config = settingsReader.forwardableConfig() ?: return null
        if (!wanted(config)) return null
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
