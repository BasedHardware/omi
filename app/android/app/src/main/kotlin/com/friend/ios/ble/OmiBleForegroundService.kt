package com.friend.ios.ble

import com.friend.ios.BleDeviceDiagnostics
import com.friend.ios.BleDisconnectEvent
import com.friend.ios.BleService
import com.friend.ios.R

import com.friend.ios.batch.LimitlessBatchAudioWriter
import com.friend.ios.batch.OmiBackgroundAudioStreamer
import com.friend.ios.fgs.ForegroundStartContract
import com.friend.ios.limitless.LimitlessFlashDrainEngine

import android.annotation.SuppressLint
import android.app.*
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattService
import android.content.*
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.ConcurrentHashMap

/**
 * Single owner of the BLE connection lifecycle.
 * Dart tells this service "manage device X" / "unmanage device X".
 * The service handles: connect, bond (if needed), MTU, retry on disconnect,
 * and Bluetooth state changes.
 *
 * OmiBleManager is a pure GATT wrapper — it never decides when to connect or retry.
 */
@SuppressLint("MissingPermission")
class OmiBleForegroundService : Service() {

    companion object {
        private const val TAG = "OmiBle.FgService"
        private const val CHANNEL_ID = "omi_ble_channel"
        private const val NOTIFICATION_ID = 2001
        private const val NOTIFICATION_TITLE = "Omi"
        private const val MTU_REQUEST_DELAY_MS = 100L
        private const val MTU_SIZE = 512
        private const val STABILITY_TIMER_MS = 60_000L
        private const val RECONNECT_DELAY_MS = 3_000L
        private const val COMPANION_RATE_LIMIT_MS = 15_000L
        private const val PREFS_NAME = "ble_config"
        private const val PREFS_KEY = "managed_device"
        private const val PREFS_USER_DISCONNECTED = "user_disconnected"
        private const val DFU_SERVICE_UUID = "00001530-1212-efde-1523-785feabcd123"
        private const val PREFS_DIAGNOSTICS = "ble_diagnostics"
        private const val PREFS_SECURE_LINK = "ble_secure_link"
        private const val PREFS_SECURE_LINK_PENDANTS = "pendants"
        private const val SECURE_READ_TIMEOUT_MS = 10_000L
        private const val KEY_DISCONNECT_HISTORY = "disconnect_history"
        private const val KEY_RECONNECT_COUNT = "reconnect_count"
        private const val KEY_FAIL_TO_CONNECT_COUNT = "fail_to_connect_count"
        // Matches iOS: about one week at p90 fleet drop rates, bounding the synchronous rewrite.
        private const val MAX_DISCONNECT_HISTORY = 1024
        private const val DISCONNECT_RETENTION_MS = 7L * 24 * 3600 * 1000
        // 15-minute reads over the worst-case catch-up window: 4/hour * 24 * 8.
        // maybeEmit can roll up yesterday - 6, whose start is nearly eight days
        // old when the app runs late in the current day, so the ring must cover
        // the seven prior days plus the current partial day.
        private const val FIRMWARE_DIAGNOSTICS_LIMIT = 768
        // appendJsonRing prunes entries older than this before applying the cap,
        // so the firmware ring needs the same worst-case window as the cap; the
        // disconnect history keeps the plain seven-day retention.
        private const val FIRMWARE_DIAGNOSTICS_RETENTION_MS = 8L * 24 * 3600 * 1000
        private const val BATTERY_LEVEL_CHAR = "00002a19-0000-1000-8000-00805f9b34fb"
        private const val AUDIO_CHAR = "19b10001-e8f2-537e-4f6c-d104768a1214"

        @Volatile
        var instance: OmiBleForegroundService? = null
            private set

        @Volatile
        private var lastCompanionRequestTimestamp: Long = 0

        fun isActive(): Boolean = instance != null

        /** User opt-in (default off). When off, the service does not persist past app close —
         *  it stops on task removal and is not sticky, restoring the pre-#7483 behavior. Read from
         *  the Flutter pref written by SharedPreferencesUtil (`flutter.` prefix). */
        fun isBackgroundModeEnabled(context: Context): Boolean =
            context.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
                .getBoolean("flutter.backgroundModeEnabled", false)

        /** Batch (offline) capture opt-in. Like background mode, it keeps the BLE
         *  foreground service alive past app close so native can keep storing audio. */
        fun isBatchModeEnabled(context: Context): Boolean =
            context.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
                .let { it.getBoolean("flutter.batchModeEnabled", false) || it.getBoolean("flutter.onDeviceOverflowActive", false) }

        /** True when the service must persist past app close (sticky) — either for
         *  background streaming or batch capture. */
        fun isPersistentModeEnabled(context: Context): Boolean =
            isBackgroundModeEnabled(context) || isBatchModeEnabled(context)

        fun setUserDisconnected(context: Context, disconnected: Boolean) {
            context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit()
                .putBoolean(PREFS_USER_DISCONNECTED, disconnected).apply()
        }

        fun startService(context: Context, deviceAddress: String, requiresBond: Boolean = false, caller: String = "unknown") {
            val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            if (caller != "Dart" && prefs.getBoolean(PREFS_USER_DISCONNECTED, false)) return
            if (caller.startsWith("CompanionSvc") && !matchesManagedDevice(deviceAddress, prefs.getString(PREFS_KEY, null))) return
            if (caller.startsWith("CompanionSvc")) {
                val now = System.currentTimeMillis()
                if (now - lastCompanionRequestTimestamp < COMPANION_RATE_LIMIT_MS) {
                    Log.d(TAG, "startService($caller): rate-limited, skipping")
                    return
                }
                lastCompanionRequestTimestamp = now
            }

            val inst = instance
            if (inst != null && !inst.stopRequested) {
                // Service already running — any startService call is effectively a
                // "please (re)connect this device" signal. onConnectRequest either
                // re-emits ready (link already up) or forces a fresh attempt so a
                // stuck autoConnect=true passive scan doesn't silently swallow it.
                Log.d(TAG, "startService($caller): service running, routing connect request for $deviceAddress")
                inst.onConnectRequest(deviceAddress, requiresBond, caller)
                return
            }

            Log.d(TAG, "startService($caller): address=$deviceAddress, requiresBond=$requiresBond")
            val intent = Intent(context, OmiBleForegroundService::class.java).apply {
                putExtra("device_address", deviceAddress)
                putExtra("requires_bond", requiresBond)
                putExtra("caller", caller)
            }
            try {
                ContextCompat.startForegroundService(context, intent)
            } catch (e: Exception) {
                Log.e(TAG, "Failed to start foreground service", e)
            }
        }

        fun stopService(context: Context) {
            try {
                context.stopService(Intent(context, OmiBleForegroundService::class.java))
            } catch (e: Exception) {
                Log.e(TAG, "Failed to stop service", e)
            }
        }
    }

    private var stopRequested = false

    // ── Per-device state ──

    data class ManagedDevice(
        val address: String,
        var requiresBond: Boolean,
        var retryCount: Int = 0,
        var pairingLost: Boolean = false,
        var connectionStartTime: Long? = null,
        var currentGattHash: Int? = null,
        var currentAttemptDirect: Boolean = false,
        var hasEverConnected: Boolean = false,
        var pendingReconnect: Runnable? = null,
        var stabilityTimerRunnable: Runnable? = null,
        /** Reset to false on each connectGatt attempt; set true when the GATT
         *  callback reports CONNECTED. Used to distinguish fail-to-connect from
         *  an established link dropping. Independent of hasEverConnected which
         *  tracks the full device lifetime. */
        var currentAttemptEstablished: Boolean = false,
        /** GATT generation whose link security was classified (secured, or legacy firmware). */
        var classifiedGattHash: Int? = null,
        /** GATT generation whose security check is in flight; a replay joins it. */
        var securingGattHash: Int? = null,
        /** Set when pairing failed on this device: the disconnect reports it and no retry runs until Dart re-manages. */
        var pairingFailure: String? = null,
    ) {
        internal val reconnectDiagnostics = BleReconnectDiagnostics()
    }

    private val managedDevices = ConcurrentHashMap<String, ManagedDevice>()
    private val handler = Handler(Looper.getMainLooper())
    private val notificationGate = ForegroundNotificationGate()
    private val audioDayStart = LocalDayStart()
    private var isDestroying = false
    private var isBluetoothEnabled = true
    private val syncLock = Any()
    private val audioCounters = ConcurrentHashMap<String, BleAudioPacketCounter>()
    private val packetDays = ConcurrentHashMap<String, JSONArray>()
    private val pendingAudioRecovery = ConcurrentHashMap<String, Long>()
    private val healthSessions by lazy { DeviceHealthPersistence.sessions(this) }
    fun retireDeviceHealth() {
        pendingAudioRecovery.clear()
        packetDays.clear()
        for (addr in audioCounters.keys) audioCounters[addr] = BleAudioPacketCounter()
        for (managed in managedDevices.values) {
            managed.connectionStartTime = System.currentTimeMillis()
            managed.hasEverConnected = false
        }
        healthSessions.retire()
    }

