package com.friend.ios.batch

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile

class BaseBatchAudioWriterTest {
    @get:Rule val temporaryFolder = TemporaryFolder()

    private class Faults {
        var partialWrite: Int? = null
        var truncateFails = false
        fun open(file: File) = object : RandomAccessFile(file, "rw") {
            override fun write(bytes: ByteArray, offset: Int, length: Int) {
                val partial = partialWrite
                if (partial != null) {
                    super.write(bytes, offset, partial.coerceAtMost(length))
                    throw IOException("injected write failure")
                }
                super.write(bytes, offset, length)
            }
            override fun setLength(length: Long) {
                if (truncateFails) throw IOException("injected rollback failure")
                super.setLength(length)
            }
        }
    }

    private class Writer(
        val directory: File, faults: Faults, finalized: MutableList<String>, var uid: String = "A",
    ) : BaseBatchAudioWriter(
        "audio_test_", { error("preferences not used") }, { finalized.add(it) }, { _, _ -> }, faults::open,
    ) {
        fun open(name: String = "audio_test_1.bin.part") = synchronized(lock) {
            openLocked(directory.path, name, 1, 0, uid)
        }
        fun append(vararg values: Byte) = synchronized(lock) { writeFramesLocked(listOf(values)) }
        fun nextPacket() = synchronized(lock) { closeIfAccountChangedLocked(uid); isOpenLocked }
        fun failedBarrier() = synchronized(lock) { consumeCloseSyncFailureLocked() }
    }

    @Test fun `failed rollback holds publication and failed restart repair remains pending`() {
        val dir = temporaryFolder.root
        val faults = Faults()
        val finalized = mutableListOf<String>()
        val writer = Writer(dir, faults, finalized)
        assertTrue(writer.open())
        assertTrue(writer.append(42))
        faults.partialWrite = 5 // header and one byte of a three-byte payload
        faults.truncateFails = true
        assertFalse(writer.append(1, 2, 3))
        assertTrue(writer.failedBarrier())
        val pending = File(dir, "audio_test_1.bin.part")
        val complete = File(dir, "audio_test_1.bin")
        assertTrue(pending.exists())
        assertFalse(complete.exists())
        assertTrue(finalized.isEmpty())

        assertTrue(writer.open()) // takes the next name: nothing is appended to an unrepaired tail
        writer.stop("test")
        assertEquals(10L, pending.length())
        val restarted = Writer(dir, faults, finalized)
        assertTrue(restarted.open("audio_test_2.bin.part"))
        restarted.stop("test")
        assertTrue(pending.exists())
        assertFalse(complete.exists())

        faults.partialWrite = null
        faults.truncateFails = false
        val repaired = Writer(dir, faults, finalized)
        assertTrue(repaired.open("audio_test_2.bin.part"))
        repaired.stop("test")
        assertFalse(pending.exists())
        assertArrayEquals(byteArrayOf(1, 0, 0, 0, 42), complete.readBytes())
    }

    @Test fun `an interrupted file is published without opening another`() {
        val dir = temporaryFolder.root
        val pending = File(dir, "audio_test_1.bin.part")
        NativeRecordingOwner.write(File(dir, "audio_test_1.bin"), "B")
        pending.writeBytes(byteArrayOf(1, 0, 0, 0, 42, 3, 0)) // one whole frame and a torn header
        val unowned = File(dir, "audio_test_0.bin.part") // from an older version
        unowned.writeBytes(byteArrayOf(1, 0, 0, 0, 41))
        val writer = Writer(dir, Faults(), mutableListOf())
        writer.recoverInterrupted(dir.path)
        assertFalse(pending.exists())
        assertArrayEquals(byteArrayOf(1, 0, 0, 0, 42), File(dir, "audio_test_1.bin").readBytes())
        assertEquals("B", NativeRecordingOwner.read(File(dir, "audio_test_1.bin")))
        // Published too, still naming nobody: the intake judges it without waiting for another recording.
        assertFalse(unowned.exists())
        assertArrayEquals(byteArrayOf(1, 0, 0, 0, 41), File(dir, "audio_test_0.bin").readBytes())
        assertNull(NativeRecordingOwner.read(File(dir, "audio_test_0.bin")))

        assertTrue(writer.open("audio_test_2.bin.part"))
        assertTrue(writer.append(43))
        writer.recoverInterrupted(dir.path) // never under an open file
        assertTrue(File(dir, "audio_test_2.bin.part").exists())
        writer.stop("test")
    }

    @Test fun `a missing directory leaves recovery for the next file`() {
        val dir = File(temporaryFolder.root, "later")
        val writer = Writer(dir, Faults(), mutableListOf())
        writer.recoverInterrupted(dir.path)
        dir.mkdirs()
        val pending = File(dir, "audio_test_1.bin.part")
        NativeRecordingOwner.write(File(dir, "audio_test_1.bin"), "A")
        pending.writeBytes(byteArrayOf(1, 0, 0, 0, 42))
        writer.recoverInterrupted(dir.path)
        assertFalse(pending.exists())
    }

    @Test fun `a taken name is never reused, whether finished, unfinished or only stamped`() {
        val dir = temporaryFolder.root
        val finalized = mutableListOf<String>()
        val writer = Writer(dir, Faults(), finalized)
        assertTrue(writer.open()) // recovery of older parts is over, so the one below stays unfinished
        writer.stop("empty")
        File(dir, "audio_test_3.bin.part").writeBytes(byteArrayOf(9))
        NativeRecordingOwner.write(File(dir, "audio_test_4.bin"), "B")
        for ((byte, uid) in listOf<Pair<Byte, String>>(41.toByte() to "A", 42.toByte() to "A", 43.toByte() to "B")) {
            writer.uid = uid
            assertTrue(writer.open())
            assertTrue(writer.append(byte))
            writer.stop("cut")
        }
        assertEquals(listOf("audio_test_1.bin", "audio_test_2.bin", "audio_test_5.bin"), finalized)
        assertEquals(listOf("A", "A", "B"), finalized.map { NativeRecordingOwner.read(File(dir, it)) })
        assertEquals(listOf<Byte>(41, 42, 43), finalized.map { File(dir, it).readBytes().last() })
    }

