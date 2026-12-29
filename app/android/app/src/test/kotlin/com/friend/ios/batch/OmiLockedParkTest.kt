package com.friend.ios.batch

import android.app.Application
import android.content.Context
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class OmiLockedParkTest {
    @get:Rule val folder = TemporaryFolder()
    private val context get() = RuntimeEnvironment.getApplication()
    private val prefs get() = context.getSharedPreferences(BaseBatchAudioWriter.FLUTTER_PREFS, Context.MODE_PRIVATE)
    private fun config(dir: File): JSONObject {
        prefs.edit().clear().putString("flutter.uid", "owner").commit()
        return JSONObject("""{"deviceId":"device","deviceType":"omi","serviceUuid":"svc","characteristicUuid":"audio",
            "uid":"owner","recordingSessionId":"session","codec":"opus_fs320","sampleRate":16000}""").put("dir", dir.path)
    }

    private fun packet(writer: OmiBatchAudioWriter, byte: Byte = 5) =
        writer.handleCharacteristic("DEVICE", "svc", "audio", byteArrayOf(0, 0, 0, byte))

    @Test fun interceptMuteAndExit() {
        val writer = OmiBatchAudioWriter(context)
        assertTrue(writer.enterLockedPark(config(folder.root)))
        assertFalse(writer.handleCharacteristic("other", "svc", "audio", byteArrayOf(1)))
        repeat(10) { assertTrue(packet(writer)) }
        prefs.edit().putBoolean("flutter.deviceMuted", true).commit()
        assertTrue(packet(writer, 7))
        val file = writer.exitLockedPark().single()
        assertArrayEquals(ByteArray(50) { byteArrayOf(1, 0, 0, 0, 5)[it % 5] }, file.readBytes())
        assertEquals("owner", JSONObject(File(file.path + ".park.json").readText()).getString("uid"))
        assertFalse(packet(writer))
    }

    @Test fun onlyHandoffCutUsesLiveIdentityInStampAndDeferredUpload() {
        val pending = mutableListOf<JSONObject>()
        val writer = OmiBatchAudioWriter(context) { _, _, args -> pending.add(args) }
        assertTrue(writer.enterLockedPark(config(folder.root).put("apiBaseUrl", "https://stub.test/")))
        repeat(3) {
            assertTrue(packet(writer))
            writer.stop("rotate")
        }
        val files = writer.exitLockedPark()
        val stamps = files.map { JSONObject(File(it.path + ".park.json").readText()) }
        assertTrue(stamps.all { it.getString("uid") == "owner" })
        // Build requests after every cut, as WorkManager may do after a network outage.
        val ids = stamps.map { it.opt("recordingSessionId") }
        val queries = pending.map { OmiLockedParkUploader.uploadUrl(it).query }
        assertEquals(listOf("session", null, null, "recording_session_id=session", null, null), ids + queries)
        assertTrue(stamps.drop(1).all { it.getBoolean("postHandoff") })
    }

    @Test fun openingFailureReturnsTheOriginalPacketAndRetiresPark() {
        val writer = OmiBatchAudioWriter(context)
        assertTrue(writer.enterLockedPark(config(folder.newFile())))
        assertFalse(packet(writer))
        assertFalse(writer.lockedParkActive)
    }

    @Test fun gapFinalizesWithoutAnotherPacket() {
        val writer = OmiBatchAudioWriter(context)
        assertTrue(writer.enterLockedPark(config(folder.root)))
        assertTrue(packet(writer))
        writer.stop("ble_disconnected")
        assertTrue(folder.root.listFiles()!!.any { it.name.endsWith(".bin") })
        assertEquals(1, writer.exitLockedPark().size)
    }

    @Test fun manualCaptureWins() {
        val writer = OmiBatchAudioWriter(context)
        val args = config(folder.root)
        prefs.edit().putBoolean("flutter.batchModeEnabled", true).commit()
        assertFalse(writer.enterLockedPark(args))
    }

    @Test fun onlyAcknowledgedJobCreatesReceiptAndNeverDeletesBytes() {
        val file = folder.newFile()
        val bytes = "abc".toByteArray()
        file.writeBytes(bytes)
        val receipt = File(file.path + ".uploaded.json")
        for (status in listOf(0, 401, 500)) OmiLockedParkUploader.saveReceipt(file, bytes, status, """{"job_id":"bad"}""")
        OmiLockedParkUploader.saveReceipt(file, bytes, 202, """{"status":"kept_on_device"}""")
        assertFalse(receipt.exists())
        OmiLockedParkUploader.saveReceipt(file, bytes, 202, """{"job_id":"good"}""")
        val job = JSONObject(receipt.readText())
        assertEquals("good", job.getString("syncJobId"))
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", job.getString("sha256"))
        assertArrayEquals(bytes, file.readBytes())
    }

    // SCA-9445: offline, an unconstrained start only failed (and could renew the token) once per cut.
    @Test fun `a park cut upload waits for a connected network`() {
        val request = OmiLockedParkUploader.request("audio_cut.bin")
        assertEquals(androidx.work.NetworkType.CONNECTED, request.workSpec.constraints.requiredNetworkType)
        assertEquals("audio_cut.bin", request.workSpec.input.getString("name"))
    }
}
