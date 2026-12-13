package com.friend.ios.ble

import com.friend.ios.BleBatteryPoint
import com.friend.ios.BleFlutterApi
import com.friend.ios.BlePeripheral
import com.friend.ios.BleService
import com.friend.ios.ble.BleTransferPriority.Transfer
import com.friend.ios.sync.SyncTransferForegroundService


import android.annotation.SuppressLint
import android.app.Application
import android.bluetooth.*
import android.bluetooth.le.*
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import android.os.SystemClock
import android.util.Log
import androidx.core.content.ContextCompat
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ConcurrentLinkedQueue

/**
 * Pure GATT wrapper — scanning, characteristic ops, and command queue.
 * Connection lifecycle (connect, retry, reconnect) is owned by OmiBleForegroundService.
 * Uses a serialized command queue (Android allows one pending GATT operation at a time).
 * Queue callbacks and CCCD operations run on mainHandler; audio callbacks stay on binder threads.
 */
@SuppressLint("MissingPermission")
class OmiBleManager internal constructor(private val application: Application) {

    internal val savedReconnect = BleSavedReconnect()
    internal val ringReadDiagnostics = RingReadDiagnostics()

    companion object {
        private const val TAG = "OmiBle"
        private const val RSSI_HISTORY_LIMIT = 120
        internal const val BOND_TIMEOUT_MS = 30000L // 30s: time to answer the system pairing prompt
        private const val MTU_TIMEOUT_MS = 10000L // bounds an accepted requestMtu that never delivers onMtuChanged
        private const val PREFS_BATTERY = "battery_history"
        private val BATTERY_LEVEL_CHAR_UUID = UUID.fromString("00002a19-0000-1000-8000-00805f9b34fb")
        private const val DIAGNOSTICS_SERVICE = "19b10040-e8f2-537e-4f6c-d104768a1214"
        private const val DIAGNOSTICS_CHAR = "19b10041-e8f2-537e-4f6c-d104768a1214"
        private const val OMI_AUDIO = "19b10001-e8f2-537e-4f6c-d104768a1214"
        private const val PLAUD_NOTIFY = "00002bb0-0000-1000-8000-00805f9b34fb"
        private val liveAudioCharacteristics = setOf(
            OMI_AUDIO,
            "01000000-1111-1111-1111-111111111111", // Friend Pendant
            "b189a505-a86c-11ee-a5fb-8f2089a49e7e", // Bee
            "82a48422-3ca9-4156-ae67-4170f58666e0", // Fieldy
        )
        private const val OTA_SERVICE = "19b10010-e8f2-537e-4f6c-d104768a1214"
        private const val OTA_CONTROL = "19b10011-e8f2-537e-4f6c-d104768a1214"
        private const val OTA_DATA = "19b10012-e8f2-537e-4f6c-d104768a1214"
        private val OTA_TERMINAL_STATUSES = setOf(0x00, 0x12, 0x22, 0x31, 0x32, 0x40, 0xFF)

        @Volatile
        private var _instance: OmiBleManager? = null

        val instance: OmiBleManager
            get() = _instance ?: throw IllegalStateException("OmiBleManager not initialized")

        val isInitialized: Boolean
            get() = _instance != null

        /** True while the Flutter engine is alive. Set in MainActivity.configureFlutterEngine,
         *  cleared in MainActivity.onDestroy(isFinishing). The BLE foreground service can
         *  continue running after this becomes false. */
        @Volatile
        var isFlutterAlive: Boolean = false
            set(value) {
                val batches = _instance?.audioBatches
                if (!value && field && batches != null) batches.flushAll { field = false } else field = value
            }

        /** True while MainActivity is resumed. Set from onResume/onPause. Used to tag
         *  diagnostic disconnect events with the app lifecycle state at the moment of the event. */
        @Volatile
        var isAppForeground: Boolean = false
            set(value) {
                if (!value && field) _instance?.audioBatches?.flushAll()
                field = value
            }

        fun initialize(application: Application) {
            if (_instance == null) {
                synchronized(this) {
                    if (_instance == null) {
                        _instance = OmiBleManager(application)
                    }
                }
            }
        }

        /** CCCD UUID for enabling/disabling notifications. */
        private val CCCD_UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

        /** Bounds an accepted CCCD write that never produces onDescriptorWrite. */
        private const val CCCD_ACK_TIMEOUT_MS = 15000L
        /** Two fresh links may repair CCCD state; then stop battery-draining retries until an ACK. */
        internal const val CCCD_TIMEOUT_RECONNECT_BUDGET = 2
        internal const val CCCD_TIMEOUT_STATUS = -2
        /** A read whose reply was still owed when it timed out retired its link. */
        internal const val READ_TIMEOUT_STATUS = -3
    }

    // ── Listener for the foreground service ──

    interface BleConnectionListener {
        fun onGattConnected(address: String, gatt: BluetoothGatt)
        fun onGattDisconnected(address: String, gattHash: Int, status: Int)
        fun onGattServicesDiscovered(address: String, services: List<BleService>)
        fun onMtuChanged(address: String, mtu: Int, status: Int)
    }

    @Volatile
    var connectionListener: BleConnectionListener? = null

    interface CharacteristicValueListener {
        fun onCharacteristicValue(address: String, serviceUuid: String, characteristicUuid: String, value: ByteArray)
    }

    @Volatile
    var characteristicValueListener: CharacteristicValueListener? = null

    @Volatile
    var flutterApi: BleFlutterApi? = null
        set(value) {
            audioBatches.flushAll { field = value }
        }

    private val bluetoothManager = application.getSystemService(Application.BLUETOOTH_SERVICE) as BluetoothManager
    private val bluetoothAdapter: BluetoothAdapter? = bluetoothManager.adapter
    val mainHandler = Handler(Looper.getMainLooper())
    private val powerPreferences = application.getSharedPreferences("ble_power", Context.MODE_PRIVATE)
    private val adaptiveBlePriorityEnabled by lazy { powerPreferences.getBoolean("adaptiveBlePriorityEnabled", true) }
    private val backgroundRssiGatingEnabled by lazy { powerPreferences.getBoolean("backgroundRssiGatingEnabled", true) }
    private val bleAudioBatchingEnabled by lazy { powerPreferences.getBoolean("bleAudioBatchingEnabled", true) }

    private val audioBatches = BleAudioBatches<BluetoothGatt, BleFlutterApi>(
        schedule = { task, delay -> mainHandler.postDelayed(task, delay) },
        cancel = { mainHandler.removeCallbacks(it) },
        send = { api, address, stream, frames, batched ->
            val deliver = {
                if (flutterApi === api) {
                    if (batched) {
                        api.onCharacteristicValuesBatched(address, stream.service, stream.characteristic, frames) {}
                    } else {
                        api.onCharacteristicValueUpdated(address, stream.service, stream.characteristic, frames.single()) {}
                    }
                }
            }
            if (Looper.myLooper() == mainHandler.looper) deliver() else mainHandler.post { deliver() }
        },
    )

    private val transferPriority = BleTransferPriority<BluetoothGatt>(
        now = SystemClock::elapsedRealtime,
        schedule = { task, delay -> mainHandler.postDelayed(task, delay) },
        cancel = { mainHandler.removeCallbacks(it) },
        requestHigh = { gatt, high -> requestConnectionPriority(gatt, high || !adaptiveBlePriorityEnabled) },
    )

    private class ActiveGattRead(
        val id: Long,
        val gatt: BluetoothGatt,
        val address: String,
        val serviceUuid: String,
        val characteristicUuid: String,
        val command: Runnable,
        val completion: (Result<ByteArray>) -> Unit,
        val isDiagnostics: Boolean = false,
    ) {
        var settled: Boolean = false
        var timeoutRunnable: Runnable? = null
    }

    private class ActiveMtuRequest(
        val id: Long,
        val gatt: BluetoothGatt,
        val address: String,
        val command: Runnable,
        val completion: (Result<Int>) -> Unit,
    ) {
        var settled: Boolean = false
        var timeoutRunnable: Runnable? = null
    }

    private class MtuTimeoutException : Exception("MTU request timed out")

    /**
     * MTU is link state: one exchange per GATT. Requests made while it runs share
     * it, and later ones get its answer. A timed-out exchange's reply is still
     * owed, so no second exchange runs on that link for a late reply to settle.
     */
    private class MtuLink(first: (Result<Int>) -> Unit) {
        val waiters = mutableListOf(first)
        var answer: Result<Int>? = null
    }

