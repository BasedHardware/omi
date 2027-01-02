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

    @Test fun `recreated streamer cannot reclaim a handoff from saved Flutter config`() {
        CaptureAdmissionLatch.resetForTest()
        val dir = folder.newFolder()
        var now = 1_766_850_000_000L
        val saved = config(dir)
        prefs.edit()
            .putString("flutter.nativeBleStreamConfig", saved.toString())
            .putBoolean("flutter.nativeBleStreamingEnabled", true)
            .putString("flutter.nativeAuthToken", "token")
            .putBoolean("flutter.androidBgBatchJournalEnabled", true)
            .putString("flutter.batchAudioDir", dir.absolutePath)
            .putBoolean("flutter.autoSyncOfflineRecordings", true)
            .putBoolean("flutter.nativeBackgroundPrivateCloudSyncEnabled", true)
            .putString("flutter.nativeBackgroundPrivateCloudSyncUid", "owner")
            .putString("flutter.nativeLocalPreviewGrantUid", "owner")
            .putLong("flutter.nativeLocalPreviewGrantExpiresAtMs", now + 86_400_000L)
            .commit()

        fun restartAndCapture(): JSONObject {
            val dispatched = mutableListOf<File>()
            val streamer = OmiBackgroundAudioStreamer(
                SharedPreferencesValues(prefs), { _, _ -> error("unexpected socket") },
                { false }, { now }, { _, _ -> }, { _, _ -> },
                dispatchUpload = { file, _ -> dispatched.add(file) },
                availableBytes = { 1024L * 1024 * 1024 },
            )
            streamer.handleCharacteristic("DEVICE", "svc", "audio", byteArrayOf(0, 0, 0, 21))
            streamer.seal("service_stopped")
            now += 60_000L
            return JSONObject(File(dispatched.single().path + ".batch-journal").readText())
        }

        assertEquals("session", restartAndCapture().getString("recording_session_id"))
        val claims = SharedPreferencesValues(prefs)
        assertTrue(claims.claimJournalHandoff("another-owner", "device", "session"))
        assertTrue(claims.claimJournalHandoff("owner", "another-device", "session"))
        assertFalse(claims.claimJournalHandoff("owner", "DEVICE", "session"))
        val afterRestart = restartAndCapture()
        assertEquals("/v2/sync-local-files", AndroidBackgroundBatchUploadWorker.uploadPath(afterRestart))
        assertFalse(afterRestart.has("recording_session_id"))
        assertTrue(afterRestart.getBoolean("post_handoff"))
        assertEquals(saved.toString(), prefs.getString("flutter.nativeBleStreamConfig", null))

        saved.put("recordingSessionId", "next")
        prefs.edit().putString("flutter.nativeBleStreamConfig", saved.toString()).commit()
        assertEquals("next", restartAndCapture().getString("recording_session_id"))
    }

    private fun packet(writer: OmiBatchAudioWriter, byte: Byte = 5) =
        writer.handleCharacteristic("DEVICE", "svc", "audio", byteArrayOf(0, 0, 0, byte))

    @Test fun separateRecordingsKeepTheirAudioAndCaptureTime() {
        CaptureAdmissionLatch.resetForTest()
        for (overflow in listOf(false, true)) {
            val dir = folder.newFolder()
            val saved = config(dir)
            prefs.edit()
                .putBoolean("flutter.batchModeEnabled", !overflow)
                .putBoolean("flutter.onDeviceOverflowActive", overflow)
                .putString("flutter.nativeBleStreamConfig", saved.toString())
                .putString("flutter.batchAudioDir", dir.path)
                .commit()
            val writer = OmiBatchAudioWriter(context)
            packet(writer, 1)
            if (overflow) writer.stop("disconnected")
            else prefs.edit().putBoolean("flutter.batchCutRequested", true).commit()
            packet(writer, 2)
            writer.stop("test")

            val files = dir.listFiles()!!.filter { it.extension == "bin" }
            assertEquals(2, files.size)
            for (file in files) {
                val fields = file.nameWithoutExtension.split('_')
                assertEquals(if (overflow) "omibatchoverflow" else "omibatch", fields[1])
                assertEquals(fields[fields.size - 3], fields.last())
                assertTrue(fields.last().toLong() > 0)
            }
            assertEquals(setOf(listOf<Byte>(1, 0, 0, 0, 1), listOf<Byte>(1, 0, 0, 0, 2)),
                files.map { it.readBytes().toList() }.toSet())
        }
    }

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
