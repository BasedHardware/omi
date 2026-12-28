package com.friend.ios.batch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.json.JSONObject
import org.junit.rules.TemporaryFolder
import org.junit.Rule
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder

class AndroidBackgroundBatchJournalTest {
    @get:Rule val temp = TemporaryFolder()

    private class PartialWriteFailure(file: File) : RandomAccessFile(file, "rw") {
        private var writes = 0
        override fun write(b: ByteArray) {
            writes++
            if (writes == 2) {
                super.write(b, 0, 2)
                throw IOException("injected ENOSPC")
            }
            super.write(b)
        }
    }

    @Test fun writesMobileBatchWalFormatAndCheckpointsEachSecondWithoutRenaming() {
        val directory = temp.newFolder()
        var now = 1_700_000_000_000L
        val journal = AndroidBackgroundBatchJournal(directory, "owner-a", "session-a", "opus_fs320", "device-a", 1_700_000_000,
            nowMs = { now }, availableBytes = { 1024L * 1024 * 1024 })

        repeat(50) { assertTrue(journal.append(byteArrayOf(it.toByte(), 7, 8))) }
        val audio = journal.file
        assertTrue(audio.name.contains("_opus_fs320_16000_1_fs320_"))
        val metadataFile = File(audio.path + ".batch-journal")
        val metadata = JSONObject(metadataFile.readText())
        assertEquals(audio.name, metadata.getString("file_path"))
        assertEquals("owner-a", metadata.getString("owner_uid"))
        assertEquals("session-a", metadata.getString("recording_session_id"))
        assertEquals(50, metadata.getInt("total_frames"))
        assertEquals(320, metadata.getInt("frame_size"))
        assertEquals(1, metadata.getInt("seconds"))
        assertEquals(audio.length(), metadata.getLong("storage_total_bytes"))
        assertTrue(metadata.getString("file_sha256").matches(Regex("[0-9a-f]{64}")))

        val bytes = audio.readBytes()
        val header = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        repeat(50) { index ->
            assertEquals(3, header.int)
            assertEquals(index.toByte(), header.get())
            assertEquals(7.toByte(), header.get())
            assertEquals(8.toByte(), header.get())
        }
        assertFalse(File(audio.path + ".ready").exists())
        assertFalse(File(audio.path + ".uploading").exists())
        assertFalse(audio.name.endsWith(".part"))
        journal.seal("test")
        assertEquals(50, JSONObject(metadataFile.readText()).getInt("total_frames"))
    }

    @Test fun opusCodecUsesFs160And100FpsWith6000FrameCap() {
        val directory = temp.newFolder()
        val startMs = 1_766_850_000_000L
        val journal = AndroidBackgroundBatchJournal(
            directory, "owner-a", "session-a", "opus", "device-a", startMs / 1000,
            nowMs = { startMs }, availableBytes = { 1024L * 1024 * 1024 },
        )
        repeat(100) { assertTrue(journal.append(byteArrayOf(it.toByte(), 1, 2))) }
        val audio = journal.file
        assertTrue("Expected _fs160_ in ${audio.name}", audio.name.contains("_opus_16000_1_fs160_"))
        val metadataFile = File(audio.path + ".batch-journal")
        val firstSecond = JSONObject(metadataFile.readText())
        assertEquals(160, firstSecond.getInt("frame_size"))
        assertEquals(100, firstSecond.getInt("total_frames"))
        assertEquals(1, firstSecond.getInt("seconds"))

        repeat(50) { assertTrue(journal.append(byteArrayOf(3, 4, 5))) }
        repeat(50) { assertTrue(journal.append(byteArrayOf(6, 7, 8))) }
        val secondSecond = JSONObject(metadataFile.readText())
        assertEquals(200, secondSecond.getInt("total_frames"))
        assertEquals(2, secondSecond.getInt("seconds"))

        // Remaining 5800 frames fill the 60 s cap (6000 frames at 100 fps).
        repeat(5800) { assertTrue(journal.append(byteArrayOf(9))) }
        assertTrue(journal.isOpen)
        // Frame 6001 hits the 60 s duration cap and seals.
        assertFalse(journal.append(byteArrayOf(10)))
        assertFalse(journal.isOpen)
        assertEquals("duration", journal.sealReason)
        val sealed = JSONObject(metadataFile.readText())
        assertEquals(6000, sealed.getInt("total_frames"))
        assertEquals(60, sealed.getInt("seconds"))
        assertEquals(160, sealed.getInt("frame_size"))
    }

