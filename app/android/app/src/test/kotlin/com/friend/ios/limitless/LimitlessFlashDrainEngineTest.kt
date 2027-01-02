package com.friend.ios.limitless

import android.app.Application
import android.content.Context
import com.friend.ios.batch.BaseBatchAudioWriter
import com.friend.ios.batch.LimitlessBatchAudioWriter
import com.friend.ios.ble.OmiBleManager
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.util.ReflectionHelpers
import java.util.concurrent.ScheduledExecutorService

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class LimitlessFlashDrainEngineTest {
    @get:Rule val folder = TemporaryFolder()

    @Test fun completeTransfer() = transfer(listOf(4, 5, 6), 6)
    @Test fun partialTransfer() = transfer(listOf(4, 6, 5, 6), 4)
    @Test fun repeatedPage() = transfer(listOf(4, 4, 5, 6), 6)

    private fun transfer(pages: List<Int>, expected: Int) {
        val context = RuntimeEnvironment.getApplication()
        context.getSharedPreferences(BaseBatchAudioWriter.FLUTTER_PREFS, Context.MODE_PRIVATE)
            .edit().putString("flutter.batchAudioDir", folder.root.path).commit()
        OmiBleManager.initialize(context)
        val writer = LimitlessBatchAudioWriter(context)
        val engine = LimitlessFlashDrainEngine(context, writer)
        // Run the executor-confined callbacks synchronously, with no connected peripheral.
        fun field(name: String) = engine.javaClass.getDeclaredField(name).apply { isAccessible = true }
        fun call(name: String, value: Any) {
            engine.javaClass.getDeclaredMethod(name, value.javaClass).apply { isAccessible = true }.invoke(engine, value)
        }
        try {
            field("deviceAddress").set(engine, "device")
            field("phase").apply { set(engine, type.enumConstants.single { it.toString() == "AWAITING_STATUS" }) }
            call("onStorageState", LimitlessProtocol.StorageState(4, 6, 1, 30, 60))
            for (page in pages) {
                call("processFlashPage", LimitlessProtocol.FlashPage(page, 1, 0, listOf(byteArrayOf(page.toByte()))))
            }
            assertEquals(expected, field("lastAckedPageIndex").getInt(engine))
        } finally {
            (field("executor").get(engine) as ScheduledExecutorService).shutdownNow()
            writer.stop("test")
            ReflectionHelpers.setStaticField(OmiBleManager::class.java, "_instance", null)
        }
        val file = folder.root.listFiles()!!.single { it.extension == "bin" }
        val saved = (4..expected).flatMap { listOf<Byte>(1, 0, 0, 0, it.toByte()) }.toByteArray()
        assertArrayEquals(saved, file.readBytes())
    }
}
