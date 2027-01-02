package com.friend.ios.limitless

import android.app.Application
import android.content.Context
import com.friend.ios.batch.BaseBatchAudioWriter
import com.friend.ios.batch.LimitlessBatchAudioWriter
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.util.concurrent.ScheduledExecutorService

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class LimitlessFlashDrainEngineTest {
    @get:Rule val folder = TemporaryFolder()

    @Test fun completeTransfer() = transfer(listOf(4, 5, 6), 6)
    @Test fun partialTransfer() = transfer(listOf(4, 6, 5, 6), 4)
    @Test fun repeatedPage() = transfer(listOf(4, 4, 5, 6), 6)

    @Test fun rejectedAckRollsBackAndEndsDrain() = transfer(listOf(4, 5, 6), 6, rejectAck = true)

    private fun transfer(pages: List<Int>, expected: Int, rejectAck: Boolean = false) {
        val context = RuntimeEnvironment.getApplication()
        context.getSharedPreferences(BaseBatchAudioWriter.FLUTTER_PREFS, Context.MODE_PRIVATE)
            .edit().putString("flutter.batchAudioDir", folder.root.path).commit()
        val writer = LimitlessBatchAudioWriter(context)
        val writes = mutableListOf<Pair<Boolean, (Result<Unit>) -> Unit>>()
        val engine = LimitlessFlashDrainEngine(context, writer) { _, _, _, _, requireResponse, reply ->
            writes.add(requireResponse to reply)
        }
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
            assertEquals(-1, field("lastAckedPageIndex").getInt(engine))
            assertEquals(2, writes.size) // download request and a single cumulative ACK
            assertEquals(listOf(false, true), writes.map { it.first })
            writes.last().second(if (rejectAck) Result.failure(Exception("rejected")) else Result.success(Unit))
            (field("executor").get(engine) as ScheduledExecutorService).submit {}.get()
            val confirmed = if (rejectAck) -1 else expected
            assertEquals(confirmed, field("lastAckedPageIndex").getInt(engine))
            assertEquals(confirmed, field("lastAppendedPageIndex").getInt(engine))
            assertEquals("IDLE", field("phase").get(engine).toString())
            assertEquals(2, writes.size)
        } finally {
            (field("executor").get(engine) as ScheduledExecutorService).shutdownNow()
            writer.stop("test")
        }
        val file = folder.root.listFiles()!!.single { it.extension == "bin" }
        val saved = (4..expected).flatMap { listOf<Byte>(1, 0, 0, 0, it.toByte()) }.toByteArray()
        assertArrayEquals(saved, file.readBytes())
    }
}
