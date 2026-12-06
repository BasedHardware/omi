package com.friend.ios.ble

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertSame
import org.junit.Test
import java.util.UUID

class UuidTextCacheTest {
    @Test fun `a characteristic uuid is formatted once and kept lowercase`() {
        val audio = UUID.fromString("19B10001-E8F2-537E-4F6C-D104768A1214")
        val battery = UUID.fromString("00002A19-0000-1000-8000-00805F9B34FB")
        val cache = UuidTextCache()

        val first = cache.lower(audio)
        val second = cache.lower(audio)

        assertSame(first, second)
        assertEquals("19b10001-e8f2-537e-4f6c-d104768a1214", first)
        assertEquals("00002a19-0000-1000-8000-00805f9b34fb", cache.lower(battery))
        assertNotSame(first, cache.lower(battery))
    }
}
