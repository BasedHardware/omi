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

    @Test fun writesMobileBatchWalFormatAndCheckpointsAtTenSecondIntervalWithoutRenaming() {
        val directory = temp.newFolder()
        var now = 1_700_000_000_000L
        val journal = AndroidBackgroundBatchJournal(directory, "owner-a", "session-a", "opus_fs320", "device-a", 1_700_000_000,
            nowMs = { now }, availableBytes = { 1024L * 1024 * 1024 })

        // 50 frames (1 s) fsyncs the audio file to bound power-loss exposure to 1 s
        // without triggering a 1 s sidecar .tmp create/fsync/rename storm.
        repeat(50) { assertTrue(journal.append(byteArrayOf(it.toByte(), 7, 8))) }
        val audio = journal.file
        assertTrue(audio.name.contains("_opus_fs320_16000_1_fs320_"))
        val metadataFile = File(audio.path + ".batch-journal")
        assertEquals(1, journal.periodicAudioSyncsForTesting)
        assertEquals(0, journal.periodicCheckpointsForTesting)
        assertEquals(0, JSONObject(metadataFile.readText()).getInt("total_frames"))

        // Reaching 500 frames (10 s at 50 fps) writes the first periodic sidecar checkpoint.
        repeat(450) { assertTrue(journal.append(byteArrayOf(((it + 50) and 0xFF).toByte(), 7, 8))) }
        assertEquals(10, journal.periodicAudioSyncsForTesting)
        assertEquals(1, journal.periodicCheckpointsForTesting)
        val metadata = JSONObject(metadataFile.readText())
        assertEquals(audio.name, metadata.getString("file_path"))
        assertEquals("owner-a", metadata.getString("owner_uid"))
        assertEquals("session-a", metadata.getString("recording_session_id"))
        assertEquals(500, metadata.getInt("total_frames"))
        assertEquals(320, metadata.getInt("frame_size"))
        assertEquals(10, metadata.getInt("seconds"))
        assertEquals(audio.length(), metadata.getLong("storage_total_bytes"))
        assertTrue(metadata.getString("file_sha256").matches(Regex("[0-9a-f]{64}")))

        val bytes = audio.readBytes()
        val header = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        repeat(500) { index ->
            assertEquals(3, header.int)
            assertEquals((index and 0xFF).toByte(), header.get())
            assertEquals(7.toByte(), header.get())
            assertEquals(8.toByte(), header.get())
        }
        assertFalse(File(audio.path + ".ready").exists())
        assertFalse(File(audio.path + ".uploading").exists())
        assertFalse(audio.name.endsWith(".part"))
        journal.seal("test")
        assertEquals(500, JSONObject(metadataFile.readText()).getInt("total_frames"))
    }

    @Test fun opusCodecUsesFs160And100FpsWith6000FrameCap() {
        val directory = temp.newFolder()
        val startMs = 1_766_850_000_000L
        val journal = AndroidBackgroundBatchJournal(
            directory, "owner-a", "session-a", "opus", "device-a", startMs / 1000,
            nowMs = { startMs }, availableBytes = { 1024L * 1024 * 1024 },
        )
        repeat(1000) { assertTrue(journal.append(byteArrayOf((it and 0xFF).toByte(), 1, 2))) }
        val audio = journal.file
        assertTrue("Expected _fs160_ in ${audio.name}", audio.name.contains("_opus_16000_1_fs160_"))
        val metadataFile = File(audio.path + ".batch-journal")
        val firstCheckpoint = JSONObject(metadataFile.readText())
        assertEquals(160, firstCheckpoint.getInt("frame_size"))
        assertEquals(1000, firstCheckpoint.getInt("total_frames"))
        assertEquals(10, firstCheckpoint.getInt("seconds"))

        repeat(1000) { assertTrue(journal.append(byteArrayOf(3, 4, 5))) }
        val secondCheckpoint = JSONObject(metadataFile.readText())
        assertEquals(2000, secondCheckpoint.getInt("total_frames"))
        assertEquals(20, secondCheckpoint.getInt("seconds"))

        // Remaining 4000 frames fill the 60 s cap (6000 frames at 100 fps).
        repeat(4000) { assertTrue(journal.append(byteArrayOf(9))) }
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

    @Test fun hotPathAppendScansBudgetOncePerSegmentAndRevalidatesAtCeiling() {
        val directory = temp.newFolder()
        var now = 1_766_850_000_000L
        var availableCalls = 0
        val journal = AndroidBackgroundBatchJournal(
            directory = directory,
            ownerUid = "owner-a",
            recordingSessionId = "session-a",
            codec = "opus",
            deviceId = "device-a",
            startEpochSeconds = now / 1000,
            nowMs = { now },
            availableBytes = {
                availableCalls += 1
                1024L * 1024L * 1024L
            },
        )
        repeat(600) { assertTrue(journal.append(byteArrayOf(1, 2, 3))) }
        assertEquals("Hot-path append must not re-scan directory per frame", 1, journal.budgetScansForTesting)
        assertEquals("Hot-path append must not call StatFs per frame", 1, availableCalls)
        assertEquals("Audio fd.sync stays at 1 s cadence (6 syncs in 6 s)", 6, journal.periodicAudioSyncsForTesting)
        assertEquals("No periodic sidecar checkpoint before 10 s interval", 0, journal.periodicCheckpointsForTesting)

        repeat(400) { assertTrue(journal.append(byteArrayOf(4, 5, 6))) }
        assertEquals(1, journal.budgetScansForTesting)
        assertEquals(10, journal.periodicAudioSyncsForTesting)
        assertEquals(1, journal.periodicCheckpointsForTesting)
        journal.seal("done")

        // Verify tight ceiling triggers revalidation under .budget.lock and seals when genuinely full.
        val tightDir = temp.newFolder()
        val sibling = File(tightDir, "audio_omimobilebatch00000000000000000000000000000000_opus_16000_1_fs160_1.bin")
        sibling.writeBytes(ByteArray(1000))
        val tight = AndroidBackgroundBatchJournal(
            directory = tightDir,
            ownerUid = "owner-a",
            recordingSessionId = "session-b",
            codec = "opus",
            deviceId = "device-a",
            startEpochSeconds = 1_766_850_000L,
            nowMs = { 1_766_850_000_000L },
            availableBytes = { 1024L * 1024L * 1024L },
            maxBytes = 6144L,
        )
        assertTrue(tight.append(byteArrayOf(1, 2, 3)))
        assertEquals(1, tight.budgetScansForTesting)
        // Fill remaining headroom until budget re-scan triggers; deleting sibling frees room once, then ceiling seals.
        var appended = 1
        var freedSibling = false
        while (tight.append(ByteArray(100))) {
            appended += 1
            if (!freedSibling && tight.budgetScansForTesting == 1 && appended >= 15) {
                sibling.delete()
                freedSibling = true
            }
            if (appended > 100) break
        }
        assertFalse(tight.isOpen)
        assertEquals("disk_budget", tight.sealReason)
        assertTrue("Expected budget revalidation scan at ceiling", tight.budgetScansForTesting >= 2)
    }

    @Test fun cachedHeadroomRespectsMinFreeBytesReserve() {
        val directory = temp.newFolder()
        // Only 2,048 (sidecar reserve) + 250 bytes above MIN_FREE_BYTES, well below MAX_BYTES.
        val initialFree = AndroidBackgroundBatchJournal.MIN_FREE_BYTES + 2048L + 250L
        val journal = AndroidBackgroundBatchJournal(
            directory = directory,
            ownerUid = "owner-a",
            recordingSessionId = "session-low-free",
            codec = "opus",
            deviceId = "device-a",
            startEpochSeconds = 1_766_850_000L,
            nowMs = { 1_766_850_000_000L },
            availableBytes = {
                val written = directory.listFiles().orEmpty().filter { it.isFile }.sumOf { it.length() }
                (initialFree - written).coerceAtLeast(0L)
            },
        )
        // Two 100-byte frames (208 encoded bytes) fit within the 250-byte headroom above MIN_FREE_BYTES + reserve.
        assertTrue(journal.append(ByteArray(100)))
        assertTrue(journal.append(ByteArray(100)))
        assertEquals(1, journal.budgetScansForTesting)
        // Third 100-byte frame (104 encoded bytes) exceeds cached reserve headroom, revalidates, and seals disk_budget.
        assertFalse(journal.append(ByteArray(100)))
        assertFalse(journal.isOpen)
        assertEquals("disk_budget", journal.sealReason)
        assertEquals(2, journal.budgetScansForTesting)
        val totalWritten = directory.listFiles().orEmpty().filter { it.isFile }.sumOf { it.length() }
        assertTrue("Must never eat into MIN_FREE_BYTES reserve", initialFree - totalWritten >= AndroidBackgroundBatchJournal.MIN_FREE_BYTES)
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
