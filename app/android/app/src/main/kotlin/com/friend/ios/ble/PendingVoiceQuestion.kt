package com.friend.ios.ble

import java.io.File
import java.util.Base64
import java.util.UUID
import org.json.JSONArray
import org.json.JSONObject

/**
 * Pendant button presses while no Flutter engine runs: the app was closed and the foreground
 * service keeps the pendant connected. Same behaviour and file as iOS `OmiPendingVoiceQuestion`:
 * the first tap starts a question, the second (or 15 s) ends it, and Dart sends the saved file
 * (`capture_voice_questions.dart`) once an engine runs. A press that cannot be honoured gets the
 * long failure pulse, so it is never lost in silence.
 */
internal class PendingVoiceQuestion(
    private val directory: File,
    private val haptic: (address: String, level: Int) -> Unit,
    private val schedule: (delayMs: Long, task: () -> Unit) -> Unit,
    private val onLost: () -> Unit,
    private val nowMs: () -> Long = System::currentTimeMillis,
) {
    companion object {
        const val DIRECTORY_NAME = "pendant-voice-pending"
        const val MAX_MS = 15_000L
        private const val HEADER_SIZE = 3
        private const val MAX_FRAMES = 2000 // 15 s of 10 ms codec frames, with room for retransmits.

        // Pulse lengths Dart uses for the same moments (capture_voice_questions.dart).
        const val PULSE_STOPPED = 1
        const val PULSE_STARTED = 2
        const val PULSE_FAILED = 3

        /** Firmware button payload: little-endian UInt32 state, 1 = single tap, 2 = double tap. */
        fun state(value: ByteArray): Int? =
            if (value.size < 4 || value[1] != 0.toByte() || value[2] != 0.toByte() || value[3] != 0.toByte()) null
            else value[0].toInt() and 0xFF
    }

    private class Question(val address: String, val startedAt: Long, val owner: String) {
        val frames = mutableListOf<ByteArray>()
    }

    @Volatile private var question: Question? = null

    /**
     * [paused]: the person paused recording, so the pendant sends no audio to ask with.
     * [owner]: the account the question belongs to; Dart sends it from no other.
     */
    @Synchronized
    fun press(address: String, value: ByteArray, paused: Boolean, owner: String) {
        val open = question
        when (state(value)) {
            1 -> when {
                open != null && open.address == address -> finish(open, stoppedByTap = true)
                paused || owner.isEmpty() || open != null -> {
                    haptic(address, PULSE_FAILED)
                    onLost()
                }
                else -> {
                    val started = Question(address, nowMs(), owner)
                    question = started
                    haptic(address, PULSE_STARTED)
                    schedule(MAX_MS) { timeUp(started) }
                }
            }
            // Finish, pause and star are run by Dart. Say that this one did nothing.
            2 -> haptic(address, PULSE_FAILED)
        }
    }

    fun audio(address: String, packet: ByteArray) {
        if (question == null) return
        synchronized(this) {
            val open = question ?: return
            if (open.address != address || packet.size <= HEADER_SIZE || open.frames.size >= MAX_FRAMES) return
            open.frames.add(packet.copyOfRange(HEADER_SIZE, packet.size))
        }
    }

    /** The app opened and Dart takes the next tap: keep what was heard so far, as iOS does. */
    @Synchronized
    fun handOver() {
        question?.let { finish(it, stoppedByTap = false) }
    }

    @Synchronized
    private fun timeUp(started: Question) {
        if (question === started) finish(started, stoppedByTap = false)
    }

    private fun finish(ended: Question, stoppedByTap: Boolean) {
        question = null
        val saved = save(ended)
        if (!saved) onLost()
        if (!saved) haptic(ended.address, PULSE_FAILED) else if (stoppedByTap) haptic(ended.address, PULSE_STOPPED)
    }

    private fun save(ended: Question): Boolean {
        if (ended.frames.isEmpty()) return false
        val encoder = Base64.getEncoder()
        val json = JSONObject()
            .put("version", 1)
            .put("peripheral_uuid", ended.address)
            .put("owner", ended.owner)
            .put("created_at_ms", ended.startedAt)
            .put("frames", JSONArray(ended.frames.map(encoder::encodeToString)))
        return try {
            directory.mkdirs()
            // Dart reads only .json files, so a half-written one is never sent.
            val part = File(directory, "${ended.startedAt}-${UUID.randomUUID()}.part")
            part.writeText(json.toString())
            part.renameTo(File(directory, part.nameWithoutExtension + ".json"))
        } catch (_: Exception) {
            false
        }
    }
}
