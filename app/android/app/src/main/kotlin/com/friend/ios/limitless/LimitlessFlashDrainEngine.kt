package com.friend.ios.limitless

import com.friend.ios.ble.OmiBleManager
import com.friend.ios.batch.LimitlessBatchAudioWriter

import android.content.Context
import android.content.SharedPreferences
import android.util.Log
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

/**
 * Native flash-drain engine for the Limitless pendant (Transcribe Later).
 *
 * With batch mode on, the pendant records to its onboard flash (the Dart connector
 * suppresses live streaming). This engine periodically drains that flash with the
 * Flutter engine idle or dead: it queries the storage state (msg21), switches the
 * pendant into download mode (msg8 {1,0}), reassembles the pushed flash pages,
 * appends the extracted opus frames to [LimitlessBatchAudioWriter], and ACKs (msg7)
 * — strictly after an fsync barrier, because an ACK deletes the pendant's copy.
 * When caught up (or stalled) it returns the pendant to record-to-flash ({0,0}).
 * A damaged page is asked for again before anything after it is ACKed ([LimitlessPageCheck]).
 *
 * Runs inside [OmiBleForegroundService]; all state is confined to a single-thread
 * executor. Wire codec lives in [LimitlessProtocol] (pure, unit-tested against the
 * golden fixtures shared with the Dart connector).
 */
