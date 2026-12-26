package com.friend.ios.batch

import android.app.Application
import android.content.Context
import android.os.Looper
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.File
import java.time.Duration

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
        assertFalse(File(file.path + ".owner.json").exists()) // one owner record per recording
        assertFalse(packet(writer))
    }

    private fun offlineWriter(): OmiBatchAudioWriter {
        config(folder.root)
        prefs.edit().putBoolean("flutter.batchModeEnabled", true).putString("flutter.batchAudioDir", folder.root.path)
            .putString("flutter.nativeBleStreamConfig",
                """{"deviceId":"device","deviceType":"omi","serviceUuid":"svc","characteristicUuid":"audio","codec":"opus"}""")
            .commit()
        return OmiBatchAudioWriter(context)
    }

    @Test fun aPacketStaysItsAccountsWhileItWaitsForTheDisk() {
        val writer = offlineWriter()
        val lock = BaseBatchAudioWriter::class.java.getDeclaredField("lock").apply { isAccessible = true }.get(writer)!!
        val packet = Thread { packet(writer) }
        synchronized(lock) { // slow disk work of an earlier packet
            packet.start()
            var blocked = 0 // for a while: a passing wait for another lock is not this one
            while (blocked < 20) {
                Thread.sleep(5)
                blocked = if (packet.state == Thread.State.BLOCKED) blocked + 1 else 0
            }
            prefs.edit().putString("flutter.uid", "next").commit()
        }
        packet.join()
        writer.stop("test")
        val audio = folder.root.listFiles()!!.single { it.name.endsWith(".bin") }
        assertEquals("owner", NativeRecordingOwner.read(audio))

        // A drained Limitless page likewise.
        val limitless = LimitlessBatchAudioWriter(context)
        assertTrue(limitless.append(listOf(byteArrayOf(1)), 1_700_000_000_000, "owner"))
        assertTrue(limitless.append(listOf(byteArrayOf(2)), 1_700_000_000_000, "next"))
        limitless.stop("test")
        assertEquals(listOf("owner", "next"), listOf(1_700_000_000, 1_700_000_001).map {
            NativeRecordingOwner.read(File(folder.root, "audio_omibatchlimitless_opus_fs320_16000_1_fs320_$it.bin"))
        })
    }

    @Test fun offlineCaptureNamesTheSignedInAccountAndEndsWithSilence() {
        val writer = offlineWriter()
        assertFalse(packet(writer))
        val part = folder.root.listFiles()!!.single { it.name.endsWith(".part") }
        assertEquals("owner", NativeRecordingOwner.read(File(part.path.removeSuffix(".part"))))

        // The pendant went quiet: no next packet will close the file.
        // The looper's clock can be moved here but the wall clock the writer reads cannot, so move the last packet back.
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(31))
        assertTrue("a packet less than 30 seconds old keeps it open", part.exists())
        OmiBatchAudioWriter::class.java.getDeclaredField("lastFrameMs").apply { isAccessible = true }
            .setLong(writer, System.currentTimeMillis() - 30_000)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(31))
        assertFalse(part.exists())
        assertTrue(File(part.path.removeSuffix(".part")).exists())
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