    val connectedGatts = ConcurrentHashMap<String, BluetoothGatt>()
    private val opLock = Any()
    private var nextOpId = 0L
    private var activeRead: ActiveGattRead? = null
    private val pendingReads = mutableListOf<ActiveGattRead>()
    private var activeMtuRequest: ActiveMtuRequest? = null
    private val pendingMtuRequests = mutableListOf<ActiveMtuRequest>()
    private val mtuLinks = java.util.IdentityHashMap<BluetoothGatt, MtuLink>()
    internal var gattReadInvoker: (BluetoothGatt, BluetoothGattCharacteristic) -> Boolean = { gatt, c -> gatt.readCharacteristic(c) }
    internal var gattMtuInvoker: (BluetoothGatt, Int) -> Boolean = { gatt, mtu -> gatt.requestMtu(mtu) }
    private val writeCompletions = ConcurrentHashMap<String, (Result<Unit>) -> Unit>()

    private val servicesDiscoveredFor = ConcurrentHashMap.newKeySet<String>()

    private var isScanning = false
    private var scanCallback: ScanCallback? = null
    private var scanTimeoutRunnable: Runnable? = null

    private val gattQueue: ConcurrentLinkedQueue<Runnable> = ConcurrentLinkedQueue()
    /** The link each queued command belongs to, so teardown drops only that link's commands. */
    private val commandOwners = java.util.IdentityHashMap<Runnable, BluetoothGatt>()
    @Volatile
    private var isProcessingCommand = false

    private val rssiTimers = mutableMapOf<String, Runnable>()
    private val uuidText = UuidTextCache()
    private val rssiKeepAliveInterval = 10_000L
    private var diagnosticsRssiAddress: String? = null
    @Volatile
    var isRssiStreamingEnabled = false
        set(value) {
            synchronized(this) {
                field = value
                if (!value) {
                    val address = diagnosticsRssiAddress
                    diagnosticsRssiAddress = null
                    if (backgroundRssiGatingEnabled && address != null) stopRssiTimer(address)
                }
            }
        }

    /// Most recent RSSI per device (uppercase MAC). Used by the foreground service
    /// to annotate disconnect events so we can tell range-driven drops from healthy-signal drops.
    val lastRssi = java.util.concurrent.ConcurrentHashMap<String, Int>()

    /// Sliding window of recent (timestamp_ms, rssi_dbm) samples per device, used
    /// by the foreground service to classify RSSI trajectory at disconnect time.
    /// Synchronized on the deque itself for reader/writer safety.
    val rssiHistory = java.util.concurrent.ConcurrentHashMap<String, java.util.ArrayDeque<Pair<Long, Int>>>()
    val chargingState = java.util.concurrent.ConcurrentHashMap<String, Boolean>()
    private val lastDiagnosticsReadUptime = mutableMapOf<String, Long>()
    private val lastAudioNotification = GenerationAudioAge<BluetoothGatt>()

    fun lastAudioNotificationAgeMs(address: String): Long? =
        connectedGatts[address.uppercase()]?.let { lastAudioNotification.ageMs(address.uppercase(), it, SystemClock.elapsedRealtime()) }

    internal fun recordAudioNotification(address: String, gatt: BluetoothGatt, identityEpoch: Long, atMs: Long) {
        synchronized(DeviceHealthPersistence) {
            if (!DeviceHealthPersistence.enabled(application) || identityEpoch != DeviceHealthPersistence.epoch(application)) return
            lastAudioNotification.record(address.uppercase(), gatt, atMs)
        }
    }

    /** Bond waiters per address and GATT generation (SecureLinkPolicy.kt). */
    private val bondWaiters = BondWaiters()
    private val bondTimeouts = HashMap<Pair<String, Int>, Runnable>()