    @Test fun durationSealKeepsPathAndReleasesKernelLock() {
        val directory = temp.newFolder()
        var now = 1_700_000_000_000L
        val journal = AndroidBackgroundBatchJournal(directory, "owner-a", "session-a", "opus", "device-a", 1_700_000_000,
            nowMs = { now }, availableBytes = { 1024L * 1024 * 1024 })
        assertTrue(journal.append(byteArrayOf(1, 2, 3)))
        val audio = journal.file
        val lockFile = File(audio.path + ".lock")
        assertNull(NativeBatchFileFlock.tryLock(lockFile))
        now += 60_000
        assertFalse(journal.append(byteArrayOf(4, 5, 6)))
        assertEquals("duration", journal.sealReason)
        assertTrue(audio.exists())
        assertTrue(File(audio.path + ".batch-journal").exists())
        val reacquired = NativeBatchFileFlock.tryLock(lockFile)
        assertNotNull(reacquired)
        reacquired!!.close()
    }

    @Test fun sameProcessFlockContentionSerializesHandlesOnSamePath() {
        val lockFile = File(temp.newFolder(), "audio_test.bin.lock")
        val first = NativeBatchFileFlock.tryLock(lockFile)
        assertNotNull(first)
        assertNull("Second tryLock in same process must fail while first handle is held", NativeBatchFileFlock.tryLock(lockFile))
        first!!.close()
        val second = NativeBatchFileFlock.tryLock(lockFile)
        assertNotNull("tryLock must succeed once first handle is closed", second)
        second!!.close()
    }

    @Test fun lowSpaceAndBudgetRefusalDoNotDropLiveRoutingEligibility() {
        val directory = temp.newFolder()
        val lowDisk = AndroidBackgroundBatchJournal(directory, "owner-a", "session-a", "opus", "device-a", 1_700_000_000,
            nowMs = { 1_700_000_000_000 }, availableBytes = { AndroidBackgroundBatchJournal.MIN_FREE_BYTES - 1 })
        assertFalse(lowDisk.append(byteArrayOf(1, 2, 3)))
        assertFalse(lowDisk.file.exists())

        repeat(AndroidBackgroundBatchJournal.MAX_FILES.toInt()) { index ->
            File(directory, "used-$index.bin").writeBytes(byteArrayOf(1))
        }
        val capped = AndroidBackgroundBatchJournal(directory, "owner-a", "session-a", "opus", "device-a", 1_700_000_001,
            nowMs = { 1_700_000_001_000 }, availableBytes = { 1024L * 1024 * 1024 })
        assertFalse(capped.append(byteArrayOf(4, 5, 6)))
        assertFalse(capped.file.exists())
    }

    @Test fun midFrameIOExceptionTruncatesToTheLastCompletePrefix() {
        val directory = temp.newFolder()
        val journal = AndroidBackgroundBatchJournal(directory, "owner-a", "session-a", "opus", "device-a", 1_700_000_000,
            nowMs = { 1_700_000_000_000 }, availableBytes = { 1024L * 1024 * 1024 },
            openAudio = ::PartialWriteFailure)
        assertTrue(journal.append(byteArrayOf(1, 2, 3)))
        assertFalse(journal.append(byteArrayOf(4, 5, 6))) // caller routes this and later frames to /v4/listen
        val metadata = JSONObject(File(journal.file.path + ".batch-journal").readText())
        assertEquals(1, metadata.getInt("total_frames"))
        assertEquals(7L, journal.file.length())
        val bytes = journal.file.readBytes()
        assertEquals(3, ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).int)
        assertEquals(1.toByte(), bytes[4])
    }

    @Test fun frozenHandoverFixturesMatchLiveAndroidWriterByteForByte() {
        val generated = AndroidBatchJournalHandoverFixtures.generateAll(temp.newFolder())
        val fixtureFile = AndroidBatchJournalHandoverFixtures.fixtureFile()
        if (System.getenv("OMI_UPDATE_HANDOVER_FIXTURES") == "1") {
            fixtureFile.parentFile?.mkdirs()
            fixtureFile.writeText(generated.toString(2) + "\n")
        }
        assertTrue("Missing frozen handover fixture at ${fixtureFile.path}", fixtureFile.isFile)
        val committed = JSONObject(fixtureFile.readText())
        assertEquals(
            AndroidBatchJournalHandoverFixtures.canonicalize(committed),
            AndroidBatchJournalHandoverFixtures.canonicalize(generated),
        )
    }
}