class LimitlessFlashDrainEngine internal constructor(
    private val context: Context,
    private val writer: LimitlessBatchAudioWriter,
    /** Divides every wait; 1 except in tests. */
    private val speed: Long,
    private val send: (address: String, data: ByteArray) -> Unit,
) {
    constructor(context: Context, writer: LimitlessBatchAudioWriter) : this(context, writer, 1, { address, data -> writeToPendant(address, data) })

    companion object {
        private const val TAG = "OmiBle.LimitlessDrain"
        private const val FLUTTER_PREFS = "FlutterSharedPreferences"
        private const val CYCLE_MS = 90_000L
        private const val FIRST_CYCLE_DELAY_MS = 5_000L
        private const val STATUS_TIMEOUT_MS = 8_000L
        private const val STALL_MS = 30_000L
        private const val STALL_CHECK_MS = 5_000L
        private const val ACK_EVERY_PAGES = 25
        private const val STORAGE_FULL_FRACTION = 0.05
        private const val MODE_SETTLE_MS = 500L
        private const val SERVICE_UUID = "632de001-604c-446b-a80f-7963e950f3fb"
        private const val TX_CHAR_UUID = "632de002-604c-446b-a80f-7963e950f3fb"

        private fun writeToPendant(address: String, data: ByteArray) {
            OmiBleManager.instance.writeCharacteristic(address, SERVICE_UUID, TX_CHAR_UUID, data) { result ->
                result.exceptionOrNull()?.let { Log.w(TAG, "TX write failed: ${it.message}") }
            }
        }
    }

    private enum class Phase { IDLE, AWAITING_STATUS, DRAINING }

    private val executor = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, "limitless-drain").apply { isDaemon = true }
    }

    // All fields below are executor-confined.
    private var phase = Phase.IDLE
    private var deviceAddress: String? = null
    private var messageIndex = 0
    private var requestId = 0L
    private val fragments = LimitlessFragmentAssembler { seq, numFrags ->
        Log.w(TAG, "dropped fragment outside its message: seq=$seq numFrags=$numFrags")
    }
    private var endPage = 0
    private var maxSeenPageIndex = -1
    private var lastAppendedPageIndex = -1
    private var lastAckedPageIndex = -1
    private var pagesSinceAck = 0
    private val pageCheck = LimitlessPageCheck()
    private var drainId = 0
    private var givenUpUnreadable = 0
    private var givenUpMissing = 0
    private var lastPageAtMs = 0L
    private var cycleTask: ScheduledFuture<*>? = null
    private var statusTimeoutTask: ScheduledFuture<*>? = null
    private var stallCheckTask: ScheduledFuture<*>? = null

    fun onDeviceReady(address: String) {
        executor.execute {
            val config = loadConfig()
            if (config != null && !config.deviceId.equals(address, ignoreCase = true)) return@execute
            deviceAddress = address
            if (phase != Phase.DRAINING) setBoolPref("pendantDraining", false)
            cycleTask?.cancel(false)
            cycleTask = executor.scheduleWithFixedDelay({ runCycle() }, FIRST_CYCLE_DELAY_MS / speed, CYCLE_MS / speed, TimeUnit.MILLISECONDS)
        }
    }

    fun onDeviceDisconnected(address: String) {
        executor.execute {
            if (!address.equals(deviceAddress, ignoreCase = true)) return@execute
            cycleTask?.cancel(false)
            cycleTask = null
            resetDrainState("disconnected")
            deviceAddress = null
            messageIndex = 0
            requestId = 0
            writer.stop("ble_disconnected")
        }
    }

    fun stop(reason: String) {
        executor.execute {
            cycleTask?.cancel(false)
            cycleTask = null
            resetDrainState(reason)
        }
        writer.stop(reason)
    }

    fun handleCharacteristic(address: String, serviceUuid: String, characteristicUuid: String, value: ByteArray) {
        val config = loadConfig() ?: return
        if (!config.deviceId.equals(address, ignoreCase = true)) return
        if (!config.serviceUuid.equals(serviceUuid, ignoreCase = true)) return
        if (!config.characteristicUuid.equals(characteristicUuid, ignoreCase = true)) return
        executor.execute { processPacket(value) }
    }

    // ── Cycle (executor) ──

    private fun runCycle() {
        val address = deviceAddress ?: return
        if (phase != Phase.IDLE) return
        val config = loadConfig()
        if (config == null) {
            writer.stop("batch_disabled")
            return
        }
        if (!config.deviceId.equals(address, ignoreCase = true)) return

        phase = Phase.AWAITING_STATUS
        write(address, LimitlessProtocol.encodeSetCurrentTime(messageIndex++, ++requestId, System.currentTimeMillis()))
        write(address, LimitlessProtocol.encodeGetDeviceStatus(messageIndex++, ++requestId))
        statusTimeoutTask?.cancel(false)
        statusTimeoutTask = executor.schedule({
            if (phase == Phase.AWAITING_STATUS) {
                Log.w(TAG, "storage status timed out — retrying next cycle")
                phase = Phase.IDLE
            }
        }, STATUS_TIMEOUT_MS / speed, TimeUnit.MILLISECONDS)
    }

    private fun processPacket(data: ByteArray) {
        if (phase == Phase.AWAITING_STATUS) {
            LimitlessProtocol.parseDeviceStatus(data)?.let { onStorageState(it) }
        }

        val packet = LimitlessProtocol.parseBlePacket(data) ?: return
        val complete = fragments.add(packet.index, packet.seq, packet.numFrags, packet.payload) ?: return

        if (phase == Phase.DRAINING) {
            for (page in LimitlessProtocol.parsePendantMessage(complete)) {
                processFlashPage(page)
            }
        }
    }

    private fun onStorageState(state: LimitlessProtocol.StorageState) {
        publishStorageState(state)
        if (phase != Phase.AWAITING_STATUS) return
        statusTimeoutTask?.cancel(false)

        val pageCount = state.newestFlashPage - state.oldestFlashPage + 1
        if (state.newestFlashPage < state.oldestFlashPage || pageCount <= 0) {
            phase = Phase.IDLE
            return
        }

        val address = deviceAddress ?: run { phase = Phase.IDLE; return }
        fragments.clear()
        endPage = state.newestFlashPage
        maxSeenPageIndex = -1
        lastAppendedPageIndex = -1
        lastAckedPageIndex = -1
        pagesSinceAck = 0
        pageCheck.begin(address, state.oldestFlashPage)
        drainId++
        lastPageAtMs = System.currentTimeMillis()
        phase = Phase.DRAINING
        setBoolPref("pendantDraining", true)
        Log.i(TAG, "drain start: pages ${state.oldestFlashPage}..${state.newestFlashPage} ($pageCount)")
        write(address, LimitlessProtocol.encodeDownloadFlashPages(messageIndex++, ++requestId, batchMode = true, realTime = false))

        stallCheckTask?.cancel(false)
        stallCheckTask = executor.scheduleWithFixedDelay({
            if (phase == Phase.DRAINING && System.currentTimeMillis() - lastPageAtMs > STALL_MS / speed) {
                finishDrain("stall")
            }
        }, STALL_CHECK_MS / speed, STALL_CHECK_MS / speed, TimeUnit.MILLISECONDS)
    }

    private fun processFlashPage(page: LimitlessProtocol.FlashPage) {
        if (phase != Phase.DRAINING) return // an earlier page of the same message ended the drain
        lastPageAtMs = System.currentTimeMillis()
        val index = page.index ?: return

        val checked = pageCheck.take(index, readable = page.unreadable == null)
        givenUpMissing += checked.missing
        when (checked.step) {
            LimitlessPageCheck.Step.SKIP -> return
            LimitlessPageCheck.Step.ASK_AGAIN -> {
                askAgain()
                return
            }
            LimitlessPageCheck.Step.GIVE_UP -> {
                val raw = page.unreadable
                val owner = flutterString(prefs(), "flutter.uid")
                if (raw == null || !LimitlessDamagedPages.save(raw, page.session, index, owner, context.filesDir)) {
                    Log.w(TAG, "damaged page not saved — it stays on the pendant")
                    finishDrain("damaged_page_not_saved")
                    return
                }
                givenUpUnreadable++
            }
            LimitlessPageCheck.Step.KEEP -> Unit
        }

        if (page.opusFrames.isNotEmpty()) {
            if (!writer.append(page.opusFrames, page.timestampMs)) {
                Log.w(TAG, "append failed (storage guard?) — pausing drain without ACKing unwritten pages")
                finishDrain("append_failed")
                return
            }
        }
        lastAppendedPageIndex = maxOf(lastAppendedPageIndex, index)
        maxSeenPageIndex = maxOf(maxSeenPageIndex, index)
        pagesSinceAck++

        if (pagesSinceAck >= ACK_EVERY_PAGES) {
            if (!ackWritten()) {
                finishDrain("fsync_failed")
                return
            }
        }
        if (maxSeenPageIndex >= endPage) {
            finishDrain("caught_up")
        }
    }

    /** ACKs the pages before the damaged one, then restarts the transfer. The pendant serves again
     *  from its oldest unACKed page, which is the damaged one. */
    private fun askAgain() {
        if (!ackWritten()) {
            finishDrain("fsync_failed")
            return
        }
        // Pages keep arriving until the stop, so further damaged ones are counted in the same round.
        val drain = drainId
        for ((wait, on) in listOf(MODE_SETTLE_MS to false, 2 * MODE_SETTLE_MS to true)) {
            executor.schedule({
                if (phase == Phase.DRAINING && drainId == drain) setDownloadMode(on)
            }, wait / speed, TimeUnit.MILLISECONDS)
        }
    }

    /** Does nothing once batch mode was turned off mid-drain: the Dart connector then owns the mode
     *  ({0,1}) and a late {0,0} here would silently stop realtime streaming. */
    private fun setDownloadMode(on: Boolean) {
        val address = deviceAddress ?: return
        if (loadConfig() == null) return
        write(address, LimitlessProtocol.encodeDownloadFlashPages(messageIndex++, ++requestId, batchMode = on, realTime = false))
    }

    /** fsync barrier, then ACK everything appended so far. Never ACKs unwritten pages.
     *  On a failed barrier the watermark rolls back to the last ACK — a later ACK is
     *  up-to-index and would otherwise cover the unconfirmed pages — and the caller
     *  must end the drain so those pages redeliver next cycle. */
    private fun ackWritten(): Boolean {
        val address = deviceAddress ?: return true
        if (lastAppendedPageIndex <= lastAckedPageIndex) return true
        if (!writer.sync()) {
            Log.w(TAG, "fsync failed — dropping ACK watermark, pages redrain next cycle")
            lastAppendedPageIndex = lastAckedPageIndex
            return false
        }
        if (givenUpUnreadable > 0 || givenUpMissing > 0) {
            Log.w(TAG, "gave up on damaged pages: unreadable=$givenUpUnreadable (saved) missing=$givenUpMissing")
            givenUpUnreadable = 0
            givenUpMissing = 0
        }
        write(address, LimitlessProtocol.encodeAcknowledgeProcessedData(messageIndex++, ++requestId, lastAppendedPageIndex))
        lastAckedPageIndex = lastAppendedPageIndex
        pagesSinceAck = 0
        return true
    }

    private fun finishDrain(reason: String) {
        if (phase != Phase.DRAINING) return
        stallCheckTask?.cancel(false)
        stallCheckTask = null
        ackWritten()
        setDownloadMode(false) // back to record-to-flash
        phase = Phase.IDLE
        setBoolPref("pendantDraining", false)
        Log.i(TAG, "drain finished ($reason): appended<=$lastAppendedPageIndex acked<=$lastAckedPageIndex end=$endPage")
    }

    private fun resetDrainState(reason: String) {
        statusTimeoutTask?.cancel(false)
        stallCheckTask?.cancel(false)
        statusTimeoutTask = null
        stallCheckTask = null
        fragments.clear()
        if (phase == Phase.DRAINING) {
            Log.i(TAG, "drain aborted ($reason): acked<=$lastAckedPageIndex")
            setBoolPref("pendantDraining", false)
        }
        phase = Phase.IDLE
    }

    // ── IO helpers ──

    private fun write(address: String, data: ByteArray) = send(address, data)

    private fun publishStorageState(state: LimitlessProtocol.StorageState) {
        val pageCount = (state.newestFlashPage - state.oldestFlashPage + 1).coerceAtLeast(0)
        try {
            val editor = prefs().edit()
            editor.putLong("flutter.pendantPagesStored", pageCount.toLong())
            if (state.totalCapturePages > 0) {
                val almostFull = state.freeCapturePages < state.totalCapturePages * STORAGE_FULL_FRACTION
                editor.putBoolean("flutter.pendantStorageAlmostFull", almostFull)
            }
            editor.apply()
        } catch (_: Exception) {
        }
    }

    private fun setBoolPref(key: String, value: Boolean) {
        try {
            prefs().edit().putBoolean("flutter.$key", value).apply()
        } catch (_: Exception) {
        }
    }

    // ── Config ──

    private val drainConfig = LimitlessDrainConfigCache()

    private fun loadConfig(): LimitlessDrainConfig? {
        val prefs = prefs()
        // Typed reads. SharedPreferences.getAll() copies the whole Flutter map
        // and this runs on every BLE notification, including live audio.
        if (!flutterBoolean(prefs, "flutter.batchModeEnabled")) return null
        return drainConfig.load(true, flutterString(prefs, "flutter.nativeBleStreamConfig"))
    }

    private fun prefs() = context.getSharedPreferences(FLUTTER_PREFS, Context.MODE_PRIVATE)

    private fun flutterBoolean(prefs: SharedPreferences, key: String): Boolean = try {
        prefs.getBoolean(key, false)
    } catch (_: ClassCastException) {
        false
    }

    private fun flutterString(prefs: SharedPreferences, key: String): String? = try {
        prefs.getString(key, null)
    } catch (_: ClassCastException) {
        null
    }
}

