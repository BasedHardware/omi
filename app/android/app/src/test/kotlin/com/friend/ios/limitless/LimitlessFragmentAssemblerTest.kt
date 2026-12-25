package com.friend.ios.limitless

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Limitless BLE fragment reassembly on Android: whole messages only, out-of-range fragments dropped,
 * lost fragments bounded. Mirrors `app/test/unit/limitless_fragment_assembler_test.dart` (Dart) and
 * the iOS `LimitlessFragmentAssembler`, so all three platforms keep the same invariant.
 */
class LimitlessFragmentAssemblerTest {

    private fun bytes(vararg values: Int) = ByteArray(values.size) { values[it].toByte() }

    @Test
    fun emitsAMessageOnceEveryFragmentArrivedInSequenceOrder() {
        val assembler = LimitlessFragmentAssembler()
        assertNull(assembler.add(7, 2, 3, bytes(5, 6)))
        assertNull(assembler.add(7, 0, 3, bytes(1, 2)))
        assertArrayEquals(bytes(1, 2, 3, 4, 5, 6), assembler.add(7, 1, 3, bytes(3, 4)))
        assertEquals(0, assembler.pending)
    }

    @Test
    fun aSingleFragmentMessagePassesStraightThrough() {
        val assembler = LimitlessFragmentAssembler()
        assertArrayEquals(bytes(9), assembler.add(0, 0, 1, bytes(9)))
        assertEquals(0, assembler.pending)
    }

    @Test
    fun anOutOfRangeSequenceIsDroppedAndNeverFillsAHole() {
        val dropped = mutableListOf<Pair<Int, Int>>()
        val assembler = LimitlessFragmentAssembler { seq, numFrags -> dropped += seq to numFrags }
        assertNull(assembler.add(1, 0, 3, bytes(1)))
        assertNull(assembler.add(1, 2, 3, bytes(3)))
        // Before the fix, seq 5 made three entries and the message was spliced without seq 1.
        assertNull(assembler.add(1, 5, 3, bytes(0xEE)))
        assertNull(assembler.add(1, -1, 3, bytes(0xEE)))
        assertArrayEquals(bytes(1, 2, 3), assembler.add(1, 1, 3, bytes(2)))
        assertEquals(listOf(5 to 3, -1 to 3), dropped)
    }

    @Test
    fun noFragmentsOrANegativeCountIsDropped() {
        val assembler = LimitlessFragmentAssembler()
        assertNull(assembler.add(1, 0, 0, bytes(1)))
        assertNull(assembler.add(1, 0, -2, bytes(1)))
        assertEquals(0, assembler.pending)
    }

    @Test
    fun aConflictingCountNeedsEveryFragmentOfTheNewCount() {
        val assembler = LimitlessFragmentAssembler()
        // A stale fragment from a larger count, then fragments of a two-fragment message: three entries,
        // but the message is complete only with seq 0 and 1, and the stale fragment is never spliced in.
        assertNull(assembler.add(4, 3, 4, bytes(0xEE)))
        assertNull(assembler.add(4, 1, 2, bytes(2)))
        assertArrayEquals(bytes(1, 2), assembler.add(4, 0, 2, bytes(1)))
    }

    @Test
    fun aStaleFragmentInsideTheNewRangeNeverFillsAGap() {
        val assembler = LimitlessFragmentAssembler()
        // seq 1 of a four-fragment message, then seq 0 of a two-fragment message under the same index:
        // the stale seq 1 must not complete the new message.
        assertNull(assembler.add(1, 1, 4, bytes(0xEE)))
        assertNull(assembler.add(1, 0, 2, bytes(1)))
        assertEquals(1, assembler.pending)
        assertArrayEquals(bytes(1, 2), assembler.add(1, 1, 2, bytes(2)))
        assertEquals(0, assembler.pending)
    }

    @Test
    fun aGapIsNeverSplicedEvenWhenTheFragmentCountMatches() {
        val assembler = LimitlessFragmentAssembler()
        // Two entries for a two-fragment message, but seq 1 is missing: the old size check spliced
        // seq 0 alone (the stale seq 3 was skipped) and dropped the real seq 1 when it arrived.
        assertNull(assembler.add(2, 3, 4, bytes(0xEE)))
        assertNull(assembler.add(2, 0, 2, bytes(1)))
        assertArrayEquals(bytes(1, 2), assembler.add(2, 1, 2, bytes(2)))
    }

    @Test
    fun lostFragmentsNeverGrowTheBufferWithoutBound() {
        val assembler = LimitlessFragmentAssembler()
        for (index in 0 until 10_000) {
            // Every message loses its last fragment.
            assertNull(assembler.add(index, 0, 2, bytes(index and 0xFF)))
            assertTrue(assembler.pending <= 2 * LimitlessFragmentAssembler.WINDOW + 1)
        }
        // A message in flight next to the newest packet still completes.
        assertArrayEquals(bytes(9999 and 0xFF, 1), assembler.add(9999, 1, 2, bytes(1)))
    }

    @Test
    fun anIndexThatRestartsEvictsTheOldMessages() {
        val assembler = LimitlessFragmentAssembler()
        for (index in 5000 until 5100) assembler.add(index, 0, 2, bytes(1))
        for (index in 0 until 100) assembler.add(index, 0, 2, bytes(1))
        assertTrue(assembler.pending <= 2 * LimitlessFragmentAssembler.WINDOW + 1)
        assertArrayEquals(bytes(1, 2), assembler.add(99, 1, 2, bytes(2)))
    }

    @Test
    fun clearDropsEveryPendingMessage() {
        val assembler = LimitlessFragmentAssembler()
        assembler.add(1, 0, 2, bytes(1))
        assembler.clear()
        assertEquals(0, assembler.pending)
        assertNull(assembler.add(1, 1, 2, bytes(2)))
    }
}
