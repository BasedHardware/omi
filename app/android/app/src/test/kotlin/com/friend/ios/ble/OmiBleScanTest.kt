package com.friend.ios.ble

import android.Manifest
import android.app.Application
import android.bluetooth.BluetoothAdapter
import android.bluetooth.le.ScanCallback
import android.os.Looper
import com.friend.ios.BleFlutterApi
import com.friend.ios.FlutterError
import io.flutter.plugin.common.BinaryMessenger
import java.lang.reflect.Proxy
import java.nio.ByteBuffer
import org.junit.After
import org.junit.Assert.assertEquals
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

    @Test fun disabledAdapterDoesNotAcknowledgeAScan() {
        shadowOf(BluetoothAdapter.getDefaultAdapter()).setEnabled(false)
        val error = assertThrows(FlutterError::class.java) { manager.startScan(5, emptyList()) }
        assertEquals("scan_blocked", error.code)
        assertEquals("bluetooth_off", error.message)
        assertNull(callback)
    }
}
