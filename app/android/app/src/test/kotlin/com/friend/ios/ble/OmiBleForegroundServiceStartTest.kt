package com.friend.ios.ble

import android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE
import android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_SHORT_SERVICE
import android.os.Build
import com.friend.ios.R
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

class OmiBleForegroundServiceStartTest {

    /** Records each startForeground attempt; types in [refused] throw like the platform does. */
    private class FakeForeground(private val refused: Set<Int?>) {
        val attempts = mutableListOf<Int?>()
        val returned = mutableListOf<Int?>()

        fun start(type: Int?) {
            attempts += type
            if (type in refused) throw IllegalStateException("refused $type")
            returned += type
        }
    }

    private val api34 = Build.VERSION_CODES.UPSIDE_DOWN_CAKE

    @Test
    fun `cold start is shortService then promotes to connectedDevice`() {
        val fake = FakeForeground(refused = emptySet())
        val result = BleForegroundStart.promote(api34, fake::start)

        assertEquals(BleForegroundStart.Result.CONNECTED_DEVICE, result)
        assertEquals(
            listOf<Int?>(FOREGROUND_SERVICE_TYPE_SHORT_SERVICE, FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE),
            fake.attempts,
        )
    }

    @Test
    fun `refused connectedDevice after a returned shortService cold start stops`() {
        val fake = FakeForeground(refused = setOf(FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE))
        val result = BleForegroundStart.promote(api34, fake::start)

        assertEquals(BleForegroundStart.Result.STOP_AFTER_FOREGROUND, result)
        assertEquals(listOf<Int?>(FOREGROUND_SERVICE_TYPE_SHORT_SERVICE), fake.returned)
    }

    @Test
    fun `thrown connectedDevice promotion still leaves a successful shortService promotion before stop`() {
        // The cold start throws once (e.g. notification build), connectedDevice is refused,
        // and the shortService retry is the startForeground that clears the start timeout.
        var coldStartFailed = false
        val attempts = mutableListOf<Int?>()
        val returned = mutableListOf<Int?>()
        val result = BleForegroundStart.promote(api34, { type ->
            attempts += type
            if (type == FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE) throw SecurityException("refused")
            if (!coldStartFailed) {
                coldStartFailed = true
                throw IllegalStateException("cold start failed")
            }
            returned += type
        })

        assertEquals(BleForegroundStart.Result.STOP_AFTER_FOREGROUND, result)
        assertEquals(
            listOf<Int?>(
                FOREGROUND_SERVICE_TYPE_SHORT_SERVICE,
                FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE,
                FOREGROUND_SERVICE_TYPE_SHORT_SERVICE,
            ),
            attempts,
        )
        assertEquals(listOf<Int?>(FOREGROUND_SERVICE_TYPE_SHORT_SERVICE), returned)
    }

    @Test
    fun `no returned startForeground is never reported as safe to stop`() {
        val fake = FakeForeground(
            refused = setOf(FOREGROUND_SERVICE_TYPE_SHORT_SERVICE, FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE),
        )
        val result = BleForegroundStart.promote(api34, fake::start)

        assertEquals(BleForegroundStart.Result.NOT_FOREGROUND, result)
        assertEquals(emptyList<Int?>(), fake.returned)
    }

    @Test
    fun `before android 14 the cold start uses the two-argument call and no shortService retry`() {
        val fake = FakeForeground(refused = setOf(FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE))
        val result = BleForegroundStart.promote(Build.VERSION_CODES.TIRAMISU, fake::start)

        assertEquals(BleForegroundStart.Result.STOP_AFTER_FOREGROUND, result)
        assertEquals(listOf<Int?>(null, FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE), fake.attempts)
    }

    @Test
    fun `notification uses the status-bar icon, never zero`() {
        assertEquals(R.mipmap.ic_stat_launcher, BleForegroundStart.NOTIFICATION_ICON)
        assertNotEquals(0, BleForegroundStart.NOTIFICATION_ICON)
    }
}
