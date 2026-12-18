package com.friend.ios.batch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test

class BatchAudioConfigTest {
    private val raw = """
        {"deviceId":"pendant","serviceUuid":"19B10000-E8F2-537E-4F6C-D104768A1214","characteristicUuid":"19B10001-E8F2-537E-4F6C-D104768A1214"}
    """.trim()

    @Test fun `missing codec and sample rate use the pendant defaults`() {
        val config = requireNotNull(parseBatchAudioConfig(raw, "/audio"))

        assertEquals("pendant", config.deviceId)
        assertEquals("opus", config.codec)
        assertEquals(16000, config.sampleRate)
        assertEquals("omi", config.deviceType)
        assertEquals("/audio", config.dir)
        assertEquals("19b10000-e8f2-537e-4f6c-d104768a1214", config.serviceUuid)
        assertEquals("19b10001-e8f2-537e-4f6c-d104768a1214", config.characteristicUuid)
    }

    @Test fun `a config without a device or characteristic does not open a file`() {
        assertNull(parseBatchAudioConfig("{}", "/audio"))
        assertNull(parseBatchAudioConfig("""{"deviceId":"","serviceUuid":"aa","characteristicUuid":"bb"}""", "/audio"))
        assertNull(parseBatchAudioConfig("""{"deviceId":"pendant","serviceUuid":"","characteristicUuid":"bb"}""", "/audio"))
    }

    @Test fun `the same directory and config text parse once`() {
        val cache = BatchAudioConfigCache()

        val first = cache.load("/audio", raw)
        val second = cache.load("/audio", raw)
        val moved = cache.load("/other", raw)

        assertSame(first, second)
        assertEquals("/other", moved?.dir)
    }
}
