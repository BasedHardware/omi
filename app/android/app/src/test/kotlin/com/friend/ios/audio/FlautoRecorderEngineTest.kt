package com.friend.ios.audio

import android.app.Application
import android.media.AudioRecord
import android.os.Looper
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowAudioRecord
import xyz.canardoux.TauEngine.Flauto.t_CODEC
import xyz.canardoux.TauEngine.Flauto.t_LOG_LEVEL
import xyz.canardoux.TauEngine.FlautoRecorder
import xyz.canardoux.TauEngine.FlautoRecorderCallback
import xyz.canardoux.TauEngine.FlautoRecorderEngine
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

// The vendored flutter_sound engine (app/android/flutter_sound_core) reads the mic off the
// main looper. These tests drive it through Robolectric's AudioRecord with a fake source.
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], manifest = Config.NONE, application = Application::class)
class FlautoRecorderEngineTest {
    private val delivered = CopyOnWriteArrayList<ByteArray>()
    private val audioRecord = AtomicReference<AudioRecord>()
    private val engine = FlautoRecorderEngine()

    private val callback = object : FlautoRecorderCallback {
        override fun openRecorderCompleted(success: Boolean) {}
        override fun startRecorderCompleted(success: Boolean) {}
        override fun stopRecorderCompleted(success: Boolean, url: String?) {}
        override fun pauseRecorderCompleted(success: Boolean) {}
        override fun resumeRecorderCompleted(success: Boolean) {}
        override fun updateRecorderProgressDbPeakLevel(normalizedPeakLevel: Double, duration: Long) {}
        override fun recordingData(data: ByteArray) { delivered.add(data) }
        override fun recordingDataFloat32(data: java.util.ArrayList<FloatArray>?) {}
        override fun recordingDataInt16(data: java.util.ArrayList<ByteArray>?) {}
        override fun log(level: t_LOG_LEVEL?, msg: String?) {}
    }

    /** Each read returns what [next] says; it runs on the engine's reader thread. */
    private fun source(next: (call: Int, size: Int) -> Int) {
        val calls = AtomicInteger()
        ShadowAudioRecord.setSourceProvider { record ->
            audioRecord.set(record)
            object : ShadowAudioRecord.AudioRecordSource {
                override fun readInByteArray(data: ByteArray, offset: Int, size: Int, blocking: Boolean): Int {
                    assertTrue("engine must use blocking reads", blocking)
                    val n = next(calls.getAndIncrement(), size)
                    for (i in 0 until maxOf(n, 0)) data[offset + i] = 1
                    return n
                }
            }
        }
    }

    private fun start() = engine._startRecorder(
        1, true, 16000, 0, 8192, t_CODEC.pcm16, null, 1, false, false, FlautoRecorder(callback),
    )

    private fun readerThread() = Thread.getAllStackTraces().keys.firstOrNull { it.name == "FlautoRecorderEngine" }

    private fun awaitIgnoringInterrupts(latch: CountDownLatch) {
        while (true) {
            try {
                latch.await()
                return
            } catch (_: InterruptedException) {
            }
        }
    }

    private fun idleMain() = shadowOf(Looper.getMainLooper()).idle()

    @Before fun setUp() = delivered.clear()

    @After fun tearDown() = ShadowAudioRecord.clearSource()

    @Test fun deliversEachReadOnMainWhileRecording() {
        val blockThird = CountDownLatch(1)
        val third = CountDownLatch(1)
        source { call, size ->
            if (call < 2) return@source size
            third.countDown()
            blockThird.await()
            0
        }
        start()
        assertTrue(third.await(5, TimeUnit.SECONDS))
        assertTrue("nothing is delivered off the main looper", delivered.isEmpty())
        idleMain()
        assertEquals(listOf(3200, 3200), delivered.map { it.size })
        blockThird.countDown()
        engine._stopRecorder()
    }

    @Test fun stopDuringAReadDeliversNothingAfterStop() {
        val secondRead = CountDownLatch(1)
        val finishRead = CountDownLatch(1)
        source { call, size ->
            if (call == 0) return@source size // queued on main, not yet delivered
            secondRead.countDown()
            awaitIgnoringInterrupts(finishRead) // then ends with a partial buffer after stop
            size / 2
        }
        start()
        assertTrue(secondRead.await(5, TimeUnit.SECONDS))
        Thread { Thread.sleep(100); finishRead.countDown() }.start()

        engine._stopRecorder()
        idleMain()

        assertTrue("no audio reaches the plugin after stop", delivered.isEmpty())
        assertFalse(readerThread()?.isAlive ?: false)
        assertEquals(AudioRecord.STATE_UNINITIALIZED, audioRecord.get().state)
    }

    @Test fun joinTimeoutLeavesTeardownToTheReader() {
        val inRead = CountDownLatch(1)
        val finishRead = CountDownLatch(1)
        source { _, size ->
            inRead.countDown()
            awaitIgnoringInterrupts(finishRead) // ignores stop() and interrupts
            size
        }
        start()
        assertTrue(inRead.await(5, TimeUnit.SECONDS))

        engine._stopRecorder() // gives up after its 1 s wait
        val reader = readerThread()!!
        assertTrue(reader.isAlive)
        assertEquals("not released under a live read", AudioRecord.STATE_INITIALIZED, audioRecord.get().state)

        finishRead.countDown()
        reader.join(5000)
        idleMain()

        assertFalse(reader.isAlive)
        assertEquals("the reader released it on exit", AudioRecord.STATE_UNINITIALIZED, audioRecord.get().state)
        assertTrue(delivered.isEmpty())
    }

    @Test fun stopEndsAPausedReaderPromptly() {
        source { _, _ -> 0 } // a paused AudioRecord returns 0 at once
        start()
        Thread.sleep(50)
        val t0 = System.nanoTime()
        engine._stopRecorder()
        assertTrue(System.nanoTime() - t0 < TimeUnit.MILLISECONDS.toNanos(500))
        assertFalse(readerThread()?.isAlive ?: false)
    }

    @Test fun readErrorEndsRecordingAndResumeFails() {
        val done = CountDownLatch(1)
        source { _, _ -> done.countDown(); AudioRecord.ERROR_DEAD_OBJECT }
        start()
        assertTrue(done.await(5, TimeUnit.SECONDS))
        readerThread()?.join(5000)
        assertFalse("no reader is left to resume", engine.resumeRecorder())
        engine._stopRecorder()
    }
}
