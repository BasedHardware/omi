package com.friend.ios.ble

import org.json.JSONArray
import org.junit.Assert.*
import org.junit.Test

class BatteryHistoryRecorderTest {
    @Test fun `unchanged notifications avoid reads and writes including relaunch`() {
        var stored = "[]"
        var reads = 0
        var writes = 0
        fun recorder() = BatteryHistoryRecorder({ reads++; stored }, { _, value -> writes++; stored = value })
        val first = recorder()
        first.record("device", 80, 0)
        repeat(1000) { first.record("device", 79, it.toLong()) }
        assertEquals(1, reads)
        assertEquals(1, writes)
        recorder().record("device", 79, 60_000)
        assertEquals(2, reads)
        assertEquals(1, writes)
        assertEquals(1, JSONArray(stored).length())
    }

    @Test fun `jitter coalesces across restart while charging changes and hourly heartbeats persist`() {
        var stored = "[]"
        fun recorder() = BatteryHistoryRecorder({ stored }, { _, value -> stored = value })
        val first = recorder()
        repeat(360) { first.record("device", 80 - it % 2, it * 1000L, false) }
        assertEquals(1, JSONArray(stored).length())
        val resumed = recorder()
        resumed.record("device", 79, 359_999, false)
        resumed.record("device", 79, 360_000, false)
        resumed.record("device", 79, 360_001, true)
        resumed.record("device", 80, 360_002, false)
        resumed.record("device", 80, 3_960_001, false)
        resumed.record("device", 80, 3_960_002, false)
        val history = JSONArray(stored)
        assertEquals(listOf(0L, 360_000L, 360_001L, 360_002L, 3_960_002L),
            (0 until history.length()).map { history.getJSONObject(it).getLong("ts") })
        assertEquals(1680L, BatteryHistoryRecorder.RETENTION_MS / BatteryHistoryRecorder.BUCKET_MS)
    }

    @Test fun `failed persistence keeps baseline and devices remain independent`() {
        val storage = mutableMapOf<String, String>()
        var fail = true
        val recorder = BatteryHistoryRecorder({ storage[it] ?: "[]" }, { key, value ->
            if (fail) throw IllegalStateException("failed write")
            storage[key] = value
        })
        assertThrows(IllegalStateException::class.java) { recorder.record("a", 80, 0) }
        fail = false
        recorder.record("a", 80, 1)
        recorder.record("b", 80, 1)
        assertEquals(setOf("a", "b"), storage.keys)
    }

    @Test fun `prunes expired samples tolerates malformed entries and clock rollback`() {
        var stored = """[{"ts":0,"level":80},null,{"level":5},{"ts":700000000,"level":60}]"""
        val recorder = BatteryHistoryRecorder({ stored }, { _, value -> stored = value })
        recorder.record("device", 60, 699_000_000)
        val history = JSONArray(stored)
        assertEquals(2, history.length())
        assertEquals(699_000_000L, history.getJSONObject(1).getLong("ts"))
    }
    @Test fun `just below interval and delta limits stay sampled and history stays capped`() {
        var writes = 0
        val unchanged = BatteryHistoryRecorder({ """[{"ts":0,"level":80}]""" }, { _, _ -> writes++ })
        unchanged.record("device", 80, 899_999)
        assertEquals(0, writes)
        val entries = JSONArray()
        repeat(2000) { entries.put(org.json.JSONObject().put("ts", it).put("level", 80)) }
        var stored = entries.toString()
        BatteryHistoryRecorder({ stored }, { _, value -> stored = value }).record("device", 75, 360_000)
        assertEquals(2000, JSONArray(stored).length())
        assertEquals(1, JSONArray(stored).getJSONObject(0).getInt("ts"))
    }

    @Test fun `shared retention includes exact cutoff and excludes older samples`() {
        assertEquals(7L * 24 * 3600 * 1000, BatteryHistoryRecorder.RETENTION_MS)
        assertEquals(2000, BatteryHistoryRecorder.MAX_POINTS)
        var stored = """[{"ts":99,"level":80},{"ts":100,"level":80}]"""
        val recorder = BatteryHistoryRecorder({ stored }, { _, value -> stored = value })
        recorder.record("device", 80, BatteryHistoryRecorder.RETENTION_MS + 100)
        val history = JSONArray(stored)
        assertEquals(2, history.length())
        assertEquals(100L, history.getJSONObject(0).getLong("ts"))
    }

    @Test fun `provenance is frozen at insertion including unknown firmware`() {
        var stored = "[]"
        val recorder = BatteryHistoryRecorder({ stored }, { _, value -> stored = value })
        recorder.record("device", 80, 1, appBuild = "old+1", firmware = "fw1")
        recorder.record("device", 79, 360_000, appBuild = "new+2")
        recorder.backfillCharging("device", true, 360_001)
        val history = JSONArray(stored)
        assertEquals("old+1", history.getJSONObject(0).getString("app_build"))
        assertEquals("fw1", history.getJSONObject(0).getString("firmware"))
        assertEquals("new+2", history.getJSONObject(1).getString("app_build"))
        assertTrue(history.getJSONObject(1).isNull("firmware"))
    }
}