    fun beginDeviceHealthSessions() {
        for ((addr, managed) in managedDevices) {
            if (managed.currentAttemptEstablished) {
                // Prove a session-start echo against the row start() is about to replace.
                discardUnmeasuredAudioOutage(addr)
                healthSessions.start(addr, System.currentTimeMillis(), DeviceHealthPersistence.build(this))
            }
        }
    }

    private val bleManager get() = OmiBleManager.instance
    private val backgroundAudioStreamer by lazy { OmiBackgroundAudioStreamer(applicationContext) }
    private val batchAudioWriter get() = bleManager.batchAudioWriter
    private val limitlessBatchWriter by lazy { LimitlessBatchAudioWriter(applicationContext) }
    private val limitlessDrainEngine by lazy { LimitlessFlashDrainEngine(applicationContext, limitlessBatchWriter) }

    // ── Connection listener — receives GATT events from OmiBleManager ──

    private val connectionListener = object : OmiBleManager.BleConnectionListener {

        override fun onGattConnected(address: String, gatt: BluetoothGatt) {
            val addr = address.uppercase()
            val managed = managedDevices[addr] ?: return

            Log.i(TAG, "onGattConnected: $addr")
            val diagnosticsPrefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
            managed.hasEverConnected = managed.hasEverConnected ||
                BleConnectionHistory.connectedBefore(diagnosticsPrefs, addr, DeviceHealthPersistence.enabled(this@OmiBleForegroundService))
            if (managed.hasEverConnected) {
                incrementReconnectionCount(addr)
            }
            backfillTimeToReconnect(addr, managed)
            managed.retryCount = 0
            managed.hasEverConnected = true
            if (DeviceHealthPersistence.enabled(this@OmiBleForegroundService)) {
                BleConnectionHistory.connected(diagnosticsPrefs, addr)
            }
            managed.currentAttemptEstablished = true
            managed.pendingReconnect?.let { handler.removeCallbacks(it) }
            managed.pendingReconnect = null
            managed.connectionStartTime = System.currentTimeMillis()
            discardUnmeasuredAudioOutage(addr)
            healthSessions.start(addr, managed.connectionStartTime!!, DeviceHealthPersistence.build(this@OmiBleForegroundService))
            bleManager.lastRssi.remove(addr)
            bleManager.rssiHistory.remove(addr)
            // The charging flag comes only from firmware diagnostics reads, and
            // the state may have changed while disconnected. Clear it so new
            // battery points stay unknown (counted conservatively as drain by
            // the rollup) until the next read re-stamps the actual state; a
            // retained stale charging=true would exclude real drain intervals
            // and the backfill cannot correct an explicit flag.
            bleManager.chargingState.remove(addr)
            audioCounters[addr] = BleAudioPacketCounter()
            getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE).let { prefs ->
                val key = "counters_since_$addr"
                if (!prefs.contains(key)) prefs.edit().putLong(key, managed.connectionStartTime ?: 0L).apply()
            }
            logBle(addr, "connected", "")
            managed.currentGattHash = gatt.hashCode()

            startStabilityTimer(addr)
            bleManager.startRssiKeepAlive(addr)
            updateNotification("Connected to Omi")
        }

        override fun onGattDisconnected(address: String, gattHash: Int, status: Int) {
            val addr = address.uppercase()
            // Consume before any early return: non-null means this disconnect is a
            // discovery-failure retirement and its retry takes the bounded backoff.
            val discoveryBackoffMs = bleManager.discoveryReconnectPolicy.consumeRetirementBackoffMs(addr)
            Log.i(TAG, "onGattDisconnected: $addr (status=$status)")
            handleDisconnection(addr, gattHash, status, discoveryBackoffMs)
        }