    @Test fun `a part of an older version never replaces the finished recording of the same name`() {
        val dir = temporaryFolder.root
        File(dir, "audio_test_1.bin").writeBytes(byteArrayOf(1, 0, 0, 0, 41))
        File(dir, "audio_test_1.bin.part").writeBytes(byteArrayOf(1, 0, 0, 0, 42))
        Writer(dir, Faults(), mutableListOf()).recoverInterrupted(dir.path)
        assertEquals(listOf<Byte>(41, 42), (1..2).map { File(dir, "audio_test_$it.bin").readBytes().last() })
    }

    @Test fun `a stamp that could not be written is retried before the file closes`() {
        val dir = temporaryFolder.root
        val audio = File(dir, "audio_test_1.bin")
        val finalized = mutableListOf<String>()
        val writer = Writer(dir, Faults(), finalized, uid = "A")
        assertTrue(writer.open())
        NativeRecordingOwner.stamp(audio).delete() // as if writing it had failed
        assertTrue(writer.append(42))
        writer.uid = "B"
        assertFalse(writer.nextPacket())
        assertEquals(listOf("audio_test_1.bin"), finalized)
        assertEquals("A", NativeRecordingOwner.read(audio)) // who opened it, not who is signed in now
    }

    @Test fun `restart repairs every torn header and payload including first-frame failures`() {
        for (priorFrame in listOf(false, true)) for (partial in 1..6) {
            val dir = temporaryFolder.newFolder()
            val faults = Faults()
            val writer = Writer(dir, faults, mutableListOf())
            assertTrue(writer.open())
            if (priorFrame) assertTrue(writer.append(42))
            faults.partialWrite = partial
            faults.truncateFails = true
            assertFalse(writer.append(1, 2, 3))
            assertTrue(File(dir, "audio_test_1.bin.part").exists())
            assertFalse(File(dir, "audio_test_1.bin").exists())
            assertTrue(writer.failedBarrier())
            faults.partialWrite = null
            faults.truncateFails = false
            val restarted = Writer(dir, faults, mutableListOf())
            assertTrue(restarted.open("audio_test_2.bin.part"))
            restarted.stop("test")
            assertFalse(File(dir, "audio_test_1.bin.part").exists())
            val repaired = File(dir, "audio_test_1.bin")
            if (priorFrame) assertArrayEquals(byteArrayOf(1, 0, 0, 0, 42), repaired.readBytes())
            else assertFalse(repaired.exists())
        }
    }

    @Test fun `successful rollback still immediately finalizes safe frames`() {
        val faults = Faults()
        val finalized = mutableListOf<String>()
        val writer = Writer(temporaryFolder.root, faults, finalized)
        assertTrue(writer.open())
        assertTrue(writer.append(42))
        faults.partialWrite = 5
        assertFalse(writer.append(1, 2, 3))
        assertFalse(writer.failedBarrier())
        assertEquals(listOf("audio_test_1.bin"), finalized)
        assertArrayEquals(byteArrayOf(1, 0, 0, 0, 42), File(temporaryFolder.root, finalized.single()).readBytes())
    }

    @Test fun `a recording keeps its account through a kill, a rename and the next sign-in`() {
        val dir = temporaryFolder.root
        val first = File(dir, "audio_test_1.bin")
        val killed = Writer(dir, Faults(), mutableListOf(), uid = "A")
        assertTrue(killed.open())
        assertEquals("A", NativeRecordingOwner.read(first)) // before the first byte
        assertTrue(killed.append(42)) // and the app dies here

        val restarted = Writer(dir, Faults(), mutableListOf(), uid = "B")
        assertTrue(restarted.open("audio_test_2.bin.part"))
        assertTrue(first.exists())
        assertEquals("A", NativeRecordingOwner.read(first))
        assertEquals("B", NativeRecordingOwner.read(File(dir, "audio_test_2.bin")))
        restarted.stop("empty") // nothing was written: neither the file nor its stamp stays
        assertFalse(NativeRecordingOwner.stamp(File(dir, "audio_test_2.bin")).exists())

        assertTrue(restarted.open()) // B neither appends to nor replaces A's recording
        restarted.stop("empty")
        assertArrayEquals(byteArrayOf(1, 0, 0, 0, 42), first.readBytes())
    }

    @Test fun `the next account starts its own file and a sign-out alone does not cut one`() {
        val finalized = mutableListOf<String>()
        val writer = Writer(temporaryFolder.root, Faults(), finalized, uid = "A")
        assertTrue(writer.open())
        assertTrue(writer.append(42))
        writer.uid = ""
        assertTrue(writer.nextPacket())
        writer.uid = "B"
        assertFalse(writer.nextPacket())
        assertEquals(listOf("audio_test_1.bin"), finalized)
        assertEquals("A", NativeRecordingOwner.read(File(temporaryFolder.root, finalized.single())))
    }

    @Test fun `with nobody signed in the audio is kept and names no owner`() {
        val dir = temporaryFolder.root
        val audio = File(dir, "audio_test_1.bin")
        val writer = Writer(dir, Faults(), mutableListOf(), uid = "")
        assertTrue(writer.open())
        assertTrue(writer.append(42))
        writer.stop("test")
        assertTrue(audio.exists())
        assertFalse(NativeRecordingOwner.stamp(audio).exists())
    }
}
