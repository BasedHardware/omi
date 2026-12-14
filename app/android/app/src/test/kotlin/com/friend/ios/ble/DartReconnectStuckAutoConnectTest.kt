package com.friend.ios.ble

import android.app.Activity
import android.app.Application
import android.bluetooth.BluetoothGatt
import android.content.Context
import android.os.Looper
import java.time.Duration
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [35])
class DartReconnectStuckAutoConnectTest {
    private val address = "AA:BB:CC:DD:EE:FF"
    private val controller = Robolectric.buildService(OmiBleForegroundService::class.java).create()
    private val service = controller.get()
    private val manager = OmiBleManager.instance
    private val activity = Robolectric.buildActivity(Activity::class.java).get()
    private val host = BleHostApiImpl { activity }

    private fun parkAutoConnect(): BluetoothGatt {
        host.configureSavedReconnect(address, true)
        // A background request opens an autoConnect GATT. Leave it awaiting the link.
        service.onConnectRequest(address, requiresBond = false, source = "CompanionSvc")
        assertFalse(manager.isPeripheralConnected(address))
        return manager.connectedGatts.getValue(address)
    }

    @After fun tearDown() {
        host.configureSavedReconnect(address, false)
        controller.destroy()
    }

    @Test fun `Dart forces a fresh connection for a saved pendant parked on autoConnect`() {
        val parked = parkAutoConnect()

        host.manageDevice(address, requiresBond = true)

        assertTrue(shadowOf(parked).isClosed)
        assertNotSame(parked, manager.connectedGatts.getValue(address))
        val prefs = service.getSharedPreferences("ble_config", Context.MODE_PRIVATE)
        assertEquals("$address|true", prefs.getString("managed_device", null))
    }

    @Test fun `Dart reconnect starts immediately during retry backoff`() {
        val parked = parkAutoConnect()
        manager.connectionListener!!.onGattDisconnected(address, parked.hashCode(), 133)
        assertNull(manager.connectedGatts[address])

        host.manageDevice(address, requiresBond = false)

        val replacement = manager.connectedGatts.getValue(address)
        assertNotSame(parked, replacement)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(4))
        assertSame(replacement, manager.connectedGatts[address])
    }

    @Test fun `a queued Dart request cannot replace a blocked GATT`() {
        val parked = parkAutoConnect()
        manager.savedReconnect.block(address)

        OmiBleForegroundService.startService(service, address, caller = "Dart")

        assertSame(parked, manager.connectedGatts[address])
    }

    @Test fun `Dart cannot reconnect a saved pendant after pairing loss`() {
        val parked = parkAutoConnect()
        manager.connectionListener!!.onGattDisconnected(address, parked.hashCode(), 137)

        host.manageDevice(address, requiresBond = false)

        assertNull(manager.connectedGatts[address])
    }
}
