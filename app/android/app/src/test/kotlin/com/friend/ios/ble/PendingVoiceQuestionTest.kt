package com.friend.ios.ble

import java.io.File
import java.util.Base64
import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** Button presses with the app closed. The file must match what iOS saves and Dart reads. */
class PendingVoiceQuestionTest {
    @get:Rule val folder = TemporaryFolder()

    private val pulses = mutableListOf<Int>()
    private val timers = mutableListOf<Pair<Long, () -> Unit>>()
    private var lost = 0
    private val directory by lazy { File(folder.root, PendingVoiceQuestion.DIRECTORY_NAME) }
    private val questions by lazy {
        PendingVoiceQuestion(directory, { _, level -> pulses += level }, { ms, task -> timers += ms to task }, { lost++ }, { 1_797_000_000_500L })
    }

    private fun press(state: Int, paused: Boolean = false, address: String = "PENDANT-1", owner: String = "fixture-owner") =
        questions.press(address, byteArrayOf(state.toByte(), 0, 0, 0), paused, owner)

    private fun files() = directory.listFiles().orEmpty().toList()

    @Test fun `two taps save the question between them for Dart`() {
        questions.audio("PENDANT-1", byteArrayOf(1, 0, 0, 99)) // before the question
        press(1)
        questions.audio("PENDANT-1", byteArrayOf(2, 0, 0)) // header only
        questions.audio("PENDANT-1", byteArrayOf(3, 0, 0, 10, 11, 12))
        questions.audio("OTHER", byteArrayOf(3, 0, 0, 7))
        press(1)

        assertEquals(listOf(PendingVoiceQuestion.PULSE_STARTED, PendingVoiceQuestion.PULSE_STOPPED), pulses)
        assertEquals(0, lost)
        val file = files().single()
        assertEquals("json", file.extension)
        val json = JSONObject(file.readText())
        assertEquals(1, json.getInt("version"))
        assertEquals("PENDANT-1", json.getString("peripheral_uuid"))
        assertEquals("fixture-owner", json.getString("owner"))
        assertEquals(1_797_000_000_500L, json.getLong("created_at_ms"))
        assertEquals(1, json.getJSONArray("frames").length())
        assertArrayEquals(byteArrayOf(10, 11, 12), Base64.getDecoder().decode(json.getJSONArray("frames").getString(0)))
    }

    @Test fun `a question nobody ends is saved after 15 seconds, once`() {
        press(1)
        questions.audio("PENDANT-1", byteArrayOf(0, 0, 0, 5))
        val (delay, timeUp) = timers.single()
        assertEquals(15_000L, delay)
        timeUp()
        timeUp()
        assertEquals(1, files().size)
    }

    @Test fun `with nobody signed in a tap is refused`() {
        press(1, owner = "")
        assertEquals(listOf(PendingVoiceQuestion.PULSE_FAILED), pulses)
        assertEquals(1, lost)
        assertEquals(0, timers.size)
    }

    @Test fun `opening the app keeps a question that is still open`() {
        questions.handOver()
        assertEquals(emptyList<Int>(), pulses)
        press(1)
        questions.audio("PENDANT-1", byteArrayOf(0, 0, 0, 5))
        questions.handOver()
        timers.single().second()
        assertEquals(1, files().size)
        assertEquals(0, lost)
    }

    @Test fun `an old timer does not end the next question`() {
        press(1)
        questions.audio("PENDANT-1", byteArrayOf(0, 0, 0, 5))
        press(1)
        press(1)
        timers.first().second()
        questions.audio("PENDANT-1", byteArrayOf(0, 0, 0, 6))
        press(1)
        assertEquals(2, files().size)
    }

    @Test fun `a question without audio is counted and buzzes failure`() {
        press(1)
        press(1)
        assertEquals(listOf(PendingVoiceQuestion.PULSE_STARTED, PendingVoiceQuestion.PULSE_FAILED), pulses)
        assertEquals(1, lost)
        assertEquals(emptyList<File>(), files())
    }

    @Test fun `a tap while paused and a double tap buzz failure and record nothing`() {
        press(1, paused = true)
        press(2)
        assertEquals(listOf(PendingVoiceQuestion.PULSE_FAILED, PendingVoiceQuestion.PULSE_FAILED), pulses)
        assertEquals(1, lost)
        assertEquals(0, timers.size)
    }

    @Test fun `release states and unknown payloads are not presses`() {
        press(5)
        questions.press("PENDANT-1", byteArrayOf(1, 0, 0), false, "fixture-owner")
        assertEquals(emptyList<Int>(), pulses)
        assertNull(PendingVoiceQuestion.state(byteArrayOf(1, 1, 0, 0)))
    }
}