/**
 * Reassembles a Limitless BLE message from its fragments (iOS: `LimitlessFragmentAssembler` in
 * `LimitlessFlashDrainEngine.swift`; Dart: `limitless_fragment_assembler.dart`). A message is emitted
 * only when every fragment `0 until numFrags` is present, so a lost fragment never splices a hole into
 * a flash page. A fragment outside its message is dropped, a fragment declaring a different count
 * restarts its message, and messages more than [WINDOW] indices
 * from the newest packet are evicted, so packets lost for the rest of a connection never grow the
 * buffer. Not thread-safe; the drain engine confines it to its executor.
 */
internal class LimitlessFragmentAssembler(
    private val onDropped: (seq: Int, numFrags: Int) -> Unit = { _, _ -> },
) {
    companion object {
        const val WINDOW = 64
    }

    private val buffer = mutableMapOf<Int, MutableMap<Int, ByteArray>>()
    private val counts = mutableMapOf<Int, Int>()

    /** Messages waiting for a fragment. */
    val pending: Int get() = buffer.size

    /** The complete message once [payload] was its last missing fragment, else null. */
    fun add(index: Int, seq: Int, numFrags: Int, payload: ByteArray): ByteArray? {
        if (numFrags <= 0 || seq < 0 || seq >= numFrags) {
            onDropped(seq, numFrags)
            return null
        }
        if (buffer.size > WINDOW) {
            buffer.keys.removeAll { Math.abs(it.toLong() - index.toLong()) > WINDOW }
            counts.keys.retainAll(buffer.keys)
        }
        // A fragment declaring a different count belongs to another message under the same index:
        // restart the message, so a stale fragment can never fill a gap in the new one.
        if (counts[index] != numFrags) {
            counts[index] = numFrags
            buffer[index] = mutableMapOf()
        }
        val fragments = buffer.getValue(index)
        fragments[seq] = payload
        var totalSize = 0
        for (i in 0 until numFrags) {
            totalSize += (fragments[i] ?: return null).size
        }
        val message = ByteArray(totalSize)
        var offset = 0
        for (i in 0 until numFrags) {
            val part = fragments.getValue(i)
            part.copyInto(message, offset)
            offset += part.size
        }
        buffer.remove(index)
        counts.remove(index)
        return message
    }

    fun clear() {
        buffer.clear()
        counts.clear()
    }
}