    private val bondStateReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            handleBondStateIntent(intent)
        }
    }

    internal fun handleBondStateIntent(intent: Intent) {
        if (intent.action != BluetoothDevice.ACTION_BOND_STATE_CHANGED) return
        @Suppress("deprecation")
        val device = intent.getParcelableExtra<BluetoothDevice>(BluetoothDevice.EXTRA_DEVICE) ?: return
        val bondState = intent.getIntExtra(BluetoothDevice.EXTRA_BOND_STATE, BluetoothDevice.BOND_NONE)
        val address = device.address.uppercase()
        val liveGatt = connectedGatts[address] ?: return
        val liveState = liveGatt.device.bondState
        val generation = liveGatt.hashCode()

        Log.i(TAG, "Bond state changed: $address → $bondState (live=$liveState)")
        when (bondState) {
            BluetoothDevice.BOND_BONDING -> {
                if (liveState == BluetoothDevice.BOND_BONDING) {
                    bondWaiters.bondingStarted(address, generation)
                }
            }
            BluetoothDevice.BOND_BONDED -> {
                if (liveState != BluetoothDevice.BOND_BONDED) {
                    Log.i(TAG, "Ignoring stale BOND_BONDED for $address (live=$liveState)")
                    return
                }
                Log.i(TAG, "Bonding complete for $address")
                finishBond(address, BondOutcome.BONDED, generation)
            }
            BluetoothDevice.BOND_NONE -> {
                if (liveState != BluetoothDevice.BOND_NONE) {
                    Log.i(TAG, "Ignoring stale BOND_NONE for $address (live=$liveState)")
                    return
                }
                val reason = intent.getIntExtra(SecureLinkPolicy.EXTRA_UNBOND_REASON, -1)
                Log.w(TAG, "Bonding failed/removed for $address (reason=$reason)")
                finishBond(address, SecureLinkPolicy.fromUnbondReason(reason), generation, requireBonding = true)
            }
        }
    }

    private fun cancelBondTimeoutsFor(address: String, exceptGeneration: Int? = null) {
        synchronized(bondTimeouts) {
            val iterator = bondTimeouts.entries.iterator()
            while (iterator.hasNext()) {
                val (key, runnable) = iterator.next()
                if (key.first == address && (exceptGeneration == null || key.second != exceptGeneration)) {
                    mainHandler.removeCallbacks(runnable)
                    iterator.remove()
                }
            }
        }
    }

    private fun finishBond(address: String, outcome: BondOutcome, generation: Int? = null, requireBonding: Boolean = false) {
        val targetGen = generation ?: bondWaiters.currentGeneration(address)
        if (bondWaiters.complete(address, outcome, generation, requireBonding)) {
            if (targetGen != null) {
                synchronized(bondTimeouts) {
                    bondTimeouts.remove(address to targetGen)?.let { mainHandler.removeCallbacks(it) }
                }
            } else {
                cancelBondTimeoutsFor(address)
            }
        }
    }

    internal fun unregisterReceivers() {
        try { application.unregisterReceiver(bondStateReceiver) } catch (_: Exception) {}
        try { application.unregisterReceiver(adapterStateReceiver) } catch (_: Exception) {}
    }

    private val adapterStateReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != BluetoothAdapter.ACTION_STATE_CHANGED) return
            val state = intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, BluetoothAdapter.ERROR)
            mainHandler.post {
                if (state != BluetoothAdapter.STATE_ON) audioBatches.flushAll()
                flutterApi?.onBluetoothStateChanged(bluetoothStateFrom(state)) {}
            }
        }
    }

    init {
        Log.i(TAG, "OmiBleManager initialized")
        application.registerReceiver(bondStateReceiver, IntentFilter(BluetoothDevice.ACTION_BOND_STATE_CHANGED))
        ContextCompat.registerReceiver(
            application,
            adapterStateReceiver,
            IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED),
            ContextCompat.RECEIVER_NOT_EXPORTED,
        )
    }

    // ── Scanning ──

    private fun reportScanBlocked(reason: String) {
        Log.w(TAG, "startScan blocked: $reason")
        if (!isFlutterAlive) return
        mainHandler.post { flutterApi?.onScanBlocked(reason) {} }
    }

    fun startScan(timeout: Int, serviceUuids: List<String>) {
        val state = getBluetoothState()
        Log.i(TAG, "startScan called, state=$state, timeout=$timeout, serviceUuids=$serviceUuids")

        val adapter = bluetoothAdapter
        if (adapter == null) {
            reportScanBlocked("no_adapter")
            return
        }
        if (!adapter.isEnabled) {
            Log.w(TAG, "Bluetooth not enabled, cannot scan")
            reportScanBlocked("bluetooth_off")
            return
        }

        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.S &&
            ContextCompat.checkSelfPermission(application, android.Manifest.permission.BLUETOOTH_SCAN) != PackageManager.PERMISSION_GRANTED) {
            Log.w(TAG, "BLUETOOTH_SCAN permission not granted, cannot scan")
            reportScanBlocked("nearby_devices_denied")
            return
        }

        stopScan()

        val scanner = adapter.bluetoothLeScanner
        if (scanner == null) {
            reportScanBlocked("scanner_unavailable")
            return
        }

        val filters = if (serviceUuids.isNotEmpty()) {
            serviceUuids.map { uuid ->
                ScanFilter.Builder()
                    .setServiceUuid(ParcelUuid(UUID.fromString(uuid)))
                    .build()
            }
        } else {
            null
        }

        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .build()

        val callback = object : ScanCallback() {
            override fun onScanResult(callbackType: Int, result: ScanResult) {
                val device = result.device
                val address = device.address.uppercase()
                val record = result.scanRecord
                val name = discoveredPeripheralName(
                    advertisedName = record?.deviceName,
                    cachedName = device.name,
                    manufacturerData = record?.getManufacturerSpecificData(PLAUD_MANUFACTURER_ID),
                )
                val rssi = result.rssi
                val advServiceUuids = result.scanRecord?.serviceUuids?.map { it.uuid.toString() } ?: emptyList()

                val peripheral = BlePeripheral(
                    uuid = address,
                    name = name,
                    rssi = rssi.toLong(),
                    serviceUuids = advServiceUuids
                )
                mainHandler.post {
                    flutterApi?.onPeripheralDiscovered(peripheral) {}
                }
            }
        }
        scanCallback = callback
        isScanning = true

        if (filters != null) {
            scanner.startScan(filters, settings, callback)
        } else {
            scanner.startScan(null, settings, callback)
        }

        if (timeout > 0) {
            val runnable = Runnable { stopScan() }
            scanTimeoutRunnable = runnable
            mainHandler.postDelayed(runnable, timeout * 1000L)
        }
    }

    fun stopScan() {
        if (!isScanning) return
        isScanning = false

        scanTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
        scanTimeoutRunnable = null

        scanCallback?.let { cb ->
            try {
                bluetoothAdapter?.bluetoothLeScanner?.stopScan(cb)
            } catch (e: Exception) {
                Log.w(TAG, "stopScan failed: ${e.message}")
            }
        }
        scanCallback = null
    }

    // ── GATT connection methods ──

    fun connectGatt(address: String, autoConnect: Boolean): BluetoothGatt? {
        val addr = address.uppercase()
        discoveryReconnectPolicy.onConnectAttempt(addr)
        val adapter = bluetoothAdapter ?: return null
        // Use getRemoteLeDevice with ADDRESS_TYPE_RANDOM to specify the correct address type.
        val device = if (android.os.Build.VERSION.SDK_INT >= 34) {
            adapter.getRemoteLeDevice(addr, BluetoothDevice.ADDRESS_TYPE_RANDOM)
        } else {
            adapter.getRemoteDevice(addr)
        }
        val callback = createGattCallback()
        val gatt = device.connectGatt(application, autoConnect, callback, BluetoothDevice.TRANSPORT_LE)
        if (gatt != null) {
            connectedGatts[addr] = gatt
        } else {
            Log.e(TAG, "connectGatt returned null for $addr")
        }
        return gatt
    }

    fun disconnectGatt(address: String) {
        val addr = address.uppercase()
        connectedGatts[addr]?.let { gatt ->
            // The disconnect callback (or closeGatt) drains the connection
            // before the listener can emit its terminal event.
            gatt.disconnect()
        }
    }

    fun closeGatt(address: String) {
        val addr = address.uppercase()
        val gatt = connectedGatts.remove(addr)
        cleanupLink(addr, gatt)
        gatt?.close()
        lastAudioNotification.forget(addr)
    }

    fun isPeripheralConnected(address: String): Boolean {
        val addr = address.uppercase()
        val gatt = connectedGatts[addr] ?: return false
        return bluetoothManager.getConnectionState(gatt.device, BluetoothProfile.GATT) == BluetoothProfile.STATE_CONNECTED
    }

    // ── Bonding ──

    /** Dart's requestBond (Limitless, and CV1 links native has already secured). */
    fun requestBond(address: String, completion: (Result<Boolean>) -> Unit) {
        secureBond(address) { outcome -> completion(Result.success(outcome == BondOutcome.BONDED)) }
    }

    /**
     * Bonds the current GATT generation of [address]. Requests for the same
     * generation share one attempt; a bond the peripheral already started is
     * awaited, not restarted (a second createBond() can spawn another pair
     * dialog or restart SMP).
     */
    internal fun secureBond(address: String, timeoutMs: Long = BOND_TIMEOUT_MS, completion: (BondOutcome) -> Unit) {
        val addr = address.uppercase()
        val gatt = connectedGatts[addr]
        if (gatt == null) {
            completion(BondOutcome.DISCONNECTED)
            return
        }
        val device = gatt.device
        if (device.bondState == BluetoothDevice.BOND_BONDED) {
            Log.i(TAG, "secureBond: $addr already bonded")
            completion(BondOutcome.BONDED)
            return
        }
        val generation = gatt.hashCode()
        val bonding = device.bondState == BluetoothDevice.BOND_BONDING
        if (!bondWaiters.add(addr, generation, bonding, completion)) {
            Log.i(TAG, "secureBond: $addr joins the bond in progress")
            return
        }
        val timeout = Runnable {
            Log.w(TAG, "secureBond: $addr bond timeout (gen=$generation)")
            synchronized(bondTimeouts) { bondTimeouts.remove(addr to generation) }
            bondWaiters.complete(addr, BondOutcome.TIMEOUT, generation)
        }
        cancelBondTimeoutsFor(addr, exceptGeneration = generation)
        synchronized(bondTimeouts) {
            bondTimeouts.put(addr to generation, timeout)?.let { mainHandler.removeCallbacks(it) }
        }
        mainHandler.postDelayed(timeout, timeoutMs)
        if (bonding) {
            Log.i(TAG, "secureBond: $addr already bonding, awaiting completion")
            return
        }
        Log.i(TAG, "secureBond: $addr initiating bond")
        val started = device.createBond()
        val liveState = device.bondState
        if (liveState == BluetoothDevice.BOND_BONDED) {
            finishBond(addr, BondOutcome.BONDED, generation)
            return
        }
        if (liveState == BluetoothDevice.BOND_BONDING) {
            bondWaiters.bondingStarted(addr, generation)
            return
        }
        if (!started) {
            // The stack would not start pairing (adapter busy, or a bond in
            // progress elsewhere): an ordinary failure, retried on reconnect.
            Log.w(TAG, "secureBond: createBond() refused for $addr")
            finishBond(addr, BondOutcome.FAILED, generation)
        }
    }

    // ── Characteristic & MTU operations (owned by GATT + operation) ──

    private fun settleRead(op: ActiveGattRead, result: Result<ByteArray>, releaseCommand: Boolean) {
        val shouldInvoke = synchronized(opLock) {
            if (op.settled) return@synchronized false
            op.settled = true
            pendingReads.remove(op)
            if (activeRead === op) activeRead = null
            true
        }
        if (!shouldInvoke) return
        op.timeoutRunnable?.let { mainHandler.removeCallbacks(it) }
        if (releaseCommand) completeCommand(op.command) else dropQueuedCommand(op.command)
        op.completion(result)
    }

    private fun enqueueGattRead(
        addr: String,
        gatt: BluetoothGatt,
        characteristic: BluetoothGattCharacteristic,
        serviceUuid: String,
        characteristicUuid: String,
        timeoutMs: Long? = null,
        startTimeoutOnIssue: Boolean = false,
        timeoutMessage: String = "Read timed out",
        isDiagnostics: Boolean = false,
        onTimeout: (() -> Unit)? = null,
        completion: (Result<ByteArray>) -> Unit,
    ) {
        val svcLower = serviceUuid.lowercase()
        val charLower = characteristicUuid.lowercase()
        lateinit var op: ActiveGattRead
        val command = Runnable {
            val shouldStart = synchronized(opLock) {
                if (op.settled) return@synchronized false
                if (connectedGatts[addr] !== gatt) return@synchronized false
                activeRead = op
                true
            }
            if (!shouldStart) {
                settleRead(op, Result.failure(Exception("Peripheral disconnected")), releaseCommand = true)
                // Settled earlier (a timeout while queued): its command must still give way.
                completeCommand(op.command)
                return@Runnable
            }
            if (timeoutMs != null && startTimeoutOnIssue) {
                op.timeoutRunnable?.let { mainHandler.postDelayed(it, timeoutMs) }
            }
            val issued = try {
                gattReadInvoker(gatt, characteristic)
            } catch (e: Exception) {
                Log.e(TAG, "readCharacteristic threw for $addr:$charLower: ${e.message}")
                settleRead(op, Result.failure(e), releaseCommand = true)
                return@Runnable
            }
            if (!issued) {
                Log.e(TAG, "readCharacteristic returned false for $addr:$svcLower:$charLower")
                val err = if (isDiagnostics) "Diagnostics read rejected" else "Read request rejected"
                settleRead(op, Result.failure(Exception(err)), releaseCommand = true)
            }
        }
        val opId = synchronized(opLock) { ++nextOpId }
        op = ActiveGattRead(
            id = opId,
            gatt = gatt,
            address = addr,
            serviceUuid = svcLower,
            characteristicUuid = charLower,
            command = command,
            completion = completion,
            isDiagnostics = isDiagnostics,
        )
        if (timeoutMs != null) {
            op.timeoutRunnable = Runnable {
                val issued = synchronized(opLock) { activeRead === op && !op.settled }
                if (!op.settled) onTimeout?.invoke()
                // A queued read leaves the queue now; an issued one gives way through retirement.
                settleRead(op, Result.failure(Exception(timeoutMessage)), releaseCommand = false)
                // An issued read's reply is still owed, and an Android read reply names no
                // request: it would settle the next read of this link. Retire the link.
                if (issued && !retireGatt(op.gatt, "Read timed out", READ_TIMEOUT_STATUS)) completeCommand(op.command)
            }
        }
        synchronized(opLock) { pendingReads.add(op) }
        if (timeoutMs != null && !startTimeoutOnIssue) {
            op.timeoutRunnable?.let { mainHandler.postDelayed(it, timeoutMs) }
        }
        enqueueCommand(command, gatt)
    }

    internal fun readFirmwareDiagnosticsIfDue(address: String, outcome: (FirmwareReadOutcome, String?) -> Unit, completion: (Result<ByteArray>) -> Unit) {
        mainHandler.post {
            val addr = address.uppercase()
            val gatt = connectedGatts[addr] ?: run { outcome(FirmwareReadOutcome.SKIPPED, "no_link"); return@post }
            val characteristic = findCharacteristic(gatt, DIAGNOSTICS_SERVICE, DIAGNOSTICS_CHAR)
                ?: run { outcome(FirmwareReadOutcome.UNSUPPORTED, null); return@post }
            val now = SystemClock.elapsedRealtime()
            val last = lastDiagnosticsReadUptime[addr]
            if (last != null && now - last < 15 * 60_000L) { outcome(FirmwareReadOutcome.SKIPPED, "throttled"); return@post }
            val inFlight = synchronized(opLock) {
                pendingReads.any { it.address == addr && it.isDiagnostics && !it.settled }
            }
            if (inFlight) { outcome(FirmwareReadOutcome.SKIPPED, "in_flight"); return@post }
            lastDiagnosticsReadUptime[addr] = now
            outcome(FirmwareReadOutcome.ATTEMPTED, null)
            var failureOutcome = FirmwareReadOutcome.REJECTED
            enqueueGattRead(
                addr = addr,
                gatt = gatt,
                characteristic = characteristic,
                serviceUuid = DIAGNOSTICS_SERVICE,
                characteristicUuid = DIAGNOSTICS_CHAR,
                timeoutMs = 10_000L,
                startTimeoutOnIssue = true,
                timeoutMessage = "Diagnostics read timed out",
                isDiagnostics = true,
                onTimeout = { failureOutcome = FirmwareReadOutcome.TIMEOUT },
            ) { result ->
                outcome(if (result.isSuccess) FirmwareReadOutcome.SUCCEEDED else failureOutcome, null)
                completion(result)
            }
        }
    }

    fun readCharacteristic(
        address: String,
        serviceUuid: String,
        characteristicUuid: String,
        completion: (Result<ByteArray>) -> Unit
    ) {
        val addr = address.uppercase()
        val gatt = connectedGatts[addr]
        val characteristic = findCharacteristic(gatt, serviceUuid, characteristicUuid)
        if (gatt == null || characteristic == null) {
            completion(Result.failure(Exception("Characteristic not found")))
            return
        }
        enqueueGattRead(
            addr = addr,
            gatt = gatt,
            characteristic = characteristic,
            serviceUuid = serviceUuid,
            characteristicUuid = characteristicUuid,
            completion = completion,
        )
    }

    /** [readCharacteristic] bounded by [timeoutMs]; the completion runs once, on the main thread. */
    internal fun readCharacteristicWithin(
        address: String,
        serviceUuid: String,
        characteristicUuid: String,
        timeoutMs: Long,
        completion: (Result<ByteArray>) -> Unit
    ) {
        val addr = address.uppercase()
        val gatt = connectedGatts[addr]
        val characteristic = findCharacteristic(gatt, serviceUuid, characteristicUuid)
        if (gatt == null || characteristic == null) {
            mainHandler.post { completion(Result.failure(Exception("Characteristic not found"))) }
            return
        }
        enqueueGattRead(
            addr = addr,
            gatt = gatt,
            characteristic = characteristic,
            serviceUuid = serviceUuid,
            characteristicUuid = characteristicUuid,
            timeoutMs = timeoutMs,
            startTimeoutOnIssue = false,
            timeoutMessage = "Read timed out",
        ) { result ->
            mainHandler.post { completion(result) }
        }
    }

    private fun settleMtu(op: ActiveMtuRequest, result: Result<Int>, releaseCommand: Boolean) {
        val shouldInvoke = synchronized(opLock) {
            if (op.settled) return@synchronized false
            op.settled = true
            pendingMtuRequests.remove(op)
            if (activeMtuRequest === op) activeMtuRequest = null
            true
        }
        if (!shouldInvoke) return
        op.timeoutRunnable?.let { mainHandler.removeCallbacks(it) }
        if (releaseCommand) completeCommand(op.command) else dropQueuedCommand(op.command)
        op.completion(result)
    }

    /**
     * The MTU of `gatt`, negotiated once per link (MtuLink). Exchanges for
     * different links serialize on the command queue and settle only from a
     * matching `onMtuChanged` for their own `gatt`.
     */
    internal fun requestMtu(
        address: String,
        gatt: BluetoothGatt,
        mtu: Int,
        timeoutMs: Long = MTU_TIMEOUT_MS,
        completion: (Result<Int>) -> Unit,
    ) {
        lateinit var link: MtuLink
        val known = synchronized(opLock) {
            val current = mtuLinks[gatt]
            when {
                current == null -> { link = MtuLink(completion); mtuLinks[gatt] = link; null }
                current.answer != null -> current.answer
                else -> { current.waiters += completion; return }
            }
        }
        if (known != null) {
            mainHandler.post { completion(known) }
            return
        }
        exchangeMtu(address, gatt, mtu, timeoutMs) { result ->
            val waiters = synchronized(opLock) {
                when {
                    result.isSuccess -> link.answer = result
                    result.exceptionOrNull() is MtuTimeoutException ->
                        link.answer = Result.failure(Exception("MTU exchange timed out; its reply is still owed"))
                    // Rejected, failed or ended with its link: a later request may try again.
                    mtuLinks[gatt] === link -> mtuLinks.remove(gatt)
                }
                link.waiters.toList().also { link.waiters.clear() }
            }
            waiters.forEach { it(result) }
        }
    }

    private fun exchangeMtu(
        address: String,
        gatt: BluetoothGatt,
        mtu: Int,
        timeoutMs: Long,
        completion: (Result<Int>) -> Unit,
    ) {
        val addr = address.uppercase()
        lateinit var op: ActiveMtuRequest
        val command = Runnable {
            val shouldStart = synchronized(opLock) {
                if (op.settled) return@synchronized false
                if (connectedGatts[addr] !== gatt) return@synchronized false
                activeMtuRequest = op
                true
            }
            if (!shouldStart) {
                settleMtu(op, Result.failure(Exception("Peripheral disconnected")), releaseCommand = true)
                completeCommand(op.command)
                return@Runnable
            }
            op.timeoutRunnable?.let { mainHandler.postDelayed(it, timeoutMs) }
            val issued = try {
                gattMtuInvoker(gatt, mtu)
            } catch (e: Exception) {
                Log.e(TAG, "requestMtu exception for $addr: ${e.message}")
                settleMtu(op, Result.failure(e), releaseCommand = true)
                return@Runnable
            }
            if (!issued) {
                Log.e(TAG, "requestMtu returned false for $addr")
                settleMtu(op, Result.failure(Exception("MTU request rejected")), releaseCommand = true)
            }
        }
        val opId = synchronized(opLock) { ++nextOpId }
        op = ActiveMtuRequest(
            id = opId,
            gatt = gatt,
            address = addr,
            command = command,
            completion = completion,
        )
        op.timeoutRunnable = Runnable {
            val release = synchronized(opLock) { activeMtuRequest === op }
            settleMtu(op, Result.failure(MtuTimeoutException()), releaseCommand = release)
        }
        synchronized(opLock) { pendingMtuRequests.add(op) }
        enqueueCommand(command, gatt)
    }

    fun writeCharacteristic(
        address: String,
        serviceUuid: String,
        characteristicUuid: String,
        data: ByteArray,
        completion: (Result<Unit>) -> Unit
    ) {
        val addr = address.uppercase()
        val gatt = connectedGatts[addr]
        val characteristic = findCharacteristic(gatt, serviceUuid, characteristicUuid)
        if (gatt == null || characteristic == null) {
            completion(Result.failure(Exception("Characteristic not found")))
            return
        }

        val writeType = if (characteristic.properties and BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE != 0) {
            BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
        } else {
            BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
        }

        val key = "$addr:$serviceUuid:$characteristicUuid".lowercase()
        var transfer: Transfer? = null
        if (writeType == BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT) {
            writeCompletions[key] = { result ->
                if (result.isFailure) {
                    transfer?.let { transferPriority.release(addr, gatt, it) }
                    ringReadDiagnostics.rejected(addr, gatt, characteristicUuid, data)
                }
                completion(result)
            }
        }

        enqueueCommand(gatt) {
            transfer = startTransferWrite(addr, gatt, serviceUuid.lowercase(), characteristicUuid.lowercase(), data)
            ringReadDiagnostics.requested(addr, gatt, characteristicUuid, data)
            @Suppress("deprecation")
            val success = if (Build.VERSION.SDK_INT >= 33) {
                val result = gatt.writeCharacteristic(characteristic, data, writeType)
                if (result != BluetoothStatusCodes.SUCCESS) {
                    Log.e(TAG, "writeCharacteristic returned $result for $key")
                }
                result == BluetoothStatusCodes.SUCCESS
            } else {
                characteristic.value = data
                characteristic.writeType = writeType
                gatt.writeCharacteristic(characteristic)
            }
            if (!success) {
                transfer?.let { transferPriority.release(addr, gatt, it) }
                Log.e(TAG, "writeCharacteristic failed for $key")
                ringReadDiagnostics.rejected(addr, gatt, characteristicUuid, data)
                writeCompletions.remove(key)?.invoke(Result.failure(Exception("Write request rejected")))
                completeCommand()
            } else if (writeType == BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE) {
                completeCommand()
            }
        }

        if (writeType == BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE) {
            completion(Result.success(Unit))
        }
    }

    internal val cccdReconnectPolicy = CccdReconnectPolicy(
        budget = CCCD_TIMEOUT_RECONNECT_BUDGET,
        loadTimeouts = { application.getSharedPreferences("cccd_recovery", Application.MODE_PRIVATE).getInt(it, 0) },
        saveTimeouts = { address, count ->
            application.getSharedPreferences("cccd_recovery", Application.MODE_PRIVATE)
                .edit().putInt(address, count).commit()
        },
    )

    internal val discoveryReconnectPolicy = DiscoveryReconnectPolicy()

    private val cccdWrites = CccdWriteCoordinator<BluetoothGatt, BluetoothGattDescriptor>(
        isConnected = { connectedGatts[it.device.address.uppercase()] === it },
        ownsCommand = { ownsCommand(it) },
        scheduleTimeout = { mainHandler.postDelayed(it, CCCD_ACK_TIMEOUT_MS) },
        cancelTimeout = { mainHandler.removeCallbacks(it) },
        completeCommand = { completeCommand(it) },
        retireConnection = { retireGatt(it, "CCCD ACK timed out", CCCD_TIMEOUT_STATUS) },
        onAcknowledged = {
            val addr = it.device.address.uppercase()
            if (cccdReconnectPolicy.onAcknowledged(addr)) flutterApi?.onCaptureHealth(addr, "null") {}
        },
    )

    fun subscribeCharacteristic(address: String, serviceUuid: String, characteristicUuid: String,
                                completion: (Result<Unit>) -> Unit = {}) {
        mainHandler.post {
            try {
                enqueueDescriptorWrite(address, serviceUuid, characteristicUuid, true, completion)
            } catch (e: Exception) {
                completion(Result.failure(e))
            }
        }
    }

    fun unsubscribeCharacteristic(address: String, serviceUuid: String, characteristicUuid: String) {
        audioBatches.flushStream(address.uppercase(), BleAudioBatches.Stream(serviceUuid.lowercase(), characteristicUuid.lowercase()))
        mainHandler.post {
            try {
                enqueueDescriptorWrite(address, serviceUuid, characteristicUuid, false) {}
            } catch (e: Exception) {
                Log.w(TAG, "Notification disable failed: ${e.message}")
            }
        }
    }

    private fun enqueueDescriptorWrite(address: String, serviceUuid: String, characteristicUuid: String,
                                       enabled: Boolean, completion: (Result<Unit>) -> Unit) {
        val gatt = connectedGatts[address.uppercase()]
        val characteristic = findCharacteristic(gatt, serviceUuid, characteristicUuid)
        val descriptor = characteristic?.getDescriptor(CCCD_UUID)
        if (gatt == null || characteristic == null || descriptor == null) {
            completion(Result.failure(IllegalStateException("Notification characteristic or CCCD not found")))
            return
        }
        lateinit var write: CccdWriteCoordinator.Write<BluetoothGatt, BluetoothGattDescriptor>
        val addr = address.uppercase()
        val stream = BleAudioBatches.Stream(serviceUuid.lowercase(), characteristicUuid.lowercase())
        val complete = { result: Result<Unit> ->
            if (!enabled) audioBatches.flushStream(addr, stream)
            if (!enabled || result.isFailure) {
                if (stream.characteristic == RingReadDiagnostics.CHARACTERISTIC) {
                    transferPriority.release(addr, gatt, Transfer.RING)
                    transferPriority.release(addr, gatt, Transfer.STORAGE)
                }
                if (stream.service == OTA_SERVICE) transferPriority.release(addr, gatt, Transfer.OTA)
            }
            completion(result)
        }
        val command = Runnable {
            cccdWrites.start(write) {
                if (!enabled) audioBatches.flushStream(addr, stream)
                gatt.setCharacteristicNotification(characteristic, enabled) &&
                    writeDescriptorCompat(gatt, descriptor, if (enabled)
                        BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE else BluetoothGattDescriptor.DISABLE_NOTIFICATION_VALUE)
            }
        }
        write = cccdWrites.register(gatt, descriptor, command, complete)
        enqueueCommand(command, gatt)
    }

    /** Ends the current link [gatt] whose state is ambiguous; false when it is not current. */
    private fun retireGatt(gatt: BluetoothGatt, reason: String, status: Int): Boolean {
        val addr = gatt.device.address.uppercase()
        if (!connectedGatts.remove(addr, gatt)) return false
        Log.w(TAG, "$reason for $addr; retiring GATT")
        cleanupLink(addr, gatt)
        try { gatt.disconnect() } catch (e: Exception) { Log.w(TAG, "GATT disconnect failed: ${e.message}") }
        try { gatt.close() } catch (e: Exception) { Log.w(TAG, "GATT close failed: ${e.message}") }
        // The managed service retains reconnect policy, including user-disconnect guards.
        connectionListener?.onGattDisconnected(addr, gatt.hashCode(), status)
        return true
    }

    private val discoveryFailureRetire = DiscoveryFailureRetire<BluetoothGatt>(
        releaseTrackedLink = { gatt -> connectedGatts.remove(gatt.device.address.uppercase(), gatt) },
        cleanupLink = { gatt, address -> cleanupLink(address, gatt) },
        disconnectLink = { it.disconnect() },
        closeLink = { it.close() },
        onTeardownError = { stage, e -> Log.w(TAG, "Discovery retire $stage failed: ${e.message}") },
        notifyDisconnected = { addr, gattHash, status ->
            // Arm the retirement marker before notifying: the service consumes it while
            // handling this disconnect and backs its retry off instead of looping at 3 s.
            discoveryReconnectPolicy.onDiscoveryRetirement(addr)
            // The managed service retains reconnect policy, including user-disconnect guards.
            connectionListener?.onGattDisconnected(addr, gattHash, status)
        },
    )

    // ── Bulk transfer priority ──

    private fun requestConnectionPriority(gatt: BluetoothGatt, high: Boolean): Boolean {
        val priority = if (high) BluetoothGatt.CONNECTION_PRIORITY_HIGH else BluetoothGatt.CONNECTION_PRIORITY_BALANCED
        return try {
            gatt.requestConnectionPriority(priority).also {
                if (!it) Log.w(TAG, "Connection priority request rejected (high=$high)")
            }
        } catch (e: SecurityException) {
            Log.w(TAG, "Connection priority permission lost", e)
            false
        }
    }

    private fun startTransferWrite(
        address: String, gatt: BluetoothGatt, service: String, characteristic: String, value: ByteArray,
    ): Transfer? {
        val opcode = value.firstOrNull()?.toInt() ?: return null
        val transfer = when {
            characteristic == RingReadDiagnostics.CHARACTERISTIC -> when {
                opcode == 0x11 && (value.size == 9 || value.size == 13) -> Transfer.RING
                (opcode == 0x00 || opcode == 0x11) && value.size == 6 -> Transfer.STORAGE
                opcode == 0x03 -> {
                    transferPriority.release(address, gatt, Transfer.RING)
                    transferPriority.release(address, gatt, Transfer.STORAGE)
                    return null
                }
                else -> return null
            }
            service == OTA_SERVICE && characteristic == OTA_CONTROL && opcode == 0x02 -> Transfer.OTA
            service == OTA_SERVICE && characteristic == OTA_CONTROL && opcode == 0x03 -> {
                transferPriority.release(address, gatt, Transfer.OTA)
                return null
            }
            service == OTA_SERVICE && characteristic == OTA_DATA -> Transfer.OTA
            else -> return null
        }
        transferPriority.renew(address, gatt, transfer)
        return transfer
    }

    private fun observeTransferNotification(
        address: String, gatt: BluetoothGatt, service: String, characteristic: String, value: ByteArray,
    ) {
        if (value.isEmpty()) return
        val opcode = value[0].toInt() and 0xFF
        if (characteristic == RingReadDiagnostics.CHARACTERISTIC) {
            // DONE/failed READ are protocol boundaries for ring only. Legacy file
            // packets share the characteristic and can start with the same byte.
            val ring = when {
                opcode == 0x04 && value.size == 10 -> {
                    transferPriority.release(address, gatt, Transfer.RING)
                    false
                }
                opcode == 0x01 && value.size == 2 && value[1] != 0.toByte() -> {
                    transferPriority.release(address, gatt, Transfer.RING)
                    false
                }
                opcode == 0x03 || opcode == 0x05 -> transferPriority.progress(address, gatt, Transfer.RING)
                else -> false
            }
            val storage = if (value.size == 1 && opcode != 0) {
                transferPriority.release(address, gatt, Transfer.STORAGE)
                false
            } else {
                value.size > 2 && transferPriority.progress(address, gatt, Transfer.STORAGE)
            }
            if (ring || storage) SyncTransferForegroundService.onBleTransferProgress()
        } else if (service == OTA_SERVICE && characteristic == OTA_DATA) {
            if (opcode in OTA_TERMINAL_STATUSES) transferPriority.release(address, gatt, Transfer.OTA)
            else transferPriority.progress(address, gatt, Transfer.OTA)
        }
    }

    // ── RSSI diagnostics ──

    @Synchronized
    fun startRssiKeepAlive(address: String) {
        val addr = address.uppercase()
        val gatt = connectedGatts[addr] ?: return
        if (!servicesDiscoveredFor.contains(addr)) return
        if (backgroundRssiGatingEnabled && (!isRssiStreamingEnabled || diagnosticsRssiAddress != addr)) return
        if (rssiTimers.containsKey(addr)) return
        val task = object : Runnable {
            override fun run() {
                synchronized(this@OmiBleManager) {
                    if (rssiTimers[addr] !== this || connectedGatts[addr] !== gatt) return
                    readRssi(gatt)
                    mainHandler.postDelayed(this, rssiKeepAliveInterval)
                }
            }
        }
        rssiTimers[addr] = task
        mainHandler.postDelayed(task, rssiKeepAliveInterval)
    }

    @Synchronized
    fun sampleRssi(address: String) {
        val addr = address.uppercase()
        if (isRssiStreamingEnabled) {
            val previous = diagnosticsRssiAddress
            if (backgroundRssiGatingEnabled && previous != null && previous != addr) stopRssiTimer(previous)
            diagnosticsRssiAddress = addr
        }
        if (!servicesDiscoveredFor.contains(addr)) return
        connectedGatts[addr]?.let(::readRssi)
        startRssiKeepAlive(addr)
    }

    private fun readRssi(gatt: BluetoothGatt) {
        try {
            gatt.readRemoteRssi()
        } catch (e: SecurityException) {
            Log.w(TAG, "RSSI permission lost", e)
        }
    }

    private fun stopRssiTimer(address: String) {
        rssiTimers.remove(address)?.let { mainHandler.removeCallbacks(it) }
    }

    @Synchronized
    fun stopRssiKeepAlive() {
        rssiTimers.values.forEach { mainHandler.removeCallbacks(it) }
        rssiTimers.clear()
    }

    // ── State & utility ──

    fun getBluetoothState(): String {
        val adapter = bluetoothAdapter ?: return "unsupported"
        return bluetoothStateFrom(adapter.state)
    }

    private fun bluetoothStateFrom(state: Int): String {
        return when (state) {
            BluetoothAdapter.STATE_ON -> "on"
            BluetoothAdapter.STATE_OFF -> "off"
            BluetoothAdapter.STATE_TURNING_ON -> "resetting"
            BluetoothAdapter.STATE_TURNING_OFF -> "resetting"
            else -> "unknown"
        }
    }

    // ── Command queue ──

    /** Queues [command]; with an [owner], teardown of that link drops it. */
    @Synchronized
    fun enqueueCommand(command: Runnable, owner: BluetoothGatt? = null) {
        if (owner != null) commandOwners[command] = owner
        gattQueue.add(command)
        processNextCommand()
    }

    fun enqueueCommand(owner: BluetoothGatt, command: () -> Unit) = enqueueCommand(Runnable(command), owner)

    /** A settled operation's command leaves the queue; one already running gives way when it runs. */
    @Synchronized
    private fun dropQueuedCommand(command: Runnable) {
        if (ownsCommand(command)) return
        if (gattQueue.remove(command)) commandOwners.remove(command)
    }

    /** Drops every queued command of [gatt]; another link's commands keep their place. */
    @Synchronized
    private fun dropCommands(gatt: BluetoothGatt) {
        val owned = commandOwners.entries.filter { it.value === gatt }.map { it.key }
        if (owned.isEmpty()) return
        val head = gattQueue.peek()
        for (command in owned) {
            gattQueue.remove(command)
            commandOwners.remove(command)
        }
        if (head != null && owned.any { it === head }) {
            isProcessingCommand = false
            processNextCommand()
        }
    }

    @Synchronized
    private fun processNextCommand() {
        if (isProcessingCommand) return
        val cmd = gattQueue.peek() ?: return
        isProcessingCommand = true
        try {
            mainHandler.post {
                if (ownsCommand(cmd)) cmd.run()
            }
        } catch (e: Exception) {
            Log.e(TAG, "Error posting command: ${e.message}")
            completeCommand(cmd)
        }
    }

    @Synchronized
    private fun ownsCommand(command: Runnable): Boolean =
        isProcessingCommand && gattQueue.peek() === command

    @Synchronized
    private fun completeCommand(command: Runnable) {
        if (ownsCommand(command)) advanceCommand()
    }

    @Synchronized
    fun completeCommand() {
        val head = gattQueue.peek() ?: return
        // An unrelated callback cannot release a CCCD, read, or MTU owner.
        val owned = synchronized(opLock) {
            activeRead?.command === head || activeMtuRequest?.command === head
        }
        if (!owned && !cccdWrites.tracksCommand(head)) advanceCommand()
    }

    private fun advanceCommand() {
        gattQueue.poll()?.let { commandOwners.remove(it) }
        isProcessingCommand = false
        processNextCommand()
    }

    private fun findCharacteristic(gatt: BluetoothGatt?, serviceUuid: String, characteristicUuid: String): BluetoothGattCharacteristic? {
        val service = gatt?.getService(UUID.fromString(serviceUuid)) ?: return null
        return service.getCharacteristic(UUID.fromString(characteristicUuid))
    }

    @Suppress("deprecation")
    private fun writeDescriptorCompat(gatt: BluetoothGatt, descriptor: BluetoothGattDescriptor, value: ByteArray): Boolean {
        val success = if (Build.VERSION.SDK_INT >= 33) {
            gatt.writeDescriptor(descriptor, value) == BluetoothStatusCodes.SUCCESS
        } else {
            descriptor.value = value
            gatt.writeDescriptor(descriptor)
        }
        if (!success) {
            Log.e(TAG, "writeDescriptor failed for ${descriptor.uuid}")
        }
        return success
    }

    fun cleanupPeripheral(address: String) {
        val addr = address.uppercase()
        cleanupLink(addr, connectedGatts[addr])
    }

    /**
     * Ends the work of one link: its queued commands, reads, MTU exchange and CCCD
     * writes. Another device's work, and a replacement link's, keep their place.
     */
    private fun cleanupLink(addr: String, gatt: BluetoothGatt?) {
        // Clear ownership before callbacks can enqueue work for a replacement link.
        if (gatt != null) dropCommands(gatt)
        audioBatches.end(addr, gatt)
        transferPriority.end(addr, gatt)
        servicesDiscoveredFor.remove(addr)
        synchronized(this) { stopRssiTimer(addr) }
        // Only this peripheral's bond wait and timeout end; another device's continues.
        finishBond(addr, BondOutcome.DISCONNECTED)
        cancelBondTimeoutsFor(addr)

        fun ended(opGatt: BluetoothGatt, opAddress: String) = if (gatt != null) opGatt === gatt else opAddress == addr
        val readsToFail: List<ActiveGattRead>
        val mtusToFail: List<ActiveMtuRequest>
        synchronized(opLock) {
            readsToFail = pendingReads.filter { ended(it.gatt, it.address) }
            mtusToFail = pendingMtuRequests.filter { ended(it.gatt, it.address) }
            if (gatt != null) mtuLinks.remove(gatt)
        }
        readsToFail.forEach { settleRead(it, Result.failure(Exception("Peripheral disconnected")), releaseCommand = false) }
        mtusToFail.forEach { settleMtu(it, Result.failure(Exception("Peripheral disconnected")), releaseCommand = false) }

        for (key in writeCompletions.keys().toList().filter { it.startsWith(addr.lowercase()) }) {
            writeCompletions.remove(key)?.invoke(Result.failure(Exception("Peripheral disconnected")))
        }

        if (gatt != null) cccdWrites.failConnection(gatt, Exception("Peripheral disconnected"))
    }

    // ── Battery history ──

    private fun batteryHistoryKey(address: String) = "battery_history_${address.uppercase()}"

    fun retireDeviceHealth() {
        batteryHistoryRecorder.retire()
        chargingState.clear()
        lastAudioNotification.clear()
        // An identity change may leave a live link in place. Bind it afresh,
        // without carrying any prior audio observation into the new identity.
        connectedGatts.forEach { (addr, gatt) -> lastAudioNotification.begin(addr, gatt) }
    }

    private val batteryHistoryRecorder by lazy {
        val prefs = application.getSharedPreferences(PREFS_BATTERY, Context.MODE_PRIVATE)
        BatteryHistoryRecorder(
            read = { key -> prefs.getString(key, "[]") ?: "[]" },
            write = { key, value -> if (DeviceHealthPersistence.enabled(application)) prefs.edit().putString(key, value).commit() },
        )
    }

    @Synchronized
    private fun persistBatteryReading(address: String, level: Int) {
        synchronized(DeviceHealthPersistence) {
            if (!DeviceHealthPersistence.enabled(application)) return
            batteryHistoryRecorder.record(batteryHistoryKey(address), level, System.currentTimeMillis(), chargingState[address.uppercase()],
                DeviceHealthPersistence.build(application),
                application.getSharedPreferences("ble_diagnostics", Context.MODE_PRIVATE).getString("observed_firmware_${address.uppercase()}", null), DeviceHealthPersistence.epoch(application))
        }
    }

    @Synchronized
    fun recordChargingState(address: String, charging: Boolean) {
        synchronized(DeviceHealthPersistence) {
            if (!DeviceHealthPersistence.enabled(application)) return
            val addr = address.uppercase()
            chargingState[addr] = charging
            batteryHistoryRecorder.backfillCharging(batteryHistoryKey(addr), charging)
        }
    }

    fun getBatteryHistory(address: String): List<BleBatteryPoint> {
        val prefs = application.getSharedPreferences(PREFS_BATTERY, Context.MODE_PRIVATE)
        val key = batteryHistoryKey(address)
        val historyJson = prefs.getString(key, "[]") ?: "[]"
        val history = try { org.json.JSONArray(historyJson) } catch (_: Exception) { return emptyList() }

        val now = System.currentTimeMillis()
        val cutoff = now - BatteryHistoryRecorder.RETENTION_MS
        val result = mutableListOf<BleBatteryPoint>()
        for (i in 0 until history.length()) {
            val obj = history.getJSONObject(i)
            val ts = obj.getLong("ts")
            if (ts >= cutoff) {
                result.add(BleBatteryPoint(timestamp = ts, level = obj.getInt("level").toLong()))
            }
        }
        return result
    }

    // ── GATT callback factory ──

    private fun dispatchGattCallback(gatt: BluetoothGatt, callback: () -> Unit) {
        mainHandler.post {
            if (connectedGatts[gatt.device.address.uppercase()] !== gatt) return@post
            callback()
        }
    }

    internal fun createGattCallback() = object : BluetoothGattCallback() {

        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) = dispatchGattCallback(gatt) {
            val address = gatt.device.address.uppercase()
            Log.i(TAG, "onConnectionStateChange: address=$address, status=$status, newState=$newState")

            when (newState) {
                BluetoothProfile.STATE_CONNECTED -> {
                    Log.i(TAG, "Connected to $address, discovering services")
                    connectedGatts[address] = gatt
                    audioBatches.begin(address, gatt)
                    lastRssi.remove(address)
                    rssiHistory.remove(address)
                    lastAudioNotification.begin(address, gatt)
                    ringReadDiagnostics.connected(address, gatt)

                    // Discover services
                    enqueueCommand(gatt) {
                        if (!gatt.discoverServices()) {
                            Log.e(TAG, "discoverServices returned false for $address")
                            completeCommand()
                        }
                    }

                    // Notify the connection owner
                    connectionListener?.onGattConnected(address, gatt)
                }
                BluetoothProfile.STATE_DISCONNECTED -> {
                    Log.i(TAG, "Disconnected from $address (status=$status, gattHash=${gatt.hashCode()})")
                    cleanupLink(address, gatt)

                    // Notify the connection owner with GATT hash for stale callback rejection
                    connectionListener?.onGattDisconnected(address, gatt.hashCode(), status)
                }
            }
        }

        override fun onMtuChanged(gatt: BluetoothGatt, mtu: Int, status: Int) = dispatchGattCallback(gatt) {
            val address = gatt.device.address.uppercase()
            val op = synchronized(opLock) {
                val current = activeMtuRequest
                if (current != null && current.gatt === gatt && !current.settled && ownsCommand(current.command)) {
                    current
                } else {
                    null
                }
            }
            if (op == null) {
                Log.w(TAG, "Ignoring unmatched onMtuChanged for $address (mtu=$mtu, status=$status)")
                return@dispatchGattCallback
            }
            if (status != BluetoothGatt.GATT_SUCCESS) {
                Log.e(TAG, "MTU request failed for $address (status=$status)")
                settleMtu(op, Result.failure(Exception("MTU request failed with status $status")), releaseCommand = true)
            } else {
                Log.i(TAG, "MTU changed to $mtu for $address")
                settleMtu(op, Result.success(mtu), releaseCommand = true)
            }
            connectionListener?.onMtuChanged(address, mtu, status)
        }

        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) = dispatchGattCallback(gatt) {
            val address = gatt.device.address.uppercase()

            if (servicesDiscoveredFor.contains(address)) {
                Log.i(TAG, "Ignoring duplicate onServicesDiscovered for $address")
                completeCommand()
                return@dispatchGattCallback
            }

            Log.i(TAG, "Services discovered for $address (status=$status)")

            if (status != BluetoothGatt.GATT_SUCCESS) {
                Log.e(TAG, "Service discovery failed for $address (status=$status)")
                completeCommand()
                // A connected link whose service discovery failed never delivers
                // onConnectionStateChange(STATE_DISCONNECTED), so the managed service
                // sees no disconnect to retry from (#19453). Retire the unusable link so
                // its existing disconnect path resumes saved reconnect (iOS: #23872).
                discoveryFailureRetire.onDiscoveryFailed(gatt, address, gatt.hashCode(), status)
                return@dispatchGattCallback
            }

            val services = gatt.services ?: run {
                completeCommand()
                return@dispatchGattCallback
            }
            val bleServices = services.map { svc ->
                BleService(
                    uuid = svc.uuid.toString().lowercase(),
                    characteristicUuids = svc.characteristics?.map { it.uuid.toString().lowercase() } ?: emptyList()
                )
            }

            servicesDiscoveredFor.add(address)
            discoveryReconnectPolicy.onDiscoverySucceeded(address)

            transferPriority.begin(address, gatt)
            readRssi(gatt)
            startRssiKeepAlive(address)

            completeCommand()

            connectionListener?.onGattServicesDiscovered(address, bleServices)
        }

        override fun onCharacteristicChanged(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, value: ByteArray) {
            if (connectedGatts[gatt.device.address.uppercase()] !== gatt) return
            val address = gatt.device.address.uppercase()
            val serviceUuid = uuidText.lower(characteristic.service.uuid)
            val charUuid = uuidText.lower(characteristic.uuid)
            if (charUuid == OMI_AUDIO && value.isNotEmpty()) {
                // Epoch is captured here, before the persistence lock, so a callback
                // that blocks across identity retirement cannot record into the next one.
                recordAudioNotification(address, gatt, DeviceHealthPersistence.epoch(application), SystemClock.elapsedRealtime())
            }

            if (characteristic.uuid == BATTERY_LEVEL_CHAR_UUID && value.isNotEmpty()) {
                persistBatteryReading(address, value[0].toInt() and 0xFF)
            }

            ringReadDiagnostics.received(address, gatt, charUuid, value, SystemClock.elapsedRealtime())
            characteristicValueListener?.onCharacteristicValue(address, serviceUuid, charUuid, value.copyOf())
            observeTransferNotification(address, gatt, serviceUuid, charUuid, value)
            if (!isFlutterAlive) return
            val api = flutterApi ?: return
            if (bleAudioBatchingEnabled && (charUuid in liveAudioCharacteristics || charUuid == PLAUD_NOTIFY)) {
                // Plaud shares its notification characteristic between audio and command replies.
                val batchable = charUuid != PLAUD_NOTIFY || value.firstOrNull() == 2.toByte()
                audioBatches.append(address, gatt, api, BleAudioBatches.Stream(serviceUuid, charUuid), value, batchable) {
                    isFlutterAlive && flutterApi === api
                }
            } else {
                mainHandler.post {
                    if (connectedGatts[address] === gatt && flutterApi === api) {
                        api.onCharacteristicValueUpdated(address, serviceUuid, charUuid, value) {}
                    }
                }
            }
        }

        // Deprecated overload called on Android < 13 (API < 33)
        @Suppress("deprecation")
        override fun onCharacteristicChanged(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic) {
            onCharacteristicChanged(gatt, characteristic, characteristic.value?.copyOf() ?: return)
        }

        override fun onCharacteristicRead(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, value: ByteArray, status: Int) = dispatchGattCallback(gatt) {
            val address = gatt.device.address.uppercase()
            val serviceUuid = characteristic.service.uuid.toString().lowercase()
            val charUuid = characteristic.uuid.toString().lowercase()

            val op = synchronized(opLock) {
                val current = activeRead
                if (current != null &&
                    current.gatt === gatt &&
                    current.serviceUuid == serviceUuid &&
                    current.characteristicUuid == charUuid &&
                    !current.settled &&
                    ownsCommand(current.command)
                ) {
                    current
                } else {
                    null
                }
            }
            if (op == null) {
                Log.w(TAG, "Ignoring unmatched onCharacteristicRead for $address:$charUuid (status=$status)")
                return@dispatchGattCallback
            }
            if (status == BluetoothGatt.GATT_SUCCESS) {
                if (charUuid == "00002a26-0000-1000-8000-00805f9b34fb") {
                    application.getSharedPreferences("ble_diagnostics", Context.MODE_PRIVATE).edit()
                        .putString("observed_firmware_$address", value.toString(Charsets.UTF_8)).apply()
                }
                settleRead(op, Result.success(value), releaseCommand = true)
            } else {
                settleRead(op, Result.failure(Exception("Read failed with status $status")), releaseCommand = true)
            }
        }

        // Deprecated overload called on Android < 13 (API < 33)
        @Suppress("deprecation")
        override fun onCharacteristicRead(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int) {
            onCharacteristicRead(gatt, characteristic, characteristic.value ?: ByteArray(0), status)
        }

        override fun onCharacteristicWrite(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int) = dispatchGattCallback(gatt) {
            val address = gatt.device.address.uppercase()
            val serviceUuid = characteristic.service.uuid.toString().lowercase()
            val charUuid = characteristic.uuid.toString().lowercase()
            val key = "$address:$serviceUuid:$charUuid".lowercase()

            val completion = writeCompletions.remove(key)
            if (status == BluetoothGatt.GATT_SUCCESS) {
                completion?.invoke(Result.success(Unit))
            } else {
                completion?.invoke(Result.failure(Exception("Write failed with status $status")))
            }

            completeCommand()
        }

        override fun onDescriptorWrite(gatt: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) = dispatchGattCallback(gatt) {
            cccdWrites.onDescriptorWrite(gatt, descriptor,
                if (status == BluetoothGatt.GATT_SUCCESS) Result.success(Unit)
                else Result.failure(IllegalStateException("CCCD write failed: $status")))
        }

        override fun onReadRemoteRssi(gatt: BluetoothGatt, rssi: Int, status: Int) = dispatchGattCallback(gatt) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                Log.w(TAG, "RSSI read failed: status=$status for ${gatt.device.address}")
                return@dispatchGattCallback
            }
            val address = gatt.device.address.uppercase()
            lastRssi[address] = rssi
            val deque = rssiHistory.getOrPut(address) { java.util.ArrayDeque() }
            synchronized(deque) {
                deque.addLast(Pair(System.currentTimeMillis(), rssi))
                while (deque.size > RSSI_HISTORY_LIMIT) deque.removeFirst()
            }
            synchronized(this@OmiBleManager) {
                if (isRssiStreamingEnabled && diagnosticsRssiAddress == address) {
                    flutterApi?.onRssiUpdate(address, rssi.toLong()) {}
                }
            }
        }
    }
}

internal enum class FirmwareReadOutcome { ATTEMPTED, SUCCEEDED, TIMEOUT, REJECTED, UNSUPPORTED, SKIPPED }

/** Only the current GATT object may lend its monotonic audio age to an event. */
internal class GenerationAudioAge<T : Any> {
    private val samples = mutableMapOf<String, Pair<T, Long?>>()
    @Synchronized fun begin(address: String, generation: T) { samples[address] = generation to null }
    @Synchronized fun record(address: String, generation: T, atMs: Long) {
        // A delayed callback may neither replace a newer generation's sample
        // nor recreate an observation after its GATT object has been closed.
        if (samples[address]?.first === generation) samples[address] = generation to atMs
    }
    @Synchronized fun ageMs(address: String, generation: T, nowMs: Long): Long? = samples[address]?.let {
        val atMs = it.second
        if (it.first === generation && atMs != null && nowMs >= atMs) nowMs - atMs else null
    }
    @Synchronized fun forget(address: String) { samples.remove(address) }
    @Synchronized fun clear() { samples.clear() }
}
