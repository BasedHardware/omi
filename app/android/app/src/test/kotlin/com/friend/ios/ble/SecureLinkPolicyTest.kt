package com.friend.ios.ble

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SecureLinkPolicyTest {
    @Test
    fun `waiters for one GATT generation share one bond attempt`() {
        val waiters = BondWaiters()
        val seen = mutableListOf<String>()
        assertTrue(waiters.add("A", 1) { seen += "first:$it" })
        assertFalse(waiters.add("A", 1) { seen += "second:$it" })
        assertTrue(waiters.complete("A", BondOutcome.BONDED))
        assertEquals(listOf("first:BONDED", "second:BONDED"), seen)
        assertFalse(waiters.isWaiting("A"))
        assertFalse(waiters.complete("A", BondOutcome.BONDED))
    }

    @Test
    fun `a new generation ends only the old generation's waiters`() {
        val waiters = BondWaiters()
        val seen = mutableListOf<String>()
        waiters.add("A", 1) { seen += "old:$it" }
        assertTrue(waiters.add("A", 2) { seen += "new:$it" })
        assertEquals(listOf("old:DISCONNECTED"), seen)
        // A late result for the retired generation completes nothing.
        assertFalse(waiters.complete("A", BondOutcome.TIMEOUT, generation = 1))
        assertTrue(waiters.complete("A", BondOutcome.BONDED, generation = 2))
        assertEquals(listOf("old:DISCONNECTED", "new:BONDED"), seen)
    }

    @Test
    fun `completing one device leaves another device's bond waiting`() {
        val waiters = BondWaiters()
        var limitless: BondOutcome? = null
        waiters.add("OMI", 1) {}
        waiters.add("LIMITLESS", 7) { limitless = it }
        waiters.complete("OMI", BondOutcome.DISCONNECTED)
        assertNull(limitless)
        assertTrue(waiters.isWaiting("LIMITLESS"))
    }

    @Test
    fun `unbond reasons separate refusal and cancellation from ordinary failures`() {
        assertEquals(BondOutcome.REFUSED, SecureLinkPolicy.fromUnbondReason(1))
        assertEquals(BondOutcome.REFUSED, SecureLinkPolicy.fromUnbondReason(2))
        assertEquals(BondOutcome.CANCELLED, SecureLinkPolicy.fromUnbondReason(3))
        assertEquals(BondOutcome.CANCELLED, SecureLinkPolicy.fromUnbondReason(8))
        assertEquals(BondOutcome.DISCONNECTED, SecureLinkPolicy.fromUnbondReason(4))
        assertEquals(BondOutcome.TIMEOUT, SecureLinkPolicy.fromUnbondReason(6))
        assertEquals(BondOutcome.FAILED, SecureLinkPolicy.fromUnbondReason(-1))
        assertEquals("pairing_refused", SecureLinkPolicy.pairingFailureReason(BondOutcome.REFUSED))
        assertEquals("pairing_cancelled", SecureLinkPolicy.pairingFailureReason(BondOutcome.CANCELLED))
        for (ordinary in listOf(BondOutcome.TIMEOUT, BondOutcome.DISCONNECTED, BondOutcome.FAILED, BondOutcome.BONDED)) {
            assertNull(SecureLinkPolicy.pairingFailureReason(ordinary))
        }
    }

    @Test
    fun `features parse little endian and a short read is not legacy`() {
        val cv1 = byteArrayOf(0x00, 0x14, 0x00, 0x00)
        assertEquals(0x1400, SecureLinkPolicy.featuresFrom(cv1))
        assertTrue(SecureLinkPolicy.featuresFrom(cv1)!! and SecureLinkPolicy.ENCRYPTED_LINK_FEATURE != 0)
        assertNull(SecureLinkPolicy.featuresFrom(byteArrayOf(0x00, 0x10)))
        assertEquals(0, SecureLinkPolicy.featuresFrom(ByteArray(4)))
    }
}
