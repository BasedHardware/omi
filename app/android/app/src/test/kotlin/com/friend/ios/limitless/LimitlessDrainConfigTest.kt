package com.friend.ios.limitless

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test

class LimitlessDrainConfigTest {
    private val raw = """
        {"deviceType":"limitless","deviceId":"pendant","serviceUuid":"AA","characteristicUuid":"BB"}
    """.trim()

    @Test fun `disabled or empty input does not parse`() {
        val cache = LimitlessDrainConfigCache()

        assertNull(cache.load(false, raw))
        assertNull(cache.load(false, "not-json"))
        assertNull(cache.load(true, null))
        assertNull(cache.load(true, ""))
    }

    @Test fun `only a limitless config is retained and the same text parses once`() {
        val cache = LimitlessDrainConfigCache()

        val first = requireNotNull(cache.load(true, raw))
        val second = cache.load(true, raw)

        assertSame(first, second)
        assertEquals("pendant", first.deviceId)
        assertEquals("aa", first.serviceUuid)
        assertEquals("bb", first.characteristicUuid)
        assertNull(cache.load(true, raw.replace("limitless", "omi")))
        assertNull(parseLimitlessDrainConfig("not-json"))
    }
}
