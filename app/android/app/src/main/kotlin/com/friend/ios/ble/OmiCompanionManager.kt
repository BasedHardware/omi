package com.friend.ios.ble


import android.app.Activity
import android.bluetooth.le.ScanFilter
import android.companion.*
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import android.util.Log
import androidx.core.content.ContextCompat

/**
 * Wraps CompanionDeviceManager for BLE device association and presence observation.
 * This enables system-level device presence detection — no polling needed.
 *
 * Handles pairing via CompanionDeviceManager and presence observation.
 */
class OmiCompanionManager(
    private val context: Context,
    private val getActivity: () -> Activity?
) {
    companion object {
        private const val TAG = "OmiBle.CompanionMgr"
        const val COMPANION_REQUEST_CODE = 42

        /** Longer than the system's own device search, so it only ends one that never answers. */
        internal const val DISCOVERY_TIMEOUT_MS = 30_000L
    }

    private val companionDeviceManager =
        context.getSystemService(Context.COMPANION_DEVICE_SERVICE) as CompanionDeviceManager

    private var endSearch: (reason: String) -> Unit = {}

    /** Ends a search that is still running; its late chooser stays closed. */
    fun cancelSearch() = endSearch("activity_destroyed")

    /**
     * Start association flow — scans for BLE devices and shows system chooser UI.
     * Optionally filters by a service UUID (e.g., Omi service UUID).
     *
     * [onEnded] runs at most once, and only when no chooser result will come: the search failed or
     * never answered, or the chooser could not open. Otherwise the answer is [onActivityResult].
     */
    fun associate(deviceAddress: String? = null, serviceUuid: String? = null, onEnded: () -> Unit) {
        val handler = Handler(Looper.getMainLooper())
        var searching = true
        fun end(reason: String) {
            if (!searching) return
            searching = false
            handler.removeCallbacksAndMessages(null)
            Log.w(TAG, "associate() ended without a chooser: $reason")
            onEnded()
        }
        endSearch = ::end
        val callback = object : CompanionDeviceManager.Callback() {
            override fun onDeviceFound(chooserLauncher: android.content.IntentSender) {
                // The caller has moved on; a late chooser would open over whatever is on screen.
                if (!searching) return
                Log.d(TAG, "onDeviceFound → launching chooser")
                if (!launchChooser(chooserLauncher)) return end("chooser_not_opened")
                searching = false
                handler.removeCallbacksAndMessages(null)
            }

            override fun onFailure(error: CharSequence?) = end("failed: $error")
        }
        handler.postDelayed({ end("no_answer") }, DISCOVERY_TIMEOUT_MS)
        try {
            requestAssociation(deviceAddress, serviceUuid, callback, handler)
        } catch (e: Exception) {
            end("refused: ${e.message}")
        }
    }

    private fun requestAssociation(
        deviceAddress: String?,
        serviceUuid: String?,
        callback: CompanionDeviceManager.Callback,
        handler: Handler,
    ) {
        disassociateAll()

        val requestBuilder = AssociationRequest.Builder()
            .setSingleDevice(deviceAddress != null) // Single device if we know the address

        val filterBuilder = BluetoothLeDeviceFilter.Builder()
        val scanFilterBuilder = ScanFilter.Builder()
        var hasScanFilter = false

        if (deviceAddress != null) {
            try {
                scanFilterBuilder.setDeviceAddress(deviceAddress)
                hasScanFilter = true
            } catch (e: Exception) {
                Log.w(TAG, "Invalid device address for filter: $deviceAddress, ${e.message}")
            }
        }

        if (serviceUuid != null) {
            try {
                scanFilterBuilder.setServiceUuid(ParcelUuid.fromString(serviceUuid))
                hasScanFilter = true
            } catch (e: Exception) {
                Log.w(TAG, "Invalid service UUID for filter: $serviceUuid, ${e.message}")
            }
        }

        if (hasScanFilter) {
            filterBuilder.setScanFilter(scanFilterBuilder.build())
        }

        requestBuilder.addDeviceFilter(filterBuilder.build())

        val request = requestBuilder.build()

        Log.d(TAG, "Calling CompanionDeviceManager.associate")
        if (Build.VERSION.SDK_INT >= 33) {
            companionDeviceManager.associate(request, ContextCompat.getMainExecutor(context), callback)
        } else {
            @Suppress("deprecation")
            companionDeviceManager.associate(request, callback, handler)
        }
    }

    private fun launchChooser(chooserLauncher: android.content.IntentSender): Boolean {
        val activity = getActivity()
        if (activity == null) {
            Log.e(TAG, "Cannot launch chooser: activity is null")
            return false
        }
        return try {
            activity.startIntentSenderForResult(
                chooserLauncher, COMPANION_REQUEST_CODE,
                null, 0, 0, 0
            )
            true
        } catch (e: Exception) {
            Log.e(TAG, "Failed to start chooser", e)
            false
        }
    }

    /**
     * Handle activity result from the chooser.
     * Returns the selected device MAC address, or null.
     */
    fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?): String? {
        if (requestCode != COMPANION_REQUEST_CODE) return null
        if (resultCode != Activity.RESULT_OK) return null

        @Suppress("deprecation")
        val scanResult = data?.getParcelableExtra<android.bluetooth.le.ScanResult>(
            CompanionDeviceManager.EXTRA_DEVICE
        ) ?: return null

        val address = scanResult.device.address
        Log.d(TAG, "Selected device: $address")

        startObserving()
        return address
    }

    @Suppress("deprecation")
    fun getAssociations(): List<String> = companionDeviceManager.associations

    fun getMacAddresses(): List<String> {
        return if (Build.VERSION.SDK_INT >= 33) {
            companionDeviceManager.myAssociations.mapNotNull {
                it.deviceMacAddress?.toString()
            }
        } else {
            @Suppress("deprecation")
            companionDeviceManager.associations
        }
    }

    fun disassociate(idOrAddress: String) {
        try {
            companionDeviceManager.disassociate(idOrAddress)
        } catch (e: Exception) {
            Log.w(TAG, "disassociate failed: ${e.message}")
        }
    }

    fun disassociateAll() {
        getAssociations().forEach { disassociate(it) }
    }

    /**
     * Start observing device presence for the most recent association.
     * This enables BleCompanionService to receive appear/disappear callbacks.
     * Requires API 33+ (startObservingDevicePresence). On older APIs, auto-reconnect
     * relies on autoConnect=true GATT and ForegroundService.
     */
    @Suppress("deprecation")
    fun startObserving() {
        if (Build.VERSION.SDK_INT < 33) {
            Log.d(TAG, "startObserving: skipped (API ${Build.VERSION.SDK_INT} < 33)")
            return
        }
        stopObserving()
        val associations = companionDeviceManager.myAssociations
        if (associations.isEmpty()) return

        val association = associations.last()

        if (Build.VERSION.SDK_INT >= 36) {
            try {
                val request = ObservingDevicePresenceRequest.Builder()
                    .setAssociationId(association.id)
                    .build()
                companionDeviceManager.startObservingDevicePresence(request)
                Log.d(TAG, "Observing device presence (API 36+) for association ${association.id}")
            } catch (e: Exception) {
                Log.w(TAG, "startObserving (API 36+) failed: ${e.message}")
            }
        } else {
            val mac = association.deviceMacAddress
            if (mac != null) {
                try {
                    companionDeviceManager.startObservingDevicePresence(mac.toString())
                    Log.d(TAG, "Started observing device presence for $mac")
                } catch (e: Exception) {
                    Log.w(TAG, "startObserving failed: ${e.message}")
                }
            }
        }
    }

    @Suppress("deprecation")
    fun stopObserving() {
        if (Build.VERSION.SDK_INT < 33) return
        for (association in companionDeviceManager.myAssociations) {
            try {
                if (Build.VERSION.SDK_INT >= 36) {
                    val request = ObservingDevicePresenceRequest.Builder()
                        .setAssociationId(association.id)
                        .build()
                    companionDeviceManager.stopObservingDevicePresence(request)
                } else {
                    val mac = association.deviceMacAddress
                    if (mac != null) {
                        companionDeviceManager.stopObservingDevicePresence(mac.toString())
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "stopObserving failed: ${e.message}")
            }
        }
    }
}
