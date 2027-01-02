package com.friend.ios.ble

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FlutterEngineBleTeardownTest {
    @Test
    fun initializedManagerStopsScanOnce() {
        var calls = 0
        assertTrue(stopActiveBleScanIfInitialized(true) { calls++ })
        assertEquals(1, calls)
    }

    @Test
    fun uninitializedManagerSkipsScanTeardown() {
        assertFalse(stopActiveBleScanIfInitialized(false) { error("Unexpected manager access") })
    }

    @Test
    fun engineDestroyStopsScanEvenWhenActivityIsNotFinishing() {
        val source = File("src/main/kotlin/com/example/my_project/MainActivity.kt").readText()
        val destroy = source.substringAfter("override fun onDestroy() {", "")
            .substringBefore("super.onDestroy()")
        val beforeFinishing = destroy.substringBefore("if (isFinishing)", "")
        val teardown = beforeFinishing.substringAfter(
            "stopActiveBleScanIfInitialized(OmiBleManager.isInitialized)",
            ""
        ).trimStart()
        assertTrue(teardown.startsWith("{"))
        assertEquals("OmiBleManager.instance.stopScan()", teardown.substringAfter("{").substringBefore("}").trim())
    }
}
