package com.friend.ios.ble

import android.app.ApplicationExitInfo
import android.bluetooth.BluetoothManager
import android.content.Context
import android.os.Build
import androidx.core.content.ContextCompat
import org.json.JSONObject
import kotlin.math.abs

/** Scoped to explicitly saved pairings; scan results never authorize retries. */
internal class BleSavedReconnect {
    private val blocked = mutableSetOf<String>()
    private val enabled = mutableSetOf<String>()
    private val attempts = mutableMapOf<String, Long>()
    private val reported = mutableMapOf<String, MutableSet<String>>()
    private val outages = mutableMapOf<String, Long>()

    @Synchronized fun allow(address: String) { blocked.remove(address.uppercase()) }
    @Synchronized fun block(address: String) {
        setEnabled(address, false)
        blocked.add(address.uppercase())
    }
    @Synchronized fun isBlocked(address: String): Boolean = address.uppercase() in blocked

    @Synchronized fun isEnabled(address: String): Boolean = address.uppercase() in enabled

    @Synchronized fun setEnabled(address: String, value: Boolean) {
        val key = address.uppercase()
        if (value) enabled.add(key) else {
            enabled.remove(key)
            blocked.remove(key)
            reported.remove(key)
            attempts.remove(key)
            outages.remove(key)
        }
    }

    @Synchronized fun event(address: String, result: String, now: Long): Triple<Long, String, Long>? {
        val key = address.uppercase()
        if (key !in enabled || (result != "attempted" && key !in attempts)) return null
        if (result == "attempted") attempts[key] = (attempts[key] ?: 0) + 1
        val start = outages.getOrPut(key) { now }
        val seen = reported.getOrPut(key) { mutableSetOf() }
        if (result in seen || (seen.size >= 7 && result != "connected")) return null
        seen.add(result)
        val event = Triple(attempts[key] ?: 0, result, (now - start).coerceAtLeast(0))
        if (result == "connected") {
            attempts.remove(key)
            outages.remove(key)
            reported.remove(key)
        }
        return event
    }
}

/** Companion callbacks for a superseded association must not revive its old link. */
internal fun matchesManagedDevice(address: String, saved: String?): Boolean =
    saved == null || saved.substringBefore("|").equals(address, ignoreCase = true)

/**
 * The saved pendant (address, requiresBond) a start with no UI may reconnect. The service
 * outlives the app only in persistent mode (Background Mode), so only then is it restored.
 */
internal fun savedDeviceToRestore(
    persistentMode: Boolean,
    userDisconnected: Boolean,
    bluetoothGranted: Boolean,
    saved: String?,
): Pair<String, Boolean>? {
    if (!persistentMode || userDisconnected || !bluetoothGranted) return null
    val parts = saved?.split("|") ?: return null
    if (parts.size != 2 || parts[0].isBlank()) return null
    return parts[0] to parts[1].toBoolean()
}

internal fun savedDeviceToRestore(context: Context): Pair<String, Boolean>? =
    savedDeviceToRestore(context, OmiBleForegroundService.isPersistentModeEnabled(context))

private fun savedDeviceToRestore(context: Context, persistentMode: Boolean): Pair<String, Boolean>? {
    val prefs = context.getSharedPreferences("ble_config", Context.MODE_PRIVATE)
    return savedDeviceToRestore(
        persistentMode = persistentMode,
        userDisconnected = prefs.getBoolean("user_disconnected", false),
        bluetoothGranted = ContextCompat.checkSelfPermission(context, "android.permission.BLUETOOTH_CONNECT") == 0,
        saved = prefs.getString("managed_device", null),
    )
}

/**
 * True when an app update killed a live link that [savedDeviceToRestore] will not bring back.
 * A disconnect removes the session row, but a crash or a reboot leaves it behind just like an
 * update does. So the row must come from the process this update killed, which needs the
 * exit Android recorded (API 30) and device health recording. Unproven means no notice.
 */
internal fun updateCutLink(context: Context): Boolean {
    if (OmiBleForegroundService.isPersistentModeEnabled(context)) return false
    // The app was opened before this broadcast arrived and reconnects by itself.
    if (OmiBleManager.isAppForeground || OmiBleForegroundService.isActive()) return false
    // Turning Bluetooth off closes the link but keeps the row.
    if (context.getSystemService(BluetoothManager::class.java)?.adapter?.isEnabled != true) return false
    val address = savedDeviceToRestore(context, persistentMode = true)?.first ?: return false
    val prefs = context.getSharedPreferences("ble_diagnostics", Context.MODE_PRIVATE)
    fun json(key: String) = runCatching { JSONObject(prefs.getString(key, null) ?: "{}") }.getOrElse { JSONObject() }
    val exit = json("previous_run_exit").optJSONObject("exit") ?: return false
    val endedAt = exit.optLong("timestamp_ms")
    val startedAt = prefs.getLong("previous_run_started_at_ms", 0)
    if (startedAt <= 0 || json("session_${address.uppercase()}").optLong("started_at") !in startedAt..endedAt) return false
    val updatedAt = context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime
    return exitedForUpdate(Build.VERSION.SDK_INT, exit.optInt("reason"), endedAt, updatedAt)
}

/**
 * Android names an update as the cause only from 14 on. Before that it kills the app and stamps
 * the update in one step; later versions can compile the new code for minutes in between.
 */
internal fun exitedForUpdate(sdk: Int, reason: Int, endedAt: Long, updatedAt: Long): Boolean =
    if (sdk >= 34) reason == ApplicationExitInfo.REASON_PACKAGE_UPDATED else abs(updatedAt - endedAt) <= 60_000L
