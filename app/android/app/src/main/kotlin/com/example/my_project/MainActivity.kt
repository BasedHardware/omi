package com.friend.ios

import android.content.Intent
import android.content.IntentFilter
import android.content.Context
import android.location.Address
import android.location.Geocoder
import android.os.Build
import android.os.BatteryManager
import android.os.PowerManager
import android.os.SystemClock
import com.friend.ios.ble.AppUpdatedReceiver
import com.friend.ios.ble.BleHostApiImpl
import com.friend.ios.phonecalls.PhoneCallsPlugin
import com.friend.ios.ble.OmiBleForegroundService
import com.friend.ios.ble.OmiBleManager
import com.friend.ios.ble.OmiCompanionManager
import com.friend.ios.ble.stopActiveBleScanIfInitialized
import com.friend.ios.batch.CapturePolicyChannel
import com.friend.ios.batch.OmiBackgroundAudioStreamer
import com.friend.ios.sync.SyncTransferForegroundService
import com.friend.ios.sync.SyncTransferPlugin
import android.os.Bundle
import androidx.annotation.NonNull
import android.Manifest
import android.content.pm.PackageManager
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel

class MainActivity: FlutterActivity() {
    private val CHANNEL = "com.friend.ios/notifyOnKill"
    private val NATIVE_BLE_TRANSCRIPT_CHANNEL = "com.friend.ios/native_ble_transcript"
    private var bleHostApiImpl: BleHostApiImpl? = null
    private var deviceCalendarPlugin: DeviceCalendarPlugin? = null

