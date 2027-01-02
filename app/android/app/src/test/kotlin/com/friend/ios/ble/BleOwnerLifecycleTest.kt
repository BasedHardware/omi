package com.friend.ios.ble

import android.app.Activity
import android.app.Application
import android.companion.CompanionDeviceManager
import android.companion.DevicePresenceEvent
import android.content.Context
import android.os.Build
import android.os.Looper
import java.time.Duration
import org.junit.After
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadows.AssociationInfoBuilder
import org.robolectric.shadows.ShadowCompanionDeviceManager
import org.robolectric.util.ReflectionHelpers

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [31, 35, 36])
class BleOwnerLifecycleTest {
    // Robolectric 4.16.1 only records the String overload from API 33.
    @Implements(CompanionDeviceManager::class)
    class PresenceManager : ShadowCompanionDeviceManager() {
        @Implementation
        override fun startObservingDevicePresence(deviceAddress: String) {
            super.startObservingDevicePresence(deviceAddress)
        }
    }

    private val first = "AA:BB:CC:DD:EE:FF"
    private val second = "11:22:33:44:55:66"
    init {
        // JVM tests do not merge AndroidX Core's manifest permission.
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions("${app.packageName}.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION")
    }

    private val controller = Robolectric.buildService(OmiBleForegroundService::class.java).create()
    private val service = controller.get()
    private val manager = OmiBleManager.instance
    private val activity = Robolectric.buildActivity(Activity::class.java).get()
    private val host = BleHostApiImpl { activity }
    private val prefs = service.getSharedPreferences("ble_config", Context.MODE_PRIVATE)

    @After fun tearDown() {
        controller.destroy()
        ReflectionHelpers.setStaticField(OmiBleManager::class.java, "_instance", null)
    }

    private fun select(address: String) {
        host.configureSavedReconnect(address, true)
        host.manageDevice(address, requiresBond = true)
    }

    private fun disconnect(address: String) {
        val gatt = manager.connectedGatts.getValue(address)
        manager.connectionListener!!.onGattDisconnected(address, gatt.hashCode(), 133)
        assertNull(manager.connectedGatts[address])
    }

    @Test fun `switch during backoff cancels the old retry and keeps the replacement managed`() {
        select(first)
        disconnect(first)
        select(second)
        val replacement = manager.connectedGatts.getValue(second)

        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(4))

        assertNull(manager.connectedGatts[first])
        assertSame(replacement, manager.connectedGatts[second])
        assertEquals("$second|true", prefs.getString("managed_device", null))
        host.unmanageDevice(first) // Dart may finish releasing the previous transport later.
        assertFalse(prefs.getBoolean("user_disconnected", false))
        assertFalse(shadowOf(service).isStoppedBySelf)
    }

    @Test fun `switch closes a parked GATT and ignores its late disconnect`() {
        select(first)
        disconnect(first)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(4))
        val parked = manager.connectedGatts.getValue(first)

        select(second)
        assertTrue(shadowOf(parked).isClosed)
        manager.connectionListener!!.onGattDisconnected(first, parked.hashCode(), 133)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(4))
        assertEquals(setOf(second), manager.connectedGatts.keys)
    }

    @Config(shadows = [PresenceManager::class])
    @Test fun `appearance replaces a stuck passive scan just once in an active service`() {
        // Bind before selecting the pendant so the onCreate restore cannot mask a lost callback.
        val companion = Robolectric.buildService(BleCompanionService::class.java).create()
        try {
            shadowOf(service.application).grantPermissions("android.permission.BLUETOOTH_CONNECT")
            service.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
                .edit().putBoolean("flutter.backgroundModeEnabled", true).apply()
            // The other pendant's appearance must not throttle the selected one.
            select(second)
            val direct = manager.connectedGatts.getValue(second)
            OmiBleForegroundService.startService(service, second, caller = "CompanionSvc.deviceAppeared")
            assertSame(direct, manager.connectedGatts[second])

            select(first)
            disconnect(first)
            shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(4))
            val parked = manager.connectedGatts.getValue(first)
            val listener = companion.get()
            val cdm = listener.getSystemService(CompanionDeviceManager::class.java)
            if (Build.VERSION.SDK_INT >= 36) {
                shadowOf(cdm).addAssociation(AssociationInfoBuilder.newBuilder()
                    .setId(7).setPackageName(service.packageName).setDeviceMacAddress(first).build())
                listener.onDeviceAppeared(first)
                assertSame(parked, manager.connectedGatts[first])
            } else {
                shadowOf(cdm).addAssociation(first)
                OmiCompanionManager(listener) { activity }.startObserving()
                assertEquals(first, shadowOf(cdm).lastObservingDevicePresenceDeviceAddress?.uppercase())
                listener.onDeviceAppeared(second)
                assertSame(parked, manager.connectedGatts[first])
            }

            fun appear() {
                if (Build.VERSION.SDK_INT >= 36) {
                    listener.onDevicePresenceEvent(DevicePresenceEvent(7, DevicePresenceEvent.EVENT_BLE_APPEARED, null))
                } else {
                    listener.onDeviceAppeared(first)
                }
            }
            appear()
            val replacement = manager.connectedGatts.getValue(first)
            assertTrue(shadowOf(parked).isClosed)
            assertNotSame(parked, replacement)
            appear()
            assertSame(replacement, manager.connectedGatts[first])
            assertEquals(setOf(first), manager.connectedGatts.keys)
        } finally {
            companion.destroy()
        }
    }
}
