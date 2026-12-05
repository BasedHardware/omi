package com.friend.ios.ondevice

import android.content.Intent
import android.net.TrafficStats
import android.os.BatteryManager
import android.provider.Settings
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class PhoneBatteryChannelTest {
    private val context get() = RuntimeEnvironment.getApplication()

    private fun stickyBattery(level: Int = 40, scale: Int = 100, plugged: Int = 0) {
        @Suppress("DEPRECATION")
        context.sendStickyBroadcast(Intent(Intent.ACTION_BATTERY_CHANGED).apply {
            putExtra(BatteryManager.EXTRA_LEVEL, level)
            putExtra(BatteryManager.EXTRA_SCALE, scale)
            putExtra(BatteryManager.EXTRA_STATUS, BatteryManager.BATTERY_STATUS_DISCHARGING)
            putExtra(BatteryManager.EXTRA_PLUGGED, plugged)
        })
    }

    @Test fun snapshotKeepsEveryExistingKeyAndAddsCounters() {
        stickyBattery(level = 40, plugged = 0)
        val snapshot = PhoneBatteryChannel.snapshot(context)!!
        assertEquals(40, snapshot["battery_level"])
        assertEquals(false, snapshot["battery_charging"])
        assertTrue(snapshot["os_battery_saver"] is Boolean)
        assertTrue(snapshot["elapsed_realtime_ms"] is Long)
        assertTrue(snapshot.containsKey("thermal_state"))
        for (key in listOf("charge_counter_uah", "app_cpu_ms", "app_uid_tx_bytes", "app_uid_rx_bytes", "boot_count")) {
            assertTrue("missing $key", snapshot.containsKey(key))
        }
        val cpu = snapshot["app_cpu_ms"]
        assertTrue(cpu == null || (cpu as Long) >= 0L)
    }

    @Test fun pluggedBatteryReportsCharging() {
        stickyBattery(plugged = BatteryManager.BATTERY_PLUGGED_USB)
        assertEquals(true, PhoneBatteryChannel.snapshot(context)!!["battery_charging"])
    }

    @Test fun unusableBatteryIntentIsUnavailable() {
        stickyBattery(level = 150, scale = 100)
        assertNull(PhoneBatteryChannel.snapshot(context))
    }

    @Test fun bootCountIsReadWhenPresent() {
        Settings.Global.putInt(context.contentResolver, Settings.Global.BOOT_COUNT, 7)
        assertEquals(7, PhoneBatteryChannel.appCounters(context)["boot_count"])
    }

    @Test fun unsupportedCountersBecomeNullNeverZero() {
        assertNull(PhoneBatteryChannel.chargeCounterOrNull(Long.MIN_VALUE))
        assertNull(PhoneBatteryChannel.chargeCounterOrNull(0L))
        assertNull(PhoneBatteryChannel.chargeCounterOrNull(-5L))
        assertNull(PhoneBatteryChannel.chargeCounterOrNull(null))
        assertEquals(2_500_000L, PhoneBatteryChannel.chargeCounterOrNull(2_500_000L))
        assertNull(PhoneBatteryChannel.trafficOrNull(TrafficStats.UNSUPPORTED.toLong()))
        assertEquals(0L, PhoneBatteryChannel.trafficOrNull(0L))
        assertEquals(4096L, PhoneBatteryChannel.trafficOrNull(4096L))
        assertNull(PhoneBatteryChannel.cpuMillisOrNull(-1L))
        assertEquals(12L, PhoneBatteryChannel.cpuMillisOrNull(12L))
    }
}