    override fun configureFlutterEngine(@NonNull flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        PlayInstallReferrer.register(applicationContext, flutterEngine.dartExecutor.binaryMessenger)
        OmiPostHogSetup.register(this, flutterEngine.dartExecutor.binaryMessenger)
        OmiHapticsPlugin.register(applicationContext, flutterEngine)
        com.friend.ios.ondevice.OnDeviceBackgroundWorker.attach(this, flutterEngine)
        LiveWalReceiptDurabilityChannel.register(applicationContext, flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "com.omi/device_health_policy").setMethodCallHandler { call, result ->
            if (call.method != "setPolicy") { result.notImplemented() } else {
                com.friend.ios.ble.DeviceHealthPersistence.setPolicy(applicationContext,
                    call.argument<Boolean>("enabled") == true, call.argument<Number>("epoch")!!.toLong(), call.argument<Boolean>("retire") == true)
                result.success(null)
            }
        }


        com.friend.ios.ondevice.PhoneBatteryChannel.register(this, flutterEngine)
        // On-device live preview for local-preview listen sessions (display only).
        com.friend.ios.livepreview.LivePreviewPlugin.register(this, flutterEngine)

        // Register Phone Calls Plugin
        PhoneCallsPlugin.registerWith(flutterEngine, this)

        // Read-only device calendars (CalendarContract) for meeting context
        deviceCalendarPlugin = DeviceCalendarPlugin.register(flutterEngine, this)

        // Register Native BLE Pigeon APIs
        OmiBleManager.initialize(application)
        getSharedPreferences("FlutterSharedPreferences", MODE_PRIVATE)
            .edit()
            .putBoolean("flutter.nativeBleForegroundReady", false)
            .apply()
        OmiBleManager.isFlutterAlive = true
        OmiBleManager.instance.flutterApi = BleFlutterApi(flutterEngine.dartExecutor.binaryMessenger)
        val hostApi = BleHostApiImpl { this }
        hostApi.initCompanionManager(this)
        bleHostApiImpl = hostApi
        BleHostApi.setUp(flutterEngine.dartExecutor.binaryMessenger, hostApi)

        SyncTransferPlugin.register(flutterEngine, this)
        TtsMp3DecoderPlugin.register(flutterEngine)
        ChatVideoSamplerPlugin.register(flutterEngine, this)
        TtsPcmPlayerPlugin.register(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, NATIVE_BLE_TRANSCRIPT_CHANNEL).setMethodCallHandler {
            call, result ->
            if (call.method == "drain") {
                result.success(OmiBackgroundAudioStreamer.drainCachedTranscriptMessages())
            } else {
                result.notImplemented()
            }
        }

        CapturePolicyChannel.register(applicationContext, flutterEngine)

        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "com.omi/geocoder").setMethodCallHandler { call, result ->
            if (call.method != "reverseGeocode") {
                result.notImplemented()
                return@setMethodCallHandler
            }
            val lat = (call.argument<Number>("latitude"))?.toDouble()
            val lon = (call.argument<Number>("longitude"))?.toDouble()
            if (lat == null || lon == null || !Geocoder.isPresent()) {
                result.success(null)
                return@setMethodCallHandler
            }
            fun formatAddress(address: Address?): String? {
                if (address == null) return null
                val primary = address.locality ?: address.subLocality ?: address.subAdminArea
                val parts = listOfNotNull(primary, address.adminArea, address.countryCode ?: address.countryName)
                    .map { it.trim() }
                    .filter { it.isNotEmpty() }
                    .distinct()
                return if (parts.isEmpty()) null else parts.joinToString(", ")
            }
            try {
                val geocoder = Geocoder(applicationContext)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    geocoder.getFromLocation(lat, lon, 1, object : Geocoder.GeocodeListener {
                        override fun onGeocode(addresses: MutableList<Address>) {
                            runOnUiThread { result.success(formatAddress(addresses.firstOrNull())) }
                        }
                        override fun onError(errorMessage: String?) {
                            runOnUiThread { result.success(null) }
                        }
                    })
                } else {
                    Thread {
                        val label = try {
                            @Suppress("DEPRECATION")
                            formatAddress(geocoder.getFromLocation(lat, lon, 1)?.firstOrNull())
                        } catch (_: Exception) {
                            null
                        }
                        runOnUiThread { result.success(label) }
                    }.start()
                }
            } catch (_: Exception) {
                result.success(null)
            }
        }

        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler {
            call, result ->
            if(call.method == "setNotificationOnKillService"){
                 val title = call.argument<String>("title")
                val description = call.argument<String>("description")

                val serviceIntent = Intent(this, NotificationOnKillService::class.java)

                serviceIntent.putExtra("title", title)
                serviceIntent.putExtra("description", description)

                startService(serviceIntent)
                result.success(true)
            }else{
                result.notImplemented()
            }
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)

        // Handle CompanionDeviceManager chooser result
        val address = bleHostApiImpl?.onActivityResult(requestCode, resultCode, data)
        if (address != null) {
            // Device selected — start foreground service (Dart will call manageDevice)
            OmiBleForegroundService.startService(this, address, caller = "MainActivity.onActivityResult")
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        deviceCalendarPlugin?.onRequestPermissionsResult(requestCode, grantResults)
    }

    override fun onResume() {
        super.onResume()
        OmiBleManager.isAppForeground = true
        AppUpdatedReceiver.dismissNotice(this)
        OmiBleForegroundService.instance?.recordPermissionStates()
    }

    override fun onPause() {
        OmiBleManager.isAppForeground = false
        super.onPause()
    }

    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine) {
        SyncTransferPlugin.unregister(flutterEngine)
        super.cleanUpFlutterEngine(flutterEngine)
    }

    override fun onDestroy() {
        // The engine dies with the activity whether or not it is finishing, so these flags
        // must clear outside the isFinishing guard — a system-initiated destroy otherwise
        // leaves native deferring audio to an engine that is gone (issue #10847).
        // configureFlutterEngine re-arms both on the next attach.
        OmiBleManager.isFlutterAlive = false
        // Dart discovery can't run its finally block once the engine is gone.
        stopActiveBleScanIfInitialized(OmiBleManager.isInitialized) {
            OmiBleManager.instance.stopScan()
        }
        bleHostApiImpl?.onActivityDestroyed()
        // Dart owns transfer lifetime; once the engine is gone the FGS cannot
        // finish a sync and must not keep the notification/wake lock.
        SyncTransferForegroundService.stop(this)
        getSharedPreferences("FlutterSharedPreferences", MODE_PRIVATE)
            .edit()
            .putBoolean("flutter.nativeBleForegroundReady", false)
            .apply()
        OmiBleForegroundService.instance?.onFlutterEngineEnded()
        if (isFinishing) {
            // Background Mode and Transcribe Later both need the foreground service to keep
            // the device connected/capturing after a task close. With both off (default),
            // tear it down so the device disconnects when the app is closed.
            val bleServiceMustPersist = OmiBleForegroundService.isPersistentModeEnabled(this)
            if (!bleServiceMustPersist) {
                OmiBleForegroundService.stopService(this)
            }
            if (DeviceDiagnosticsLifecyclePolicy.shouldMarkRunClosed(isFinishing, bleServiceMustPersist)) {
                getSharedPreferences("ble_diagnostics", MODE_PRIVATE)
                    .edit()
                    .putBoolean("run_open", false)
                    .apply()
            }
        }
        super.onDestroy()
    }
}
