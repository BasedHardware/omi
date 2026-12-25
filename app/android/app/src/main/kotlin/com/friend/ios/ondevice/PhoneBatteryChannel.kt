package com.friend.ios.ondevice
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.TrafficStats
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.os.Process
import android.os.SystemClock
import android.provider.Settings
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

object PhoneBatteryChannel {
    private val chargingLock = Any()
    private var observerAttachments = 0
    private var observerContext: Context? = null
    @Volatile private var coverageSinceElapsedMs: Long? = null
    @Volatile private var lastChargingElapsedMs: Long? = null

    /**
     * Charger plug/unplug edges only (no polling). The interval charge drop is
     * valid only when this observer covered the whole interval and saw no charge.
     */
    private val powerReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == Intent.ACTION_POWER_CONNECTED || intent?.action == Intent.ACTION_POWER_DISCONNECTED) {
                lastChargingElapsedMs = SystemClock.elapsedRealtime()
            }
        }
    }

    /** Ref-counted per attached engine; the receiver is process scoped (application context). */
    fun attachChargingObserver(context: Context) {
        synchronized(chargingLock) {
            observerAttachments++
            if (observerAttachments > 1) return
            val app = context.applicationContext ?: context
            val filter = IntentFilter().apply {
                addAction(Intent.ACTION_POWER_CONNECTED)
                addAction(Intent.ACTION_POWER_DISCONNECTED)
            }
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    app.registerReceiver(powerReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
                } else {
                    app.registerReceiver(powerReceiver, filter)
                }
                observerContext = app
                lastChargingElapsedMs = null
                coverageSinceElapsedMs = SystemClock.elapsedRealtime()
            } catch (_: Exception) {
                observerContext = null
                coverageSinceElapsedMs = null
            }
        }
    }

    fun detachChargingObserver() {
        synchronized(chargingLock) {
            if (observerAttachments == 0) return
            observerAttachments--
            if (observerAttachments > 0) return
            try { observerContext?.unregisterReceiver(powerReceiver) } catch (_: Exception) {}
            observerContext = null
            coverageSinceElapsedMs = null
            lastChargingElapsedMs = null
        }
    }

    /** Coverage keys for the `read` snapshot; a charging read also counts as an observed charge. */
    fun chargingCoverage(chargingNow: Boolean): Map<String, Any?> {
        val since = coverageSinceElapsedMs
        if (chargingNow && since != null) lastChargingElapsedMs = SystemClock.elapsedRealtime()
        return mapOf(
            "charging_coverage_known" to (since != null),
            "charging_coverage_since_elapsed_ms" to since,
            "last_charging_elapsed_ms" to lastChargingElapsedMs,
        )
    }

    fun register(context: Context, engine: FlutterEngine) {
        attachChargingObserver(context)
        engine.addEngineLifecycleListener(object : FlutterEngine.EngineLifecycleListener {
            override fun onPreEngineRestart() {}
            override fun onEngineWillDestroy() { detachChargingObserver() }
        })
        MethodChannel(engine.dartExecutor.binaryMessenger, "com.omi/phone_battery").setMethodCallHandler {
            call, result ->
            if (call.method == "cpuMillis") {
                result.success(android.os.Process.getElapsedCpuTime())
                return@setMethodCallHandler
            }
            if (call.method != "read") {
                result.notImplemented()
                return@setMethodCallHandler
            }
            try {
                val snapshot = snapshot(context)
                if (snapshot == null) {
                    result.error("battery_unavailable", "Phone battery unavailable", null)
                } else {
                    result.success(snapshot)
                }
            } catch (_: Exception) {
                result.error("battery_unavailable", "Phone battery read failed", null)
            }
        }

    }

    /** The `read` payload, or null when the sticky battery intent is unusable. */
    fun snapshot(context: Context): Map<String, Any?>? {
        val battery = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = battery?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = battery?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
        val status = battery?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val plugged = battery?.getIntExtra(BatteryManager.EXTRA_PLUGGED, -1) ?: -1
        if (level < 0 || scale <= 0 || level > scale || plugged < 0 ||
            status <= BatteryManager.BATTERY_STATUS_UNKNOWN) {
            return null
        }
        val power = context.getSystemService(Context.POWER_SERVICE) as PowerManager
        val charging = plugged != 0
        // Snapshot only. Older Android and failed/unknown reads
        // have no thermal coverage; never synthesize a normal state.
        val thermal = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            try {
                when (power.currentThermalStatus) {
                    PowerManager.THERMAL_STATUS_NONE -> "none"
                    PowerManager.THERMAL_STATUS_LIGHT -> "light"
                    PowerManager.THERMAL_STATUS_MODERATE -> "moderate"
                    PowerManager.THERMAL_STATUS_SEVERE -> "severe"
                    PowerManager.THERMAL_STATUS_CRITICAL -> "critical"
                    PowerManager.THERMAL_STATUS_EMERGENCY -> "emergency"
                    PowerManager.THERMAL_STATUS_SHUTDOWN -> "shutdown"
                    else -> null
                }
            } catch (_: Exception) { null }
        } else { null }
        return mapOf(
            "elapsed_realtime_ms" to SystemClock.elapsedRealtime(),
            "thermal_state" to thermal,
            "battery_level" to ((level.toDouble() / scale) * 100).toInt(),
            "battery_charging" to charging,
            "os_battery_saver" to power.isPowerSaveMode
        ) + appCounters(context) + chargingCoverage(charging)
    }

    /**
     * Read-only, app-attributed OS counters appended to the existing snapshot.
     * Each read is independent: an unsupported API or failure yields null for
     * that key only and never fails the battery snapshot. No subscriptions.
     */
    fun appCounters(context: Context): Map<String, Any?> = mapOf(
        "charge_counter_uah" to safely {
            val manager = context.getSystemService(Context.BATTERY_SERVICE) as? BatteryManager
            chargeCounterOrNull(manager?.getLongProperty(BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER))
        },
        "app_cpu_ms" to safely { cpuMillisOrNull(Process.getElapsedCpuTime()) },
        "app_uid_tx_bytes" to safely { trafficOrNull(TrafficStats.getUidTxBytes(Process.myUid())) },
        "app_uid_rx_bytes" to safely { trafficOrNull(TrafficStats.getUidRxBytes(Process.myUid())) },
        // Boot epoch: per-boot cumulative counters are only comparable within one boot.
        "boot_count" to safely {
            Settings.Global.getInt(context.contentResolver, Settings.Global.BOOT_COUNT, -1).takeIf { it >= 0 }
        },
    )

    /** BatteryManager reports Long.MIN_VALUE (or 0 on some OEMs) when unsupported. */
    fun chargeCounterOrNull(raw: Long?): Long? = raw?.takeIf { it > 0L && it != Long.MIN_VALUE }

    fun trafficOrNull(raw: Long): Long? = raw.takeIf { it != TrafficStats.UNSUPPORTED.toLong() && it >= 0L }

    fun cpuMillisOrNull(raw: Long): Long? = raw.takeIf { it >= 0L }

    private inline fun <T> safely(read: () -> T?): T? = try { read() } catch (_: Exception) { null }
}