        override fun onGattServicesDiscovered(address: String, gatt: BluetoothGatt, services: List<BleService>) {
            val addr = address.uppercase()
            val managed = managedDevices[addr] ?: return

            Log.i(TAG, "onGattServicesDiscovered: $addr (${services.size} services)")

            if (services.isEmpty()) {
                Log.w(TAG, "No services discovered for $addr")
            }
            val readDiagnostics = { readFirmwareDiagnosticsIfDue(addr) }
            managed.classifiedGattHash = null
            managed.securingGattHash = null

            when {
                managed.requiresBond -> bleManager.requestBond(addr) { result ->
                    if (bleManager.connectedGatts[addr] !== gatt) return@requestBond
                    val bonded = result.getOrDefault(false)
                    Log.i(TAG, "Bond result for $addr: $bonded")
                    if (bonded) {
                        managed.retryCount = 0
                        managed.requiresBond = false
                    }
                    requestMtuThenNotifyReady(addr, gatt, services, readDiagnostics)
                }
                hasOmiFeatures(services) -> secureOmiLink(addr, gatt, services, readDiagnostics)
                else -> requestMtuThenNotifyReady(addr, gatt, services, readDiagnostics)
            }
        }
    }

    // ── Post-discovery pipeline ──

    private fun hasOmiFeatures(services: List<BleService>): Boolean = services.any { service ->
        service.uuid.equals(SecureLinkPolicy.FEATURES_SERVICE, ignoreCase = true) &&
            service.characteristicUuids.any { it.equals(SecureLinkPolicy.FEATURES_CHAR, ignoreCase = true) }
    }

    private fun isCurrentLink(addr: String, gatt: BluetoothGatt): Boolean =
        managedDevices.containsKey(addr) && bleManager.connectedGatts[addr] === gatt

    private fun isSecureLinkPendant(addr: String): Boolean =
        getSharedPreferences(PREFS_SECURE_LINK, MODE_PRIVATE).getStringSet(PREFS_SECURE_LINK_PENDANTS, emptySet())
            ?.contains(addr) == true

    private fun rememberSecureLinkPendant(addr: String) {
        val prefs = getSharedPreferences(PREFS_SECURE_LINK, MODE_PRIVATE)
        val pendants = prefs.getStringSet(PREFS_SECURE_LINK_PENDANTS, emptySet()).orEmpty().toMutableSet()
        if (pendants.add(addr)) prefs.edit().putStringSet(PREFS_SECURE_LINK_PENDANTS, pendants).apply()
    }

    /**
     * Omi firmware with the encrypted-link feature (SecureLinkPolicy.kt) is
     * reported ready, and gets its background audio subscription, only after
     * this GATT generation is bonded and a protected read succeeded on it.
     * Older firmware is reported ready as before. A features read that fails
     * is not taken as legacy: the link reconnects instead.
     */
    private fun secureOmiLink(addr: String, gatt: BluetoothGatt, services: List<BleService>, afterReady: () -> Unit) {
        managedDevices[addr]?.securingGattHash = gatt.hashCode()
        bleManager.readCharacteristicWithin(
            addr, SecureLinkPolicy.FEATURES_SERVICE, SecureLinkPolicy.FEATURES_CHAR, SECURE_READ_TIMEOUT_MS,
        ) { result ->
            if (!isCurrentLink(addr, gatt)) return@readCharacteristicWithin
            val features = result.getOrNull()?.let { SecureLinkPolicy.featuresFrom(it) }
            val secure = when {
                features != null -> features and SecureLinkPolicy.ENCRYPTED_LINK_FEATURE != 0
                isSecureLinkPendant(addr) -> true
                else -> null
            }
            when (secure) {
                null -> failSecureLink(addr, null, "features_unreadable")
                false -> {
                    managedDevices[addr]?.let { it.classifiedGattHash = gatt.hashCode(); it.securingGattHash = null }
                    requestMtuThenNotifyReady(addr, gatt, services, afterReady)
                }
                true -> {
                    rememberSecureLinkPendant(addr)
                    bleManager.secureBond(addr) { outcome ->
                        if (!isCurrentLink(addr, gatt)) return@secureBond
                        if (outcome != BondOutcome.BONDED) {
                            failSecureLink(addr, SecureLinkPolicy.pairingFailureReason(outcome), "bond_${outcome.name.lowercase()}")
                            return@secureBond
                        }
                        verifySecureLink(addr, gatt, services, afterReady)
                    }
                }
            }
        }
    }

    /** A bond on the phone is not proof: read an encrypted characteristic on this link. */
    private fun verifySecureLink(
        addr: String,
        gatt: BluetoothGatt,
        services: List<BleService>,
        afterReady: () -> Unit,
        attempt: Int = 0,
    ) {
        bleManager.readCharacteristicWithin(
            addr, SecureLinkPolicy.PROBE_SERVICE, SecureLinkPolicy.PROBE_CHAR, SECURE_READ_TIMEOUT_MS,
        ) { probe ->
            if (!isCurrentLink(addr, gatt)) return@readCharacteristicWithin
            val liveBondState = gatt.device.bondState
            val error = probe.exceptionOrNull()?.message
            when (SecureLinkPolicy.decideProbeOutcome(error, attempt, liveBondState)) {
                ProbeDecision.ADMIT -> {
                    managedDevices[addr]?.let { it.classifiedGattHash = gatt.hashCode(); it.securingGattHash = null; it.retryCount = 0 }
                    requestMtuThenNotifyReady(addr, gatt, services, afterReady)
                }
                ProbeDecision.RETRY -> {
                    val delayMs = SecureLinkPolicy.PROBE_RETRY_DELAYS_MS.getOrElse(attempt) {
                        SecureLinkPolicy.PROBE_RETRY_DELAYS_MS.last()
                    }
                    Log.w(TAG, "Secure link probe retry ${attempt + 1}/${SecureLinkPolicy.PROBE_MAX_ATTEMPTS} for $addr (bond=$liveBondState, err=$error)")
                    handler.postDelayed({
                        if (!isCurrentLink(addr, gatt)) return@postDelayed
                        verifySecureLink(addr, gatt, services, afterReady, attempt + 1)
                    }, delayMs)
                }
                ProbeDecision.FAIL_PAIRING_LOST -> failSecureLink(addr, "pairing_lost", "probe_rejected")
                ProbeDecision.FAIL_ORDINARY -> failSecureLink(addr, null, "probe_failed")
            }
        }
    }

    /** [reason] null is an ordinary failure: the link reconnects and pairing is retried. */
    private fun failSecureLink(addr: String, reason: String?, detail: String) {
        Log.w(TAG, "Secure link not established for $addr: $detail")
        logBle(addr, "secure_link_failed", detail)
        managedDevices[addr]?.let { it.pairingFailure = reason; it.securingGattHash = null }
        bleManager.disconnectGatt(addr)
    }

    private fun readFirmwareDiagnosticsIfDue(address: String) {
        val epoch = DeviceHealthPersistence.epoch(this)
        bleManager.readFirmwareDiagnosticsIfDue(address, { outcome, skipReason ->
            synchronized(DeviceHealthPersistence) {
                if (DeviceHealthPersistence.enabled(this) && epoch == DeviceHealthPersistence.epoch(this)) {
                    val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
                    val key = "firmware_read_${address.uppercase()}"
                    val previous = runCatching { JSONObject(prefs.getString(key, "{}")) }.getOrElse { JSONObject() }
                    val now = System.currentTimeMillis()
                    val status = firmwareReadDiagnosticStatus(previous, outcome, skipReason, now)
                    prefs.edit().putString(key, status.toString()).apply()
                }
            }
        }) { result ->
            if (!DeviceHealthPersistence.enabled(this) || epoch != DeviceHealthPersistence.epoch(this)) return@readFirmwareDiagnosticsIfDue
            try {
                result.getOrNull()?.let { value ->
                    val parsed = FirmwareDiagnosticsParser.parse(value, System.currentTimeMillis())
                    val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
                    val key = "firmware_read_${address.uppercase()}"
                    val status = JSONObject(prefs.getString(key, "{}"))
                        .put("parse_outcome", if (parsed == null) "invalid" else "succeeded")
                        .put("last_parse_outcome", if (parsed == null) "invalid" else "succeeded")
                    prefs.edit().putString(key, status.toString()).apply()
                    parsed?.let {
                        if (!parsed.isNull("charging")) bleManager.recordChargingState(address, parsed.getBoolean("charging"))
                        parsed.put("identity_epoch", DeviceHealthPersistence.epoch(this)).put("app_build", DeviceHealthPersistence.build(this))
                        parsed.put("firmware", getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE).getString("observed_firmware_${address.uppercase()}", null) ?: JSONObject.NULL)
                        appendJsonRing("firmware_$address", parsed, FIRMWARE_DIAGNOSTICS_LIMIT, FIRMWARE_DIAGNOSTICS_RETENTION_MS)
                        logBle(address, "firmware_diagnostics_read", "v${parsed.optInt("version")}")
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "Could not record firmware diagnostics: ${e.message}")
            }
        }
    }

    private fun requestMtuThenNotifyReady(
        addr: String,
        gatt: BluetoothGatt,
        services: List<BleService>,
        afterReady: () -> Unit,
    ) {
        handler.postDelayed({
            if (bleManager.connectedGatts[addr] !== gatt) return@postDelayed
            bleManager.requestMtu(gatt, MTU_SIZE) {
                if (fireDeviceReady(addr, gatt, services)) afterReady()
            }
        }, MTU_REQUEST_DELAY_MS)
    }

    /**
     * Reports [gatt] ready, and starts background audio on it, only while it is
     * the current link and, for an Omi with the features characteristic, the link
     * whose security was classified.
     */
    private fun fireDeviceReady(addr: String, gatt: BluetoothGatt, services: List<BleService>): Boolean {
        if (bleManager.connectedGatts[addr] !== gatt || bleManager.connectionListener !== connectionListener) return false
        val managed = managedDevices[addr]
        val gated = managed != null && !managed.requiresBond && hasOmiFeatures(services)
        if (gated && managed?.classifiedGattHash != gatt.hashCode()) {
            Log.w(TAG, "Ready for $addr dropped: the link is not secured")
            logBle(addr, "ready_dropped", "unsecured")
            return false
        }

        ensureBackgroundAudioSubscription(addr, services)
        reportSavedReconnect(addr, "connected")
        limitlessDrainEngine.onDeviceReady(addr)
        if (OmiBleManager.isFlutterAlive) {
            bleManager.mainHandler.post {
                if (bleManager.connectedGatts[addr] === gatt) {
                    bleManager.flutterApi?.onDeviceReady(addr, services) {}
                }
            }
        }
        return true
    }

    private fun ensureBackgroundAudioSubscription(address: String, services: List<BleService>) {
        // Subscribe for background streaming OR batch capture (whichever is configured)
        // so native keeps receiving audio after the Flutter engine is gone. Never deferred
        // to Dart: enabling notifications is idempotent, and waiting on an engine that is
        // gone left the characteristic subscribed by nobody (issue #10847).
        val target = backgroundAudioStreamer.configuredAudioTargetFor(address)
            ?: batchAudioWriter.configuredAudioTargetFor(address)
            ?: return
        val hasTarget = services.any { service ->
            service.uuid.equals(target.first, ignoreCase = true) &&
                service.characteristicUuids.any { it.equals(target.second, ignoreCase = true) }
        }
        if (!hasTarget) return

        Log.i(TAG, "Ensuring BLE audio subscription for background transcription on $address")
        bleManager.subscribeCharacteristic(address, target.first, target.second)
    }

    private fun mapGattServices(services: List<BluetoothGattService>): List<BleService> =
        services.map { service ->
            BleService(
                uuid = service.uuid.toString().lowercase(),
                characteristicUuids = service.characteristics?.map { it.uuid.toString().lowercase() } ?: emptyList()
            )
        }

    private fun notifyReadyForConnectedGatt(address: String): Boolean {
        val addr = address.uppercase()
        val gatt = bleManager.connectedGatts[addr] ?: return false
        val services = gatt.services

        if (!services.isNullOrEmpty()) {
            val mapped = mapGattServices(services)
            val managed = managedDevices[addr]
            // A replayed ready is held to the same rule as a fresh one.
            if (managed != null && !managed.requiresBond && hasOmiFeatures(mapped) &&
                managed.classifiedGattHash != gatt.hashCode()
            ) {
                if (managed.securingGattHash == gatt.hashCode()) {
                    // The in-flight check reports ready for this link when it finishes.
                    Log.i(TAG, "notifyReadyForConnectedGatt: $addr already being secured")
                    return true
                }
                Log.i(TAG, "notifyReadyForConnectedGatt: securing $addr before ready")
                secureOmiLink(addr, gatt, mapped) { readFirmwareDiagnosticsIfDue(addr) }
                return true
            }
            Log.i(TAG, "notifyReadyForConnectedGatt: re-emitting ready for $addr (${services.size} services)")
            return fireDeviceReady(addr, gatt, mapped)
        }

        Log.i(TAG, "notifyReadyForConnectedGatt: rediscovering services for already-connected $addr")
        bleManager.discoverServices(gatt)
        return true
    }

    // ── Managed device lifecycle ──

    private fun prepareManagedDevice(addr: String, requiresBond: Boolean): Boolean {
        getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit()
            .putString(PREFS_KEY, "$addr|$requiresBond")
            .putBoolean(PREFS_USER_DISCONNECTED, false)
            .apply()

        if (isBluetoothEnabled) return true
        val managed = managedDevices.getOrPut(addr) { ManagedDevice(addr, requiresBond) }
        if (requiresBond) managed.requiresBond = true
        updateNotification("Bluetooth is off")
        return false
    }

    private fun manageDevice(address: String, requiresBond: Boolean) {
        val addr = address.uppercase()
        Log.i(TAG, "manageDevice: $addr (requiresBond=$requiresBond)")
        if (bleManager.savedReconnect.isBlocked(addr)) return
        managedDevices[addr]?.pairingFailure = null
        if (!prepareManagedDevice(addr, requiresBond)) return

        if (bleManager.isPeripheralConnected(addr)) {
            adoptConnectedDevice(addr, requiresBond)
            return
        }

        forceReconnect(addr, requiresBond, "manageDevice")
    }

    fun unmanageDevice(address: String) {
        val addr = address.uppercase()
        val managed = managedDevices[addr] ?: return
        persistDisconnectEvent(addr, 0, isManual = true, eventType = "disconnect")
        managedDevices.remove(addr)

        Log.i(TAG, "unmanageDevice: $addr")

        managed.pendingReconnect?.let { handler.removeCallbacks(it) }
        managed.stabilityTimerRunnable?.let { handler.removeCallbacks(it) }

        bleManager.disconnectGatt(addr)
        bleManager.closeGatt(addr)

        getSharedPreferences(PREFS_NAME, MODE_PRIVATE).edit()
            .putBoolean(PREFS_USER_DISCONNECTED, true)
            .apply()

        bleManager.mainHandler.post {
            bleManager.flutterApi?.onPeripheralDisconnected(addr, "unmanaged") {}
        }

        stopRequested = true
        stopSelf()
    }

    // ── Connection ──

    private fun connectToDevice(address: String, source: String) {
        synchronized(syncLock) {
            val addr = address.uppercase()
            val managed = managedDevices[addr] ?: return
            if ((managed.pairingLost && bleManager.savedReconnect.isEnabled(addr)) || bleManager.savedReconnect.isBlocked(addr)) return
            if (managed.pairingFailure != null) return
            if (!isBluetoothEnabled || bleManager.isPeripheralConnected(addr)) return

            val current = bleManager.connectedGatts[addr]
            if (current != null) {
                // A duplicate request must not interrupt Android's pending direct connect.
                // A passive autoConnect scan, however, can wait indefinitely.
                if (managed.currentAttemptDirect && !managed.currentAttemptEstablished &&
                    managed.currentGattHash == current.hashCode()) return
                bleManager.closeGatt(addr)
                managed.currentGattHash = null
            }

            val autoConnect = source != "manageDevice" && source != "Dart"

            if (source != "manageDevice") reportSavedReconnect(addr, "attempted")
            Log.i(TAG, "connectToDevice($source): $addr (autoConnect=$autoConnect)")
            val gatt = try {
                bleManager.connectGatt(addr, autoConnect = autoConnect)
            } catch (e: SecurityException) {
                Log.e(TAG, "connectToDevice($source): BLUETOOTH_CONNECT permission denied for $addr")
                bleManager.mainHandler.post {
                    bleManager.flutterApi?.onPeripheralDisconnected(addr, "permission_denied") {}
                }
                return
            }
            if (gatt == null) {
                Log.e(TAG, "connectToDevice($source): connectGatt returned null for $addr")
                reportSavedReconnect(addr, "failed:no_gatt")
                bleManager.mainHandler.post {
                    bleManager.flutterApi?.onPeripheralDisconnected(addr, "connect_gatt_unavailable") {}
                }
                if (!isDestroying && isBluetoothEnabled) scheduleReconnect(addr, managed, RECONNECT_DELAY_MS)
                return
            }

            managed.currentGattHash = gatt.hashCode()
            managed.currentAttemptDirect = !autoConnect
            managed.connectionStartTime = System.currentTimeMillis()
            managed.currentAttemptEstablished = false
            updateNotification("Connecting to Omi...")
        }
    }

    private fun triggerReconnection(address: String, source: String) {
        val addr = address.uppercase()
        val managed = managedDevices[addr] ?: return

        managed.pendingReconnect?.let { handler.removeCallbacks(it) }
        managed.pendingReconnect = null
        managed.retryCount = 0
        connectToDevice(addr, source)
    }

    /**
     * Every "please connect this device" request that arrives while the service is already
     * running: Dart's manageDevice on app start, a CompanionDeviceManager EVENT_BLE_APPEARED,
     * or a user-initiated reconnect. Background Mode keeps the link alive past the Flutter
     * engine, so an already-connected request must re-emit ready — onDeviceReady is Dart's
     * only "connected" signal — instead of being swallowed (issue #10847).
     */
    fun onConnectRequest(address: String, requiresBond: Boolean, source: String) {
        val addr = address.uppercase()
        if (bleManager.savedReconnect.isBlocked(addr)) return
        // Dart asks for a device whose pairing failed only once the user acted on the guidance.
        if (source == "Dart") managedDevices[addr]?.pairingFailure = null
        if (source == "Dart" && bleManager.savedReconnect.isEnabled(addr)) {
            if (!prepareManagedDevice(addr, requiresBond)) return
        }
        if (source != "Dart" && bleManager.cccdReconnectPolicy.isExhausted(addr)) {
            reportCccdRecovery(addr, "restored", exhausted = true)
            return
        }
        when (routeConnectRequest(serviceRunning = true, peripheralConnected = bleManager.isPeripheralConnected(addr))) {
            ConnectRequestAction.ResyncReady -> {
                Log.i(TAG, "onConnectRequest($source): $addr already connected, re-emitting ready")
                adoptConnectedDevice(addr, requiresBond)
            }
            else -> forceReconnect(addr, requiresBond, source)
        }
    }

    /**
     * Take ownership of a link that is already up and re-emit device-ready so Dart
     * adopts it. Leave preferences alone here so a CompanionDeviceManager appear
     * event cannot resurrect a device the user explicitly disconnected.
     */
    private fun adoptConnectedDevice(address: String, requiresBond: Boolean) {
        val addr = address.uppercase()
        val managed = managedDevices.getOrPut(addr) { ManagedDevice(address = addr, requiresBond = requiresBond) }
        if (requiresBond && !managed.requiresBond) managed.requiresBond = true
        managed.retryCount = 0
        managed.currentGattHash = bleManager.connectedGatts[addr]?.hashCode()
        managed.hasEverConnected = true
        managed.currentAttemptEstablished = true
        discardUnmeasuredAudioOutage(addr)
        healthSessions.start(addr, System.currentTimeMillis(), DeviceHealthPersistence.build(this))
        updateNotification("Connected to Omi")
        notifyReadyForConnectedGatt(addr)
    }

    /**
     * Supersede a scheduled retry. connectToDevice checks the live attempt
     * under the same lock before replacing a passive GATT.
     */
    private fun forceReconnect(address: String, requiresBond: Boolean, source: String) {
        val addr = address.uppercase()

        synchronized(syncLock) {
            val managed = managedDevices.getOrPut(addr) { ManagedDevice(addr, requiresBond) }
            if (managed.pairingLost && bleManager.savedReconnect.isEnabled(addr)) return
            if (requiresBond) managed.requiresBond = true
            triggerReconnection(addr, source)
        }
    }

    // ── Disconnect handling + retry ──

    private fun handleDisconnection(address: String, gattHash: Int, status: Int, discoveryBackoffMs: Long? = null) {
        synchronized(syncLock) {
            val addr = address.uppercase()
            val managed = managedDevices[addr] ?: return

            // Reject stale disconnect callbacks from old GATT objects
            if (managed.currentGattHash != null && managed.currentGattHash != gattHash) {
                Log.w(TAG, "Stale disconnect for $addr, ignoring")
                return
            }

            managed.pendingReconnect?.let { handler.removeCallbacks(it) }
            managed.pendingReconnect = null
            managed.stabilityTimerRunnable?.let { handler.removeCallbacks(it) }
            managed.stabilityTimerRunnable = null

            val duration = managed.connectionStartTime?.let { System.currentTimeMillis() - it } ?: 0
            if (duration >= STABILITY_TIMER_MS) {
                managed.retryCount = 0
            }

            // Persist the outage and session counters before local GATT teardown.
            val userDisconnected = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
                .getBoolean(PREFS_USER_DISCONNECTED, false)
            if (!userDisconnected) {
                val eventType = if (managed.currentAttemptEstablished) "disconnect" else "fail_to_connect"
                persistDisconnectEvent(addr, status, isManual = false, eventType = eventType)
                if (eventType == "fail_to_connect") incrementFailToConnectCount(addr)
            }

            bleManager.disconnectGatt(addr)
            bleManager.closeGatt(addr)
            managed.currentGattHash = null
        }

        // Finalize the in-progress batch recording so it's saved + ingestable right away
        // (a plain BLE disconnect never delivers another packet to trigger the gap finalize).
        batchAudioWriter.stop("ble_disconnected")
        limitlessDrainEngine.onDeviceDisconnected(address)

        val addr = address.uppercase()

        val cccdTimeout = status == OmiBleManager.CCCD_TIMEOUT_STATUS
        val retrying = handleRetryLogic(addr, status, discoveryBackoffMs)
        val userDisconnected = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
            .getBoolean(PREFS_USER_DISCONNECTED, false)
        val pairingFailure = managedDevices[addr]?.pairingFailure
        val error = pairingFailure?.takeUnless { userDisconnected }
            ?: BleDisconnectReason.connectionErrorFromStatus(status, retrying, isManual = userDisconnected)


        val managed = managedDevices[addr]
        if (managed != null && !managed.hasEverConnected && status != -1) {
            Log.w(TAG, "Device $addr disconnected before ever connecting (status=$status)")
        }


        bleManager.mainHandler.post {
            if (cccdTimeout) reportCccdRecovery(addr, gattHash.toString(), exhausted = !retrying)
            bleManager.flutterApi?.onPeripheralDisconnected(addr, error) {}
        }

        // #3328: only claim "Reconnecting..." when a retry is actually scheduled.
        // Pairing-lost (137), BT off, teardown, or status -1 never retry — an
        // honest "Disconnected" is better than a stuck reconnect nag.
        if (retrying) {
            updateNotification("Reconnecting...")
        } else if (!isDestroying) {
            updateNotification("Disconnected")
        }
    }

    private fun reportSavedReconnect(address: String, result: String) {
        val event = bleManager.savedReconnect.event(address, result, System.currentTimeMillis()) ?: return
        Log.i(TAG, "saved_pendant_reconnect attempt=${event.first} result=$result disconnected_ms=${event.third}")
        bleManager.mainHandler.post {
            bleManager.flutterApi?.onSavedReconnect(address, event.first, event.second, event.third) {}
        }
    }

    private fun handleRetryLogic(address: String, status: Int, discoveryBackoffMs: Long? = null): Boolean {
        val addr = address.uppercase()
        val managed = managedDevices[addr] ?: return false

        if (managed.pairingFailure != null) {
            reportSavedReconnect(addr, "failed:pairing_lost")
            return false
        }
        if (status == 137) managed.pairingLost = true
        reportSavedReconnect(addr, if (status == 137) "failed:pairing_lost" else "failed:gatt")
        if (isDestroying || (managed.pairingLost && bleManager.savedReconnect.isEnabled(addr)) || status == -1 || status == 137 || !isBluetoothEnabled) return false

        // A discovery-failure retirement backs off exponentially instead of retrying at
        // the fixed interval forever (PR #23882); it never spends the CCCD budget, and
        // the original status still drives diagnostics above.
        val delayMs = discoveryBackoffMs
            ?: bleManager.cccdReconnectPolicy.reconnectDelay(
                addr, status == OmiBleManager.CCCD_TIMEOUT_STATUS, RECONNECT_DELAY_MS,
            ) ?: return false
        scheduleReconnect(addr, managed, delayMs)
        return true
    }

    private fun scheduleReconnect(addr: String, managed: ManagedDevice, delayMs: Long) {
        managed.pendingReconnect?.let { handler.removeCallbacks(it) }
        managed.retryCount++
        Log.i(TAG, "Retry #${managed.retryCount} for $addr in ${delayMs}ms")

        val runnable = Runnable {
            managed.pendingReconnect = null
            connectToDevice(addr, "retry_${managed.retryCount}")
        }
        managed.pendingReconnect = runnable
        handler.postDelayed(runnable, delayMs)
    }

    private fun reportCccdRecovery(address: String, generation: String, exhausted: Boolean) {
        val snapshot = JSONObject()
            .put("phase", if (exhausted) "actionRequired" else "recovering")
            .put("generation", generation)
            .put("reason", "cccd_timeout_recovery")
            .put("valid_until_ms", 0)
            .put("subscription_confirmed", false)
            .put("unverified_since_ms", System.currentTimeMillis())
            .put("recovery_outcome", if (exhausted) "failed" else "none")
            .put("recovery_spent", exhausted)
            .put("reconnect_spent", exhausted)
        bleManager.flutterApi?.onCaptureHealth(address, snapshot.toString()) {}
    }

    // ── Stability timer ──

    private fun startStabilityTimer(address: String) {
        val addr = address.uppercase()
        val managed = managedDevices[addr] ?: return

        managed.stabilityTimerRunnable?.let { handler.removeCallbacks(it) }
        val runnable = Runnable {
            managed.retryCount = 0
        }
        managed.stabilityTimerRunnable = runnable
        handler.postDelayed(runnable, STABILITY_TIMER_MS)
    }

    // ── Bond state receiver ──

    private val bondStateReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != BluetoothDevice.ACTION_BOND_STATE_CHANGED) return
            val device = intent.getParcelableExtra<BluetoothDevice>(BluetoothDevice.EXTRA_DEVICE) ?: return
            val bondState = intent.getIntExtra(BluetoothDevice.EXTRA_BOND_STATE, BluetoothDevice.BOND_NONE)
            val address = device.address.uppercase()

            val managed = managedDevices[address] ?: return

            val liveState = bleManager.connectedGatts[address]?.device?.bondState ?: device.bondState
            when (bondState) {
                BluetoothDevice.BOND_BONDED -> {
                    if (liveState != BluetoothDevice.BOND_BONDED) return
                    Log.i(TAG, "Bond completed for $address")
                    managed.retryCount = 0
                }
                BluetoothDevice.BOND_NONE -> {
                    if (liveState != BluetoothDevice.BOND_NONE) return
                    Log.w(TAG, "Bond removed/failed for $address")
                }
            }
        }
    }

    // ── Bluetooth state receiver ──

    private val bluetoothReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != BluetoothAdapter.ACTION_STATE_CHANGED) return
            val state = intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, BluetoothAdapter.ERROR)

            when (state) {
                BluetoothAdapter.STATE_TURNING_OFF -> {
                    lifecycle("bluetooth_off")
                    Log.i(TAG, "Bluetooth turning off, cleaning up GATT")
                    isBluetoothEnabled = false
                    for ((addr, managed) in managedDevices) {
                        managed.pendingReconnect?.let { handler.removeCallbacks(it) }
                        managed.pendingReconnect = null
                        managed.stabilityTimerRunnable?.let { handler.removeCallbacks(it) }
                        managed.stabilityTimerRunnable = null
                        bleManager.stopRssiKeepAlive()
                        bleManager.closeGatt(addr)
                        managed.currentGattHash = null
                        bleManager.mainHandler.post {
                            bleManager.flutterApi?.onPeripheralDisconnected(addr, "bluetooth_off") {}
                        }
                    }
                }
                BluetoothAdapter.STATE_OFF -> {
                    isBluetoothEnabled = false
                    for ((addr, managed) in managedDevices) {
                        if (managed.currentGattHash != null) {
                            bleManager.closeGatt(addr)
                            managed.currentGattHash = null
                        }
                    }
                    updateNotification("Bluetooth is off")
                }
                BluetoothAdapter.STATE_TURNING_ON -> {
                    isBluetoothEnabled = false
                }
                BluetoothAdapter.STATE_ON -> {
                    lifecycle("bluetooth_on")
                    Log.i(TAG, "Bluetooth on, reconnecting in 2s")
                    isBluetoothEnabled = true
                    updateNotification("Reconnecting...")
                    handler.postDelayed({
                        for ((addr, _) in managedDevices) {
                            triggerReconnection(addr, "bluetoothOn")
                        }
                    }, 2000)
                }
            }
        }
    }

    private val powerReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val power = getSystemService(POWER_SERVICE) as PowerManager
            lifecycle(if (power.isPowerSaveMode) "low_power_on" else "low_power_off")
        }
    }

    fun recordPermissionStates() {
        val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
        val states = mapOf(
            "mic" to checkSelfPermission(android.Manifest.permission.RECORD_AUDIO),
            "bluetooth" to checkSelfPermission(
                if (Build.VERSION.SDK_INT >= 31) android.Manifest.permission.BLUETOOTH_CONNECT
                else android.Manifest.permission.BLUETOOTH
            )
        )
        for ((name, value) in states) {
            val key = "permission_$name"
            if (prefs.getInt(key, -99) != value) {
                prefs.edit().putInt(key, value).apply()
                lifecycle("${name}_permission_$value")
            }
        }
    }

    // ── Service lifecycle ──

    override fun onCreate() {
        super.onCreate()
        instance = this
        lifecycle("service_start")
        recordPermissionStates()
        // Transition guard: old builds used START_STICKY, so Android may re-deliver
        // a pending intent after process death before MainActivity initializes OmiBleManager.
        if (!OmiBleManager.isInitialized) OmiBleManager.initialize(application)
        createNotificationChannel()
        registerReceiver(
            bluetoothReceiver,
            IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED),
            RECEIVER_NOT_EXPORTED
        )
        registerReceiver(
            bondStateReceiver,
            IntentFilter(BluetoothDevice.ACTION_BOND_STATE_CHANGED),
            RECEIVER_NOT_EXPORTED
        )
        registerReceiver(powerReceiver, IntentFilter(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED), RECEIVER_NOT_EXPORTED)
        bleManager.connectionListener = connectionListener
        bleManager.characteristicValueListener = object : OmiBleManager.CharacteristicValueListener {
            override fun onCharacteristicValue(
                address: String,
                serviceUuid: String,
                characteristicUuid: String,
                value: ByteArray
            ): Boolean {
                if (characteristicUuid.equals(AUDIO_CHAR, ignoreCase = true)) recordAudioPacket(address, value)
                if (characteristicUuid.equals(BATTERY_LEVEL_CHAR, ignoreCase = true) && value.isNotEmpty()) {
                    readFirmwareDiagnosticsIfDue(address)
                }
                // Batch mode and background streaming are mutually exclusive (gated by
                // their respective prefs); calling all sinks is safe — each self-gates.
                if (batchAudioWriter.handleCharacteristic(address, serviceUuid, characteristicUuid, value)) return true
                backgroundAudioStreamer.handleCharacteristic(address, serviceUuid, characteristicUuid, value)
                limitlessDrainEngine.handleCharacteristic(address, serviceUuid, characteristicUuid, value)
                return false
            }
        }
        Log.d(TAG, "Service created")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // On Android 12+ startForeground() throws ForegroundServiceStartNotAllowedException when the
        // service is (re)started while the app is in the background — e.g. START_STICKY redelivery after
        // a process kill with the screen locked, or a CompanionDeviceService callback. On Android 14+
        // the startForegroundService timeout is cleared only when some startForeground returns, so a
        // refused connectedDevice start is preceded (and, if needed, followed) by shortService.
        val connectingText = "Connecting to Omi..."
        val notification by lazy { buildNotification(connectingText) }
        val start = BleForegroundStart.promote(
            sdkInt = Build.VERSION.SDK_INT,
            startForeground = { type ->
                if (type == null) startForeground(NOTIFICATION_ID, notification)
                else startForeground(NOTIFICATION_ID, notification, type)
            },
            onRejected = { step, e -> Log.e(TAG, "startForeground($step) rejected", e) },
        )
        if (start != BleForegroundStart.Result.NOT_FOREGROUND) {
            notificationGate.shouldPost(NOTIFICATION_TITLE, connectingText)
        }
        when (start) {
            BleForegroundStart.Result.CONNECTED_DEVICE -> Unit
            BleForegroundStart.Result.STOP_AFTER_FOREGROUND -> {
                Log.e(TAG, "connectedDevice foreground refused; stopping after a returned startForeground")
                // startId form: a newer queued startForegroundService keeps its own promotion.
                stopSelfResult(startId)
                return START_NOT_STICKY
            }
            BleForegroundStart.Result.NOT_FOREGROUND -> {
                // stopSelf() before any startForeground has returned trips
                // ForegroundServiceDidNotStartInTimeException on Android 14+.
                Log.e(TAG, "No startForeground returned; not stopping without a foreground promotion")
                return START_NOT_STICKY
            }
        }

        val caller = intent?.getStringExtra("caller")
        val prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE)
        val requested = intent?.getStringExtra("device_address")
        if ((caller != "Dart" && prefs.getBoolean(PREFS_USER_DISCONNECTED, false)) ||
            (caller?.startsWith("CompanionSvc") == true && requested != null &&
                !matchesManagedDevice(requested, prefs.getString(PREFS_KEY, null)))) {
            stopSelf()
            return START_NOT_STICKY
        }

        val backgroundMode = isBackgroundModeEnabled(this)
        val persistentMode = isPersistentModeEnabled(this)
        val address = intent?.getStringExtra("device_address")
        val requiresBond = intent?.getBooleanExtra("requires_bond", false) ?: false

        if (address != null) {
            if (intent?.getStringExtra("caller") != "Dart" && bleManager.cccdReconnectPolicy.isExhausted(address)) {
                managedDevices[address.uppercase()] = ManagedDevice(address.uppercase(), requiresBond)
                reportCccdRecovery(address, "restored", exhausted = true)
                updateNotification("Disconnected")
            } else {
                manageDevice(address, requiresBond)
            }
        } else if (persistentMode) {
            // Restart after process death (sticky): restore the device we were managing.
            val saved = getSharedPreferences(PREFS_NAME, MODE_PRIVATE).getString(PREFS_KEY, null)
            val parts = saved?.split("|")
            if (parts?.size == 2) {
                Log.i(TAG, "onStartCommand: restoring saved device ${parts[0]}")
                if (bleManager.cccdReconnectPolicy.isExhausted(parts[0])) {
                    managedDevices[parts[0].uppercase()] = ManagedDevice(parts[0], parts[1].toBoolean())
                    reportCccdRecovery(parts[0], "restored", exhausted = true)
                    updateNotification("Disconnected")
                } else {
                    manageDevice(parts[0], parts[1].toBoolean())
                }
            } else {
                Log.i(TAG, "onStartCommand: no device address or saved device, stopping")
                stopSelf()
            }
        } else {
            Log.i(TAG, "onStartCommand: background mode off and no device address, stopping")
            stopSelf()
        }

        // Persistent mode off ⇒ non-sticky, so the OS won't resurrect the service after the app is closed.
        return if (persistentMode) START_STICKY else START_NOT_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        if (isPersistentModeEnabled(this)) {
            Log.i(TAG, "Task removed; keeping BLE foreground service alive (background/batch mode on)")
        } else {
            Log.i(TAG, "Task removed; stopping BLE foreground service (background mode off)")
            stopSelf()
        }
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        Log.d(TAG, "Service destroying")
        isDestroying = true
        backgroundAudioStreamer.stop("service_destroyed")
        batchAudioWriter.stop("service_destroyed")
        limitlessDrainEngine.stop("service_destroyed")

        for ((addr, managed) in managedDevices) {
            managed.pendingReconnect?.let { handler.removeCallbacks(it) }
            managed.stabilityTimerRunnable?.let { handler.removeCallbacks(it) }
            persistDisconnectEvent(addr, -1, isManual = false, eventType = "disconnect")
            bleManager.disconnectGatt(addr)
            bleManager.closeGatt(addr)
            bleManager.mainHandler.post {
                bleManager.flutterApi?.onPeripheralDisconnected(addr, "service_destroyed") {}
            }
        }
        managedDevices.clear()

        bleManager.connectionListener = null
        bleManager.characteristicValueListener = null
        instance = null

        try { unregisterReceiver(bluetoothReceiver) } catch (_: Exception) {}
        try { unregisterReceiver(bondStateReceiver) } catch (_: Exception) {}
        try { unregisterReceiver(powerReceiver) } catch (_: Exception) {}

        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    // ── Diagnostics persistence ──


    private fun historyKey(address: String) = "${KEY_DISCONNECT_HISTORY}_${address.uppercase()}"
    private fun reconnectKey(address: String) = "${KEY_RECONNECT_COUNT}_${address.uppercase()}"
    private fun failToConnectKey(address: String) = "${KEY_FAIL_TO_CONNECT_COUNT}_${address.uppercase()}"

    /**
     * Drop a marker only when history covers its period, the session row matches
     * it, and no disconnect row records it. An older valid disconnect row is that
     * coverage.
     */
    private fun discardUnmeasuredAudioOutage(address: String) {
        synchronized(DeviceHealthPersistence) {
            if (!DeviceHealthPersistence.enabled(this)) return
            val addr = address.uppercase()
            val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
            val key = historyKey(addr)
            val epoch = DeviceHealthPersistence.epoch(this)
            val plan = planAudioOutageCleanup(
                prefs.getString(key, "[]"),
                prefs.getString("session_$addr", null),
                epoch,
                prefs.getLong("audio_outage_$addr", 0L),
                prefs.getLong("audio_outage_epoch_$addr", Long.MIN_VALUE) == epoch,
            )
            if (!plan.dropMarker && plan.rewrittenHistory == null) return
            val editor = prefs.edit()
            plan.rewrittenHistory?.let { editor.putString(key, it.toString()) }
            if (plan.dropMarker) editor.remove("audio_outage_$addr").remove("audio_outage_epoch_$addr")
            editor.commit()
        }
    }

    private fun currentAppState(): String = if (OmiBleManager.isAppForeground) "foreground" else "background"

    private fun appendJsonRing(key: String, value: JSONObject, limit: Int, retentionMs: Long) {
        synchronized(DeviceHealthPersistence) {
            if (!DeviceHealthPersistence.enabled(this)) return
            value.put("identity_epoch", DeviceHealthPersistence.epoch(this))
            val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
            val source = try { JSONArray(prefs.getString(key, "[]")) } catch (_: Exception) { JSONArray() }
            val now = System.currentTimeMillis()
            val kept = JSONArray()
            for (i in 0 until source.length()) {
                val row = source.optJSONObject(i) ?: continue
                if (row.optLong("ts", 0L) >= now - retentionMs) kept.put(row)
            }
            kept.put(value)
            while (kept.length() > limit) kept.remove(0)
            prefs.edit().putString(key, kept.toString()).apply()
        }
    }

    private fun lifecycle(event: String) = appendJsonRing(
        "lifecycle", JSONObject().put("ts", System.currentTimeMillis()).put("event", event),
        500, DISCONNECT_RETENTION_MS
    )

    private fun logBle(address: String, event: String, detail: String) = appendJsonRing(
        "log_${address.uppercase()}", JSONObject().put("ts", System.currentTimeMillis())
            .put("event", event).put("detail", detail), 500, 24 * 3600 * 1000L
    )

    private fun recordAudioPacket(address: String, value: ByteArray) {
        synchronized(DeviceHealthPersistence) {
            if (!DeviceHealthPersistence.enabled(this)) return
            val addr = address.uppercase()
            val counter = audioCounters[addr] ?: return
            val before = counter.snapshot()
            if (!counter.record(value)) return
            val now = System.currentTimeMillis()
            val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
            val days = packetDays.getOrPut(addr) { try { JSONArray(prefs.getString("packet_days_$addr", "[]")) } catch (_: Exception) { JSONArray() } }
            val day = audioDayStart.at(now)
            var row = (0 until days.length()).mapNotNull { days.optJSONObject(it) }.firstOrNull { it.optLong("ts") == day }
            if (row == null) { row = JSONObject().put("ts", day).put("received", 0L).put("expected", 0L)
                .put("identity_epoch", DeviceHealthPersistence.epoch(this)).put("app_build", DeviceHealthPersistence.build(this))
                .put("firmware", prefs.getString("observed_firmware_$addr", null) ?: JSONObject.NULL); days.put(row) }
            val after = counter.snapshot()
            row.put("received", row.optLong("received") + after.first - before.first)
            row.put("expected", row.optLong("expected") + after.second - before.second)
            row.put("last_at", now)
            while (days.length() > 8) days.remove(0)
            // openSince bills only a proven disconnect. An echo is deleted; an
            // unproven marker is left for the next start() and is not billed here.
            val marker = healthSessions.openSince(addr) ?: return
            val key = historyKey(addr)
            val history = try { JSONArray(prefs.getString(key, "[]")) } catch (_: Exception) { return }
            for (i in history.length() - 1 downTo 0) {
                val item = history.optJSONObject(i) ?: continue
                if (item.validTimestamp() == marker && item.optString("eventType") != "audio_recovered") {
                    item.put("lostAudioSeconds", (now - marker).coerceAtLeast(0L) / 1000.0)
                    item.put("lostAudioResolvedAt", now)
                    prefs.edit().putString(key, history.toString()).remove("audio_outage_$addr")
                        .putString("packet_days_$addr", days.toString()).commit()
                    break
                }
            }
            if (prefs.getLong("audio_outage_$addr", 0L) > 0L) {
                val epoch = DeviceHealthPersistence.epoch(this)
                history.put(JSONObject().put("identity_epoch", epoch).put("timestamp", marker).put("lostAudioResolvedAt", now)
                    .put("reason", "unknown").put("reasonCode", 0).put("isManual", false)
                    .put("eventType", "audio_recovered").put("connectionDurationMs", 0)
                    .put("appState", "unknown").put("timeToReconnectMs", 0))
                // The disconnect row is gone. Keep a stamp so Dart can tell this
                // recovery from a session-start echo after the marker is consumed.
                val proofsKey = audioRecoveryProofsKey(addr)
                val proofs = appendAudioRecoveryProof(prefs.getString(proofsKey, null), marker, now, epoch, now)
                prefs.edit().putString(key, history.toString()).remove("audio_outage_$addr")
                    .putString(proofsKey, proofs).commit()
            }
        }
    }

    private fun persistDisconnectEvent(
        address: String,
        status: Int,
        isManual: Boolean,
        eventType: String
    ) {
        synchronized(DeviceHealthPersistence) {
            val ringRead = if (eventType == "disconnect") {
                bleManager.ringReadDiagnostics.disconnected(address.uppercase(), android.os.SystemClock.elapsedRealtime())
            } else emptyMap()
            if (!DeviceHealthPersistence.enabled(this)) return
            val now = System.currentTimeMillis()
            // Judge the marker before the new row exists. A later commit of that
            // row must not turn an unproven timestamp into a billable outage.
            val sealedStart = if (eventType == "disconnect") {
                healthSessions.prepareDisconnect(address.uppercase(), now)
            } else {
                null
            }
            val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
            // A manual disconnect never seeds a reconnect-latency marker.
            if (eventType == "disconnect" && !isManual) BleConnectionHistory.disconnected(prefs, address, now)
            val key = historyKey(address)
            val historyJson = prefs.getString(key, "[]") ?: "[]"
            val history = try { JSONArray(historyJson) } catch (_: Exception) { JSONArray() }

            val addr = address.uppercase()
            val managed = managedDevices[addr]
            val durationMs: Long = if (
                eventType == "disconnect" &&
                managed?.currentAttemptEstablished == true &&
                managed.connectionStartTime != null
            ) {
                now - (managed.connectionStartTime ?: now)
            } else {
                0L
            }

            val rssiSnapshot = bleManager.rssiHistory[addr]?.let { deque ->
                synchronized(deque) { deque.toList() }
            } ?: emptyList()
            val trend = BleRssiDiagnostics.trend(rssiSnapshot, now)
            val counter = audioCounters[addr]?.snapshot()

            val event = JSONObject().apply {
                put("identity_epoch", DeviceHealthPersistence.epoch(this@OmiBleForegroundService))
                put("app_build", DeviceHealthPersistence.build(this@OmiBleForegroundService))
                put("firmware", prefs.getString("observed_firmware_$addr", null) ?: JSONObject.NULL)
                put("timestamp", now)
                put("reason", if (isManual) "manual" else BleDisconnectReason.fromStatus(status))
                put("reasonCode", status)
                put("isManual", isManual)
                put("eventType", eventType)
                put("lastRssi", bleManager.lastRssi[addr] ?: 0)
                put("lastRssiAgeMs", BleRssiDiagnostics.ageMs(rssiSnapshot, now))
                put("lastAudioNotificationAgeMs", bleManager.lastAudioNotificationAgeMs(addr) ?: JSONObject.NULL)
                put("audioPacketsReceived", counter?.first ?: 0L)
                put("audioPacketsExpected", counter?.second ?: 0L)
                put("connectionDurationMs", durationMs)
                put("appState", currentAppState())
                put("timeToReconnectMs", 0L)
                put("rssiTrend", trend)
                for ((field, value) in ringRead) put(field, value)
            }
            history.put(event)
            val recovery = managed?.reconnectDiagnostics ?: BleReconnectDiagnostics()
            recovery.record(now, eventType, isManual)
            val retained = recovery.retainedHistory(
                (0 until history.length()).mapNotNull { history.optJSONObject(it) },
                now, DISCONNECT_RETENTION_MS, MAX_DISCONNECT_HISTORY,
            ) { it.validTimestamp() }
            val editor = prefs.edit().putString(key, JSONArray(retained).toString())
            packetDays[addr]?.let { editor.putString("packet_days_$addr", it.toString()) }
            // History first, marker second. A crash between the commits leaves the
            // row and no new marker, so nothing is billed. A marker with no row can
            // then only come from retention pruning an older row.
            if (editor.commit() && sealedStart != null) {
                healthSessions.sealDisconnect(addr, sealedStart)
                pendingAudioRecovery[addr] = sealedStart
            }
            logBle(addr, eventType, event.optString("reason"))
        }
    }

    fun getExtendedDeviceDiagnostics(address: String): String {
        synchronized(DeviceHealthPersistence) {
            if (!DeviceHealthPersistence.enabled(this)) return "{}"
            val addr = address.uppercase()
            val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
            fun array(key: String): JSONArray = try { JSONArray(prefs.getString(key, "[]")) } catch (_: Exception) { JSONArray() }
            val samples = JSONArray()
            bleManager.rssiHistory[addr]?.let { deque -> synchronized(deque) {
                deque.forEach { (ts, rssi) -> samples.put(JSONObject().put("ts", ts).put("rssi", rssi)) }
            } }
            val counter = audioCounters[addr]?.snapshot()
            val epoch = DeviceHealthPersistence.epoch(this)
            val historyRaw = prefs.getString(historyKey(addr), "[]")
            val parsedHistory = try { JSONArray(historyRaw) } catch (_: Exception) { null }
            val sessionStarted = provenSessionStartedAt(prefs.getString("session_$addr", null), epoch)
            val history = parsedHistory?.let { dropUnmeasuredAudioRecoveries(it, sessionStarted) }
            val marker = healthSessions.openSince(addr)
            val now = System.currentTimeMillis()
            val payload = JSONObject()
                .put("observed_at", now)
                .put("identity_epoch", epoch)
                .put("audio_outage_started_at", marker ?: JSONObject.NULL)
                .put("audio_packet_days", packetDays[addr] ?: array("packet_days_$addr"))
                .put("disconnect_history_v2", history ?: JSONObject.NULL)
                .put("battery_history_v2", try {
                    JSONArray(getSharedPreferences("battery_history", MODE_PRIVATE).getString("battery_history_$addr", "[]"))
                } catch (_: Exception) { JSONArray() })
                .put("rssi_samples", samples)
                .put("audio_packets_received", counter?.first ?: 0L)
                .put("audio_packets_expected", counter?.second ?: 0L)
                .put("connected_at", managedDevices[addr]?.connectionStartTime ?: 0L)
                .put("firmware_diagnostics", array("firmware_$addr"))
                .put("lifecycle_events", array("lifecycle"))
                .put("ble_log", array("log_$addr"))
                .put("counters_since", prefs.getLong("counters_since_$addr", 0L).takeIf { it > 0L } ?: JSONObject.NULL)
            putFeedbackDiagnostics(payload, prefs, addr)
            putAudioRecoveryStamps(payload, prefs.getString(audioRecoveryProofsKey(addr), null), epoch, now)
            return payload.toString()
        }
    }

    private fun backfillTimeToReconnect(address: String, managed: ManagedDevice) {
        if (!DeviceHealthPersistence.enabled(this)) return
        val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
        val key = historyKey(address)
        val historyJson = prefs.getString(key, "[]") ?: "[]"
        val history = try { JSONArray(historyJson) } catch (_: Exception) { JSONArray() }
        val outage = BleConnectionHistory.eventTimestamp(prefs, address)
        if (outage > 0L) managed.reconnectDiagnostics.record(outage, "disconnect", false)
        val updated = managed.reconnectDiagnostics.backfilledHistory(
            (0 until history.length()).mapNotNull { history.optJSONObject(it) },
            System.currentTimeMillis(), managed.hasEverConnected || outage > 0L,
            timestampOf = { it.validTimestamp() },
            withDuration = { event, duration -> event.put("timeToReconnectMs", duration) },
        ) ?: return
        prefs.edit().putString(key, JSONArray(updated).toString()).apply()
    }

    private fun incrementReconnectionCount(address: String) {
        val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
        val key = reconnectKey(address)
        val count = prefs.getInt(key, 0)
        prefs.edit().putInt(key, count + 1).apply()
    }

    private fun incrementFailToConnectCount(address: String) {
        val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
        val key = failToConnectKey(address)
        val count = prefs.getInt(key, 0)
        prefs.edit().putInt(key, count + 1).apply()
    }

    fun getDeviceDiagnostics(address: String): BleDeviceDiagnostics {
        val prefs = getSharedPreferences(PREFS_DIAGNOSTICS, MODE_PRIVATE)
        val historyJson = prefs.getString(historyKey(address), "[]") ?: "[]"
        val history = try { JSONArray(historyJson) } catch (_: Exception) { JSONArray() }
        val reconnectCount = prefs.getInt(reconnectKey(address), 0)
        val failToConnectCount = prefs.getInt(failToConnectKey(address), 0)

        val events = mutableListOf<BleDisconnectEvent>()
        for (i in 0 until history.length()) {
            val obj = history.getJSONObject(i)
            events.add(BleDisconnectEvent(
                timestamp = obj.getLong("timestamp"),
                reason = obj.getString("reason"),
                reasonCode = obj.getInt("reasonCode").toLong(),
                isManual = obj.getBoolean("isManual"),
                eventType = obj.optString("eventType", "disconnect"),
                lastRssi = obj.optLong("lastRssi", 0L),
                connectionDurationMs = obj.optLong("connectionDurationMs", 0L),
                appState = obj.optString("appState", ""),
                timeToReconnectMs = obj.optLong("timeToReconnectMs", 0L),
                rssiTrend = obj.optString("rssiTrend", "")
            ))
        }

        val addr = address.uppercase()
        val connectedAt = managedDevices[addr]?.connectionStartTime ?: 0L

        return BleDeviceDiagnostics(
            disconnectHistory = events,
            reconnectionCount = reconnectCount.toLong(),
            connectedAt = connectedAt,
            failToConnectCount = failToConnectCount.toLong(),
            nativeBackgroundBytesConsumed = 0,
            nativeBackgroundPacketsConsumed = 0
        )
    }

    // ── Notification ──

    private fun updateNotification(text: String) {
        if (!notificationGate.shouldPost(NOTIFICATION_TITLE, text)) return
        try {
            val nm = getSystemService(NotificationManager::class.java)
            nm.notify(NOTIFICATION_ID, buildNotification(text))
        } catch (e: Exception) {
            Log.w(TAG, "updateNotification failed: ${e.message}")
        }
    }

    private fun createNotificationChannel() {
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Omi BLE Connection",
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = "Shows Omi device connection status"
            setShowBadge(false)
        }
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }

    private fun buildNotification(contentText: String): Notification {
        val launchIntent = packageManager.getLaunchIntentForPackage(packageName)
        val pendingIntent = if (launchIntent != null) {
            PendingIntent.getActivity(this, 0, launchIntent, PendingIntent.FLAG_IMMUTABLE)
        } else null

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle(NOTIFICATION_TITLE)
            .setContentText(contentText)
            .setSmallIcon(BleForegroundStart.NOTIFICATION_ICON)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setOngoing(true)
            .apply { if (pendingIntent != null) setContentIntent(pendingIntent) }
            .build()
    }
}

