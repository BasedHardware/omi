package com.friend.ios.ble

import android.Manifest
import android.app.Application
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.location.LocationManager
import android.os.Build
import android.os.Looper
import com.friend.ios.BleFlutterApi
import com.friend.ios.FlutterError
import io.flutter.plugin.common.BinaryMessenger
import java.lang.reflect.Proxy
import java.nio.ByteBuffer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.util.ReflectionHelpers

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [35])
class OmiBleScanTest {
    private val ADDRESS = "AA:BB:CC:DD:EE:FF"
    private val originalSdk = Build.VERSION.SDK_INT
    private lateinit var manager: OmiBleManager
    private val failures = mutableListOf<Long>()
    private val callback: ScanCallback? get() = ReflectionHelpers.getField(manager, "scanCallback")

    @Before fun setUp() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.BLUETOOTH_SCAN)
        shadowOf(BluetoothAdapter.getDefaultAdapter()).setEnabled(true)
        ReflectionHelpers.setStaticField(OmiBleManager::class.java, "_instance", null)
        OmiBleManager.initialize(app)
        manager = OmiBleManager.instance
        OmiBleManager.isFlutterAlive = true
        val messenger = BinaryMessenger::class.java
        manager.flutterApi = BleFlutterApi(Proxy.newProxyInstance(messenger.classLoader, arrayOf(messenger)) { _, method, args ->
            if (method.name == "send" && args[0].toString().endsWith(".onScanFailed")) {
                val bytes = args[1] as ByteBuffer
                bytes.flip()
                failures.add((BleFlutterApi.codec.decodeMessage(bytes) as List<*>).single() as Long)
            }
            null
        } as BinaryMessenger)
    }

    @After fun tearDown() {
        ReflectionHelpers.setStaticField(Build.VERSION::class.java, "SDK_INT", originalSdk)
        manager.stopScan()
        OmiBleManager.isFlutterAlive = false
        ReflectionHelpers.setStaticField(OmiBleManager::class.java, "_instance", null)
    }

    @Test fun failedRegistrationEndsScanAndReportsOnce() {
        manager.startScan(5, emptyList())
        val active = requireNotNull(callback)
        active.onScanFailed(ScanCallback.SCAN_FAILED_APPLICATION_REGISTRATION_FAILED)
        active.onScanFailed(ScanCallback.SCAN_FAILED_INTERNAL_ERROR)
        shadowOf(Looper.getMainLooper()).idle()
        assertNull(callback)
        assertNull(ReflectionHelpers.getField<Runnable?>(manager, "scanTimeoutRunnable"))
        assertEquals(listOf(ScanCallback.SCAN_FAILED_APPLICATION_REGISTRATION_FAILED.toLong()), failures)
    }

    @Test fun staleFailureCannotStopManualRetry() {
        manager.startScan(5, emptyList())
        val old = requireNotNull(callback)
        manager.startScan(5, emptyList())
        val retry = requireNotNull(callback)
        old.onScanFailed(ScanCallback.SCAN_FAILED_INTERNAL_ERROR)
        shadowOf(Looper.getMainLooper()).idle()
        assertSame(retry, callback)
        assertEquals(emptyList<Long>(), failures)
    }

    private fun setLocation(enabled: Boolean) {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.ACCESS_FINE_LOCATION)
        shadowOf(app.getSystemService(LocationManager::class.java)).setLocationEnabled(enabled)
    }

    private fun setSdk(sdk: Int) = ReflectionHelpers.setStaticField(Build.VERSION::class.java, "SDK_INT", sdk)

    @Test fun locationOffBlocksAScanOnAndroid11() {
        setSdk(30)
        setLocation(false)
        val error = assertThrows(FlutterError::class.java) { manager.startScan(5, emptyList()) }
        assertEquals("location_services_off", error.message)
        assertNull(callback)
        setLocation(true)
        manager.startScan(5, emptyList())
        assertNotNull(callback)
    }

    @Test fun locationOffDoesNotBlockAScanFromAndroid12() {
        setSdk(31)
        setLocation(false)
        manager.startScan(5, emptyList())
        assertNotNull(callback)
    }

    @Test fun connectUsesTheScannedDeviceAfterTheScanStops() {
        val scanned = BluetoothAdapter.getDefaultAdapter().getRemoteDevice(ADDRESS)
        manager.startScan(5, emptyList())
        requireNotNull(callback).onScanResult(
            ScanSettings.CALLBACK_TYPE_ALL_MATCHES,
            ScanResult(scanned, 0, 0, 0, 0, 0, -50, 0, null, 0L),
        )
        manager.stopScan()
        assertSame(scanned, manager.connectGatt(ADDRESS.lowercase(), false)?.device)
    }

    @Test fun aScannedDeviceKeepsItsTypeAndAnUnscannedOneIsAssumedRandomFromAndroid14() {
        val adapter = BluetoothAdapter.getDefaultAdapter()
        val public = adapter.getRemoteLeDevice(ADDRESS, BluetoothDevice.ADDRESS_TYPE_PUBLIC)
        assertSame(public, OmiBleManager.resolveRemoteDevice(adapter, ADDRESS, 35, public))
        for (sdk in listOf(34, 35)) {
            val unscanned = OmiBleManager.resolveRemoteDevice(adapter, ADDRESS, sdk, null)
            assertEquals(BluetoothDevice.ADDRESS_TYPE_RANDOM, unscanned.addressType)
        }
        val older = OmiBleManager.resolveRemoteDevice(adapter, ADDRESS, 33, null)
        assertEquals(adapter.getRemoteDevice(ADDRESS).addressType, older.addressType)
    }

    @Test fun disabledAdapterDoesNotAcknowledgeAScan() {
        shadowOf(BluetoothAdapter.getDefaultAdapter()).setEnabled(false)
        val error = assertThrows(FlutterError::class.java) { manager.startScan(5, emptyList()) }
        assertEquals("scan_blocked", error.code)
        assertEquals("bluetooth_off", error.message)
        assertNull(callback)
    }
}
