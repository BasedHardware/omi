package com.friend.ios.ble

import android.app.Activity
import android.app.Application
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.content.Context
import android.content.Intent
import android.os.Looper
import com.friend.ios.BleService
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
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadows.ShadowBluetoothDevice
import org.robolectric.util.ReflectionHelpers

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [35], shadows = [DartReconnectStuckAutoConnectTest.Device::class])
class DartReconnectStuckAutoConnectTest {
    // Robolectric's default shadow discards the autoConnect argument.
    @Implements(BluetoothDevice::class)
    class Device : ShadowBluetoothDevice() {
        var lastAutoConnect: Boolean? = null

        @Implementation
        override fun connectGatt(
            context: Context, autoConnect: Boolean, callback: BluetoothGattCallback, transport: Int,
        ): BluetoothGatt {
            lastAutoConnect = autoConnect
            return super.connectGatt(context, autoConnect, callback, transport)
        }
    }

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
        val parked = manager.connectedGatts.getValue(address)
        assertEquals(true, (shadowOf(parked.device) as Device).lastAutoConnect)
        return parked
    }

    @After fun tearDown() {
        controller.destroy()
        // The singleton retains this test's Application and its device-health preferences.
        ReflectionHelpers.setStaticField(OmiBleManager::class.java, "_instance", null)
    }

    @Test fun unmanageStopsOnlyAfterLastDeviceAndDartRestartsClearStopRequest() {
        val other = "AA:BB:CC:DD:EE:01"
        val start = Intent().putExtra("device_address", address).putExtra("caller", "Dart")
        host.configureSavedReconnect(address, true)
        service.onStartCommand(start, 0, 7)
        service.onConnectRequest(other, false, "Dart")
        val prefs = service.getSharedPreferences("ble_config", Context.MODE_PRIVATE)
        host.unmanageDevice(address)
        assertFalse(prefs.getBoolean("user_disconnected", false))
        assertFalse(ReflectionHelpers.getField<Boolean>(service, "stopRequested"))
        assertTrue(manager.connectedGatts.containsKey(other))
        host.unmanageDevice(other)
        assertTrue(prefs.getBoolean("user_disconnected", false))
        assertTrue(ReflectionHelpers.getField<Boolean>(service, "stopRequested"))
        service.onStartCommand(start.putExtra("device_address", other), 0, 8)
        assertFalse(ReflectionHelpers.getField<Boolean>(service, "stopRequested"))
        assertEquals(8, ReflectionHelpers.getField<Int>(service, "lastStartId"))
    }

    @Test fun cleanupPreservesOtherDeviceQueueHeadAndAdvancesPastRemovedHead() {
        val first = parkAutoConnect()
        val other = "AA:BB:CC:DD:EE:01"
        service.onConnectRequest(other, false, "Dart")
        val second = manager.connectedGatts.getValue(other)
        manager.discoverServices(first)
        manager.discoverServices(second)
        val queue = ReflectionHelpers.getField<java.util.Queue<*>>(manager, "gattQueue")
        val head = queue.peek()
        assertEquals(2, queue.size)
        manager.cleanupPeripheral(other)
        assertSame(head, queue.peek())
        assertEquals(1, queue.size)
        manager.discoverServices(second)
        manager.cleanupPeripheral(address.lowercase())
        assertEquals(1, queue.size)
        assertNotSame(head, queue.peek())
        assertTrue(ReflectionHelpers.getField<Boolean>(manager, "isProcessingCommand"))
    }

    @Test fun busyBondAndUnrelatedDisconnectPreserveOriginalReplyUntilBonded() {
        val device = parkAutoConnect().device
        shadowOf(device).setBondState(BluetoothDevice.BOND_BONDING)
        val first = mutableListOf<Result<Boolean>>()
        val second = mutableListOf<Result<Boolean>>()
        manager.requestBond(address) { first.add(it) }
        val timeout = ReflectionHelpers.getField<Runnable>(manager, "bondTimeoutRunnable")
        manager.requestBond(address) { second.add(it) }
        assertTrue(second.single().isFailure)
        manager.cleanupPeripheral("AA:BB:CC:DD:EE:01")
        assertTrue(first.isEmpty())
        assertSame(timeout, ReflectionHelpers.getField<Runnable>(manager, "bondTimeoutRunnable"))
        shadowOf(device).setBondState(BluetoothDevice.BOND_BONDED)
        manager.requestBond(address.lowercase()) { second.add(it) }
        assertTrue(first.single().getOrThrow())
        assertTrue(second.last().getOrThrow())
        assertNull(ReflectionHelpers.getField<Runnable?>(manager, "bondTimeoutRunnable"))
    }

    @Test fun rejectedBondReleasesReplyAndTimerImmediately() {
        val device = parkAutoConnect().device
        shadowOf(device).setCreatedBond(false)
        val replies = mutableListOf<Result<Boolean>>()
        manager.requestBond(address) { replies.add(it) }
        assertFalse(replies.single().getOrThrow())
        assertNull(ReflectionHelpers.getField<String?>(manager, "bondingAddress"))
        assertNull(ReflectionHelpers.getField<Runnable?>(manager, "bondTimeoutRunnable"))
    }

    @Test fun `Dart forces a fresh connection for a saved pendant parked on autoConnect`() {
        val parked = parkAutoConnect()

        host.manageDevice(address, requiresBond = true)

        assertTrue(shadowOf(parked).isClosed)
        val replacement = manager.connectedGatts.getValue(address)
        assertNotSame(parked, replacement)
        assertEquals(false, (shadowOf(replacement.device) as Device).lastAutoConnect)
        val prefs = service.getSharedPreferences("ble_config", Context.MODE_PRIVATE)
        assertEquals("$address|true", prefs.getString("managed_device", null))
    }

    @Test fun `Dart leaves the initial direct attempt in flight`() {
        host.configureSavedReconnect(address, true)
        val start = Intent().putExtra("device_address", address).putExtra("caller", "Dart")
        service.onStartCommand(start, 0, 1)
        val direct = manager.connectedGatts.getValue(address)
        assertEquals(false, (shadowOf(direct.device) as Device).lastAutoConnect)
        assertFalse(manager.isPeripheralConnected(address))

        host.manageDevice(address, requiresBond = false)

        assertSame(direct, manager.connectedGatts[address])
        assertFalse(shadowOf(direct).isClosed)
    }

    @Test fun `brief connections retain retry backoff until a stable connection resets it`() {
        var gatt = parkAutoConnect()
        val listener = manager.connectionListener!!
        val main = shadowOf(Looper.getMainLooper())
        for (delaySeconds in listOf(3L, 3L, 4L, 8L, 16L, 32L, 60L)) {
            listener.onGattConnected(address, gatt)
            listener.onGattDisconnected(address, gatt.hashCode(), 133)
            main.idleFor(Duration.ofSeconds(delaySeconds).minusMillis(1))
            assertNull(manager.connectedGatts[address])
            main.idleFor(Duration.ofMillis(1))
            gatt = manager.connectedGatts.getValue(address)
        }

        // An established drop (non-133) re-parks at 3 s instead of inheriting the 60 s failure backoff.
        listener.onGattConnected(address, gatt)
        listener.onGattDisconnected(address, gatt.hashCode(), 8)
        main.idleFor(Duration.ofSeconds(3))
        val afterEstablishedDrop = manager.connectedGatts.getValue(address)
        assertNotSame(gatt, afterEstablishedDrop)

        // Successful non-empty GATT discovery resets retryCount immediately without waiting 60 s.
        listener.onGattConnected(address, afterEstablishedDrop)
        listener.onGattServicesDiscovered(
            address,
            afterEstablishedDrop,
            listOf(BleService(uuid = "19b10000-e8f2-537e-4f6c-d104768a1214", characteristicUuids = emptyList())),
        )
        listener.onGattDisconnected(address, afterEstablishedDrop.hashCode(), 133)
        main.idleFor(Duration.ofSeconds(3))
        assertNotSame(afterEstablishedDrop, manager.connectedGatts.getValue(address))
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

    @Test fun `unmanaging the persisted device replaces managed_device with a remaining peer`() {
        val second = "CC:DD:EE:FF:00:11"
        val startA = Intent().putExtra("device_address", address).putExtra("requires_bond", true).putExtra("caller", "Dart")
        service.onStartCommand(startA, 0, 1)
        val startB = Intent().putExtra("device_address", second).putExtra("requires_bond", false).putExtra("caller", "Dart")
        service.onStartCommand(startB, 0, 2)

        val prefs = service.getSharedPreferences("ble_config", Context.MODE_PRIVATE)
        assertEquals("$second|false", prefs.getString("managed_device", null))

        service.unmanageDevice(second)

        assertEquals("$address|true", prefs.getString("managed_device", null))
        assertFalse(prefs.getBoolean("user_disconnected", false))
    }
}
