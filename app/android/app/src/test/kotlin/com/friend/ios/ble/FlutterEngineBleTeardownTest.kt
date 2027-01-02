package com.friend.ios.ble

import java.io.File
import org.junit.Assert.assertTrue
import org.junit.Test

class FlutterEngineBleTeardownTest {
    @Test
    fun engineDestroyStopsScanEvenWhenActivityIsNotFinishing() {
        val source = File("src/main/kotlin/com/example/my_project/MainActivity.kt").readText()
        val destroy = source.substringAfter("override fun onDestroy() {", "")
            .substringBefore("super.onDestroy()")
        val beforeFinishing = destroy.substringBefore("if (isFinishing)", "")
        assertTrue(beforeFinishing.contains("if (OmiBleManager.isInitialized) OmiBleManager.instance.stopScan()"))
    }
}
