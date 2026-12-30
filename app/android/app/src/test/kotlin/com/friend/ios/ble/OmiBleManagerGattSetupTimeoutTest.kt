package com.friend.ios.ble

import android.app.Application
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.os.Looper
import java.time.Duration
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadows.ShadowBluetoothGatt
import org.robolectric.util.ReflectionHelpers

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [35], shadows = [OmiBleManagerGattSetupTimeoutTest.AcceptingGatt::class])
class OmiBleManagerGattSetupTimeoutTest {
    @Implements(BluetoothGatt::class)
    class AcceptingGatt : ShadowBluetoothGatt() {
        var mtuRequests = 0
        var discoveryRequests = 0

        @Implementation
        override fun requestMtu(mtu: Int): Boolean {
            mtuRequests++
            return true
        }

        @Implementation
        override fun discoverServices(): Boolean {
            discoveryRequests++
            return true
        }
    }

    private val address = "AA:BB:CC:DD:EE:FF"
    private lateinit var manager: OmiBleManager
    private val disconnectedStatuses = mutableListOf<Pair<Int, Int>>()

    @Before fun setUp() {
        ReflectionHelpers.setStaticField(OmiBleManager::class.java, "_instance", null)
        OmiBleManager.initialize(RuntimeEnvironment.getApplication())
        manager = OmiBleManager.instance
        manager.connectionListener = object : OmiBleManager.BleConnectionListener {
            override fun onGattConnected(address: String, gatt: BluetoothGatt) {}
            override fun onGattDisconnected(address: String, gattHash: Int, status: Int) {
                disconnectedStatuses.add(gattHash to status)
            }
            override fun onGattServicesDiscovered(address: String, gatt: BluetoothGatt, services: List<com.friend.ios.BleService>) {}
        }
    }

    @After fun tearDown() {
        ReflectionHelpers.setStaticField(OmiBleManager::class.java, "_instance", null)
    }

    private fun connectFakeGatt(): BluetoothGatt {
        val device = BluetoothAdapter.getDefaultAdapter().getRemoteDevice(address)
        val gatt = device.connectGatt(RuntimeEnvironment.getApplication(), false, object : BluetoothGattCallback() {})
        manager.connectedGatts[address] = gatt
        return gatt
    }

    @Test fun `requestMtu timeout invokes onFinished and keeps live GATT connected`() {
        val gatt = connectFakeGatt()
        val shadow = shadowOf(gatt) as AcceptingGatt
        var readyCount = 0

        manager.requestMtu(gatt, 512) { readyCount++ }
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(7_999))
        assertEquals(1, shadow.mtuRequests)
        assertEquals(0, readyCount)

        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(1))
        assertEquals(1, readyCount)
        assertSame(gatt, manager.connectedGatts[address])
        assertFalse(shadow.isClosed)
        assertTrue(disconnectedStatuses.isEmpty())
    }

    @Test fun `discoverServices timeout retires GATT with DISCOVERY_TIMEOUT_STATUS`() {
        val gatt = connectFakeGatt()
        val shadow = shadowOf(gatt) as AcceptingGatt

        manager.discoverServices(gatt)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(7_999))
        assertEquals(1, shadow.discoveryRequests)
        assertSame(gatt, manager.connectedGatts[address])

        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(1))
        assertNull(manager.connectedGatts[address])
        assertTrue(shadow.isClosed)
        assertEquals(listOf(gatt.hashCode() to OmiBleManager.DISCOVERY_TIMEOUT_STATUS), disconnectedStatuses)
    }
}
