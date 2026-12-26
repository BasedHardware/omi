package com.friend.ios.limitless

import android.app.Application
import android.content.Context
import com.friend.ios.batch.LimitlessBatchAudioWriter
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import kotlin.concurrent.thread
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

private const val ALWAYS = 1_000
private const val SERVICE = "632de001-604c-446b-a80f-7963e950f3fb"
private const val RX = "632de003-604c-446b-a80f-7963e950f3fb"

/** The real drain engine, page parser and file writer against a stand-in Limitless Pendant. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class LimitlessFlashDrainEngineTest {
    @get:Rule val recordings = TemporaryFolder()
    private val context get() = RuntimeEnvironment.getApplication()
    private lateinit var pendant: Pendant

    private fun settings(owner: String, batch: Boolean = true) {
        context.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE).edit()
            .putString("flutter.uid", owner)
            .putBoolean("flutter.batchModeEnabled", batch)
            .putString("flutter.batchAudioDir", recordings.root.path)
            .putString(
                "flutter.nativeBleStreamConfig",
                """{"deviceType":"limitless","deviceId":"AA","serviceUuid":"$SERVICE","characteristicUuid":"$RX"}""",
            ).commit()
    }

    @Before fun signedIn() = settings("person")

    @After fun stop() = pendant.engine.stop("test")

    private fun drain(
        range: IntRange, damaged: Map<Int, Int> = emptyMap(), lost: Map<Int, Int> = emptyMap(), saved: Set<Int> = emptySet(),
        never: Set<Int> = emptySet(), requests: Int? = null,
    ) {
        pendant = Pendant(range, damaged, lost)
        pendant.await { pendant.left().isEmpty() }
        assertEquals(range.filter { it !in saved && it !in never }, pendant.kept())
        for (page in range) {
            if (page in saved) assertArrayEquals(rawPage(page, readable = false), pendant.savedFile(page).readBytes())
            else assertFalse("$page", pendant.savedFile(page).exists())
        }
        requests?.let { assertEquals(it, pendant.requests) }
    }

    @Test fun damagedOnceIsReadOnTheSecondTry() = drain(10..60, damaged = mapOf(30 to 1), requests = 2)

    @Test fun alwaysDamagedIsSavedAndThenConfirmed() =
        drain(10..60, damaged = mapOf(30 to ALWAYS), saved = setOf(30), requests = 4)

    @Test fun alwaysDamagedLastPageDoesNotStopTheDrain() =
        drain(10..20, damaged = mapOf(20 to ALWAYS), saved = setOf(20), requests = 4)

    @Test fun lostOnTheWayIsAskedForAgain() = drain(10..60, lost = mapOf(30 to 1, 31 to 1), requests = 2)

    @Test fun neverArrivingPageIsGivenUp() = drain(10..60, lost = mapOf(30 to ALWAYS), never = setOf(30), requests = 4)

    @Test fun manyDamagedPagesInARow() =
        drain(10..60, damaged = (20..50).associateWith { ALWAYS }, saved = (20..50).toSet())

    @Test fun limitHoldsWhenTheLinkDropsWhileAsking() {
        pendant = Pendant(10..40, mapOf(25 to ALWAYS), emptyMap())
        pendant.onRequest = {
            if (it == 3) {
                pendant.engine.onDeviceDisconnected("AA")
                pendant.engine.onDeviceReady("AA")
            }
        }
        pendant.await { pendant.left().isEmpty() }
        assertEquals((10..40).filter { it != 25 }, pendant.kept())
        assertTrue(pendant.savedFile(25).exists())
        assertTrue("asked ${pendant.requests} times", pendant.requests <= 5)
    }

    @Test fun signedOutKeepsTheDamagedPageOnThePendant() {
        settings("")
        pendant = Pendant(10..40, mapOf(25 to ALWAYS), emptyMap())
        pendant.await { pendant.requests >= 5 }
        assertEquals((25..40).toList(), pendant.left())
    }

    @Test fun switchedOffWhileAskingLeavesTheModeToDart() {
        pendant = Pendant(10..40, mapOf(25 to ALWAYS), emptyMap())
        pendant.onRequest = { if (it == 2) settings("person", batch = false) }
        pendant.await { pendant.requests == 2 }
        Thread.sleep(2_500)
        assertEquals(listOf(true, false, true), pendant.modes.toList())
    }

    private fun field(tag: Int, value: ByteArray) =
        byteArrayOf(tag.toByte()) + LimitlessProtocol.encodeVarint(value.size.toLong()) + value

    private fun rawPage(page: Int, readable: Boolean): ByteArray {
        val frame = byteArrayOf(if (readable) 0xb8.toByte() else 0, page.toByte()) + ByteArray(38) { 0x55 }
        return byteArrayOf(0x08) + LimitlessProtocol.encodeVarint(1_797_000_000_000 + page * 1400L) +
            field(0x1a, field(0x12, field(0x12, frame)))
    }

    /** Serves its unconfirmed pages from the oldest on, and erases every page up to a confirmed number. */
    private inner class Pendant(range: IntRange, damaged: Map<Int, Int>, lost: Map<Int, Int>) {
        private val pages = range.toSortedSet()
        private val damaged = damaged.toMutableMap()
        private val lost = lost.toMutableMap()
        private val neverSent = lost.filterValues { it == ALWAYS }.keys
        private val newest = range.last
        private var oldest = range.first
        private var serving = 0
        private var packet = 0
        private var failure: String? = null
        val modes = mutableListOf<Boolean>()
        @Volatile var requests = 0
        var onRequest: (Int) -> Unit = {}
        private val writer = LimitlessBatchAudioWriter(context)
        val engine = LimitlessFlashDrainEngine(context, writer, 20) { _, data -> received(data) }.also { it.onDeviceReady("AA") }

        @Synchronized fun left() = pages.toList()

        fun savedFile(page: Int): File {
            val account = MessageDigest.getInstance("SHA-256").digest("person".toByteArray()).joinToString("") { "%02x".format(it) }
            return File(context.filesDir, "limitless_damaged_pages/$account/7_$page.page")
        }

        /** The page numbers written to the recordings, in order. */
        fun kept(): List<Int> = recordings.root.listFiles()!!.filter { ".bin" in it.name }.sortedBy { it.name }.flatMap {
            val bytes = ByteBuffer.wrap(it.readBytes()).order(ByteOrder.LITTLE_ENDIAN)
            generateSequence {
                if (bytes.remaining() < 4) null else ByteArray(bytes.int).also(bytes::get)[1].toInt()
            }.toList()
        }

        private fun notify(payload: ByteArray) =
            engine.handleCharacteristic("AA", SERVICE, RX, LimitlessProtocol.encodeBleWrapper(++packet, payload))

        private fun received(data: ByteArray) {
            val payload = LimitlessProtocol.parseBlePacket(data)!!.payload
            when (payload[0].toInt() and 0xFF) {
                0xaa -> synchronized(this) {
                    if (pages.isEmpty()) return
                    val state = byteArrayOf(0x08) + LimitlessProtocol.encodeVarint(oldest.toLong()) + byteArrayOf(0x10) +
                        LimitlessProtocol.encodeVarint(newest.toLong()) + byteArrayOf(0x18, 7, 0x20, 100, 0x28, 100)
                    notify(field(0x2a, field(0x2a, state)) + ByteArray(8))
                }
                0x3a -> synchronized(this) {
                    val upTo = LimitlessProtocol.decodeVarint(payload, 3).first.toInt()
                    val written = kept()
                    for (page in pages.filter { it <= upTo }) {
                        if (page !in written && page !in neverSent && !savedFile(page).exists()) {
                            failure = "page $page erased, but neither kept nor saved"
                        }
                        pages.remove(page)
                    }
                    oldest = maxOf(oldest, upTo + 1)
                }
                0x42 -> {
                    val on = payload[3].toInt() == 1
                    val run = synchronized(this) {
                        modes += on
                        if (on) requests++
                        ++serving
                    }
                    if (on) {
                        thread { serve(run) }
                        onRequest(requests)
                    }
                }
            }
        }

        private fun serve(run: Int) {
            for (page in left()) {
                Thread.sleep(1)
                synchronized(this) {
                    if (serving != run) return
                    if (page !in pages || take(lost, page)) return@synchronized
                    val raw = rawPage(page, readable = !take(damaged, page))
                    notify(field(0x12, byteArrayOf(0x10, 7, 0x28) + LimitlessProtocol.encodeVarint(page.toLong()) + field(0x32, raw)))
                }
            }
        }

        private fun take(times: MutableMap<Int, Int>, page: Int): Boolean {
            val left = times[page] ?: 0
            if (left > 0) times[page] = left - 1
            return left > 0
        }

        fun await(done: () -> Boolean) {
            val end = System.currentTimeMillis() + 40_000
            while (!done()) {
                assertNull(failure)
                assertTrue("left ${left()}, kept ${kept()}, asked $requests times", System.currentTimeMillis() < end)
                Thread.sleep(10)
            }
            assertNull(failure)
        }
    }
}
