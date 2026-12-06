package com.friend.ios.ble

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** The BLE packet path must keep these calls in the order the runtime depends on. */
class NativeBatteryHotPathContractTest {
    @Test fun `non-audio notifications do not read the health epoch or format uuid text`() {
        val callback = function(
            source("app/android/app/src/main/kotlin/com/friend/ios/ble/OmiBleManager.kt"),
            "override fun onCharacteristicChanged(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, value: ByteArray)",
        )

        val beforeAudio = callback.substringBefore("if (charUuid == OMI_AUDIO")
        assertFalse(beforeAudio, beforeAudio.contains("DeviceHealthPersistence.epoch"))
        assertFalse(callback, callback.contains(".toString().lowercase()"))
        assertTrue(callback, callback.contains("uuidText.lower(characteristic.service.uuid)"))
        assertTrue(callback, callback.contains("uuidText.lower(characteristic.uuid)"))
        assertTrue(
            callback,
            callback.contains("recordAudioNotification(address, gatt, DeviceHealthPersistence.epoch(application), SystemClock.elapsedRealtime())"),
        )
        assertTrue(callback, callback.contains("value.copyOf()"))
    }

    @Test fun `foreground notification updates are deduped and packet days do not rebuild a calendar`() {
        val service = source("app/android/app/src/main/kotlin/com/friend/ios/ble/OmiBleForegroundService.kt")
        val start = function(service, "override fun onStartCommand")
        val foreground = start.indexOf("startForeground(NOTIFICATION_ID, buildNotification(\"Connecting to Omi...\"))")
        val marked = start.indexOf("notificationGate.shouldPost(NOTIFICATION_TITLE, \"Connecting to Omi...\")")
        assertTrue(start, foreground >= 0 && marked > foreground)

        val update = function(service, "private fun updateNotification")
        assertTrue(update, update.indexOf("notificationGate.shouldPost") < update.indexOf(".notify("))

        val packets = function(service, "private fun recordAudioPacket")
        assertFalse(packets, packets.contains("Calendar.getInstance"))
        assertTrue(packets, packets.contains("audioDayStart.at(now)"))
    }

    @Test fun `limitless drain does not copy every flutter preference on a notification`() {
        val engine = source("app/android/app/src/main/kotlin/com/friend/ios/limitless/LimitlessFlashDrainEngine.kt")
        val config = function(engine, "private fun loadConfig()")

        assertFalse(config, config.contains("prefs().all"))
        assertFalse(config, config.contains(".all["))
        assertTrue(config, config.contains("flutterBoolean"))
        assertTrue(config, config.contains("drainConfig.load"))
    }

    private fun function(source: String, signature: String): String {
        val start = source.indexOf(signature)
        assertTrue("missing $signature", start >= 0)
        val next = source.indexOf("\n    fun ", start + signature.length).let { if (it < 0) source.length else it }
        val privateNext = source.indexOf("\n    private fun ", start + signature.length).let { if (it < 0) source.length else it }
        val overrideNext = source.indexOf("\n        override fun ", start + signature.length).let { if (it < 0) source.length else it }
        return source.substring(start, minOf(next, privateNext, overrideNext))
    }

    private fun source(relative: String): String {
        val file = generateSequence(File(System.getProperty("user.dir") ?: ".").absoluteFile) { it.parentFile }
            .map { File(it, relative) }
            .firstOrNull { it.isFile } ?: error("Could not locate $relative")
        return file.readText()
    }
}