/**
 * Foreground start order for [OmiBleForegroundService], per [ForegroundStartContract]:
 * cold start as shortService (no background-start prerequisite), then promote to
 * connectedDevice. A refused promotion retries shortService when the cold start did not
 * return, so the caller only stops after some startForeground has returned.
 */
internal object BleForegroundStart {
    enum class Result {
        /** Promoted to connectedDevice; keep running. */
        CONNECTED_DEVICE,
        /** connectedDevice refused but a startForeground returned; stopSelf is safe. */
        STOP_AFTER_FOREGROUND,
        /** No startForeground returned; stopSelf would trip the start timeout. */
        NOT_FOREGROUND,
    }

    /** Status-bar icon; never the adaptive launcher icon and never 0. */
    val NOTIFICATION_ICON: Int
        get() = ForegroundStartContract.notificationIcon(R.mipmap.ic_stat_launcher)

    /** [startForeground] receives the type, or null for the two-argument call. */
    @SuppressLint("InlinedApi")
    fun promote(
        sdkInt: Int,
        startForeground: (type: Int?) -> Unit,
        onRejected: (step: String, error: Exception) -> Unit = { _, _ -> },
    ): Result {
        var foreground = false
        try {
            startForeground(ForegroundStartContract.coldStartType(sdkInt))
            foreground = true
        } catch (e: Exception) {
            onRejected("cold start", e)
        }
        try {
            startForeground(ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
            return Result.CONNECTED_DEVICE
        } catch (e: Exception) {
            onRejected("connectedDevice", e)
        }
        if (!foreground && ForegroundStartContract.mustPromoteShortServiceBeforeStop(sdkInt)) {
            try {
                startForeground(ServiceInfo.FOREGROUND_SERVICE_TYPE_SHORT_SERVICE)
                foreground = true
            } catch (e: Exception) {
                onRejected("shortService", e)
            }
        }
        return if (foreground) Result.STOP_AFTER_FOREGROUND else Result.NOT_FOREGROUND
    }
}

/** Same persisted diagnostic shape whether or not the service is alive. Null means unobserved. */
internal fun putFeedbackDiagnostics(payload: JSONObject, prefs: android.content.SharedPreferences, address: String) {
    for ((field, key) in mapOf(
        "firmware_diagnostics_read" to "firmware_read_${address.uppercase()}",
        "process_exit_collection" to "process_exit_collection",
        "previous_run_exit" to "previous_run_exit",
    )) {
        val value = prefs.getString(key, null)?.let { runCatching { JSONObject(it) }.getOrNull() }
        payload.put(field, value ?: JSONObject.NULL)
    }
}

internal fun firmwareReadDiagnosticStatus(previous: JSONObject, outcome: FirmwareReadOutcome, skipReason: String?, now: Long): JSONObject =
    JSONObject().put("outcome", outcome.name.lowercase()).put("observed_at_ms", now)
        .put("skip_reason", skipReason ?: JSONObject.NULL)
        .put("attempted_at_ms", if (outcome == FirmwareReadOutcome.ATTEMPTED) now else previous.opt("attempted_at_ms") ?: JSONObject.NULL)
        .put("last_attempt_outcome", if (outcome in listOf(FirmwareReadOutcome.SKIPPED, FirmwareReadOutcome.UNSUPPORTED)) previous.opt("last_attempt_outcome") ?: JSONObject.NULL else outcome.name.lowercase())
        .put("last_parse_outcome", if (outcome == FirmwareReadOutcome.ATTEMPTED) "not_attempted" else previous.opt("last_parse_outcome") ?: "not_attempted")
        .put("parse_outcome", "not_attempted")
