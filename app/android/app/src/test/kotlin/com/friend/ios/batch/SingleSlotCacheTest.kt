package com.friend.ios.batch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test

class SingleSlotCacheTest {
    @Test fun `the same key loads once and a new key replaces it`() {
        var loads = 0
        val cache = SingleSlotCache<String, String?>()

        val first = cache.get("audio") { loads += 1; "parsed" }
        val again = cache.get("audio") { loads += 1; "ignored" }
        assertSame(first, again)
        assertEquals(1, loads)

        assertNull(cache.get("empty") { loads += 1; null })
        assertNull(cache.get("empty") { loads += 1; "ignored" })
        assertEquals(2, loads)

        assertEquals("next", cache.get("audio") { loads += 1; "next" })
        assertEquals(3, loads)
    }
}
