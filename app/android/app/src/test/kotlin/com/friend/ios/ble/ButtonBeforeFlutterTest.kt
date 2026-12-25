package com.friend.ios.ble

import android.app.Application
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothGattService
import android.content.Context
import android.os.Looper
import com.friend.ios.BleService
import java.io.File
import java.time.Duration
import java.util.UUID
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.util.ReflectionHelpers

/** The app was closed and the foreground service still holds the pendant's link. */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [35])
class ButtonBeforeFlutterTest {
    private val address = "AA:BB:CC:DD:EE:FF"
    private val controller = Robolectric.buildService(OmiBleForegroundService::class.java).create()
    private val service = controller.get()
    private val manager = OmiBleManager.instance
    private val preferences = service.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE)
    private val button = characteristic(OmiBleManager.BUTTON_SERVICE, OmiBleManager.BUTTON_CHAR)
    private val audio = characteristic("19b10000-e8f2-537e-4f6c-d104768a1214", "19b10001-e8f2-537e-4f6c-d104768a1214")

    private fun characteristic(service: String, uuid: String) = BluetoothGattCharacteristic(
        UUID.fromString(uuid), BluetoothGattCharacteristic.PROPERTY_NOTIFY, BluetoothGattCharacteristic.PERMISSION_READ,
    ).also {
        it.addDescriptor(BluetoothGattDescriptor(UUID.fromString("00002902-0000-1000-8000-00805f9b34fb"), BluetoothGattDescriptor.PERMISSION_WRITE))
        BluetoothGattService(UUID.fromString(service), BluetoothGattService.SERVICE_TYPE_PRIMARY).addCharacteristic(it)
    }

    private fun link(): BluetoothGatt {
        OmiBleManager.isFlutterAlive = false
        preferences.edit().putString("flutter.uid", "fixture-owner").commit()
        service.onConnectRequest(address, requiresBond = false, source = "Dart")
        return manager.connectedGatts.getValue(address)
    }

    @After fun tearDown() {
        controller.destroy()
        OmiBleManager.isFlutterAlive = false
        ReflectionHelpers.setStaticField(OmiBleManager::class.java, "_instance", null)
    }

    private fun BluetoothGatt.notify(from: BluetoothGattCharacteristic, vararg value: Byte) =
        shadowOf(this).gattCallback.onCharacteristicChanged(this, from, value)

    private fun questions() = File(service.filesDir, PendingVoiceQuestion.DIRECTORY_NAME).listFiles().orEmpty().size

    @Test fun `two taps and speech leave a question for the next app start`() {
        val gatt = link()
        gatt.notify(button, 1, 0, 0, 0)
        gatt.notify(audio, 0, 0, 0, 42)
        gatt.notify(button, 1, 0, 0, 0)
        assertEquals(1, questions())
    }

    @Test fun `with the app running, or button actions off, native keeps out`() {
        val gatt = link()
        OmiBleManager.isFlutterAlive = true
        gatt.notify(button, 1, 0, 0, 0)
        OmiBleManager.isFlutterAlive = false
        preferences.edit().putBoolean("flutter.omiButtonActionsEnabled", false).commit()
        gatt.notify(audio, 0, 0, 0, 42)
        gatt.notify(button, 1, 0, 0, 0)
        assertEquals(0, questions())
        assertEquals(0L, preferences.getLong("flutter.pendantButtonTapsBeforeFlutter", 0))
    }

    @Test fun `a tap while paused is counted for Dart to report`() {
        preferences.edit().putString("flutter.capturePolicy", """{"version":1,"revision":3,"muted":true}""").commit()
        link().notify(button, 1, 0, 0, 0)
        assertEquals(1L, preferences.getLong("flutter.pendantButtonTapsBeforeFlutter", 0))
    }

    @Test fun `a link made after the app closed subscribes to the button`() {
        val gatt = link()
        val shadow = shadowOf(gatt)
        shadow.addDiscoverableService(button.service)
        shadow.gattCallback.onConnectionStateChange(gatt, BluetoothGatt.GATT_SUCCESS, android.bluetooth.BluetoothProfile.STATE_CONNECTED)
        shadow.allowCharacteristicNotification(button)
        manager.connectionListener!!.onGattServicesDiscovered(
            address, gatt, listOf(BleService(OmiBleManager.BUTTON_SERVICE, listOf(OmiBleManager.BUTTON_CHAR))),
        )
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(20))
        assertArrayEquals(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE, shadow.latestWrittenBytes)
    }
}
