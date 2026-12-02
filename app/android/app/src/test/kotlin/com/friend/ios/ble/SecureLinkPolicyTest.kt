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
    fun `a BOND_NONE left over from an earlier link does not fail the current attempt`() {
        val waiters = BondWaiters()
        var outcome: BondOutcome? = null
        waiters.add("A", 2) { outcome = it } // createBond() issued, no BONDING seen yet
        assertFalse(waiters.complete("A", BondOutcome.REFUSED, requireBonding = true))
        assertNull(outcome)
        assertTrue(waiters.isWaiting("A"))
        waiters.bondingStarted("A")
        assertTrue(waiters.complete("A", BondOutcome.CANCELLED, requireBonding = true))
        assertEquals(BondOutcome.CANCELLED, outcome)
    }

    @Test
    fun `an attempt that joins a bond in progress owns its outcome`() {
        val waiters = BondWaiters()
        val seen = mutableListOf<BondOutcome>()
        waiters.add("A", 1, bonding = true) { seen += it }
        assertTrue(waiters.complete("A", BondOutcome.REFUSED, requireBonding = true))
        // A late BONDED still means bonded, whatever the attempt saw.
        waiters.add("B", 1) { seen += it }
        assertTrue(waiters.complete("B", BondOutcome.BONDED))
        // Timeouts and refusals of createBond() are bound to their generation.
        waiters.add("C", 5) { seen += it }
        assertFalse(waiters.complete("C", BondOutcome.TIMEOUT, generation = 4))
        assertTrue(waiters.complete("C", BondOutcome.TIMEOUT, generation = 5))
        assertEquals(listOf(BondOutcome.REFUSED, BondOutcome.BONDED, BondOutcome.TIMEOUT), seen)
    }

    @Test
    fun `ready is reported only for the current secured GATT generation`() {
        // Late MTU or replay for a replaced link.
        assertFalse(SecureLinkPolicy.readyAllowed(gattHash = 1, currentGattHash = 2, gated = false, classifiedGattHash = null))
        assertFalse(SecureLinkPolicy.readyAllowed(gattHash = null, currentGattHash = 2, gated = false, classifiedGattHash = null))
        // An Omi link that was not secured, or was secured as an earlier generation.
        assertFalse(SecureLinkPolicy.readyAllowed(gattHash = 2, currentGattHash = 2, gated = true, classifiedGattHash = null))
        assertFalse(SecureLinkPolicy.readyAllowed(gattHash = 2, currentGattHash = 2, gated = true, classifiedGattHash = 1))
        assertTrue(SecureLinkPolicy.readyAllowed(gattHash = 2, currentGattHash = 2, gated = true, classifiedGattHash = 2))
        // Limitless and other devices need only the current link.
        assertTrue(SecureLinkPolicy.readyAllowed(gattHash = 2, currentGattHash = 2, gated = false, classifiedGattHash = null))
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

    @Test
    fun `ambiguous probe auth and encryption errors stay in bounded retry instead of key loss`() {
        // ATT status 5, 8, 15 and GATT 137 are retried while attempts remain.
        for (status in listOf(5, 8, 15, 137)) {
            for (attempt in 0 until SecureLinkPolicy.PROBE_MAX_ATTEMPTS - 1) {
                assertEquals(
                    "status $status attempt $attempt",
                    ProbeDecision.RETRY,
                    SecureLinkPolicy.decideProbeOutcome(
                        error = "Read failed with status $status",
                        attempt = attempt,
                        liveBondState = SecureLinkPolicy.BOND_STATE_BONDED,
                    ),
                )
            }
        }
        val last = SecureLinkPolicy.PROBE_MAX_ATTEMPTS - 1
        // Ambiguous ATT 5, 8, 15 never convert to pairing_lost even when exhausted.
        for (status in listOf(5, 8, 15)) {
            assertEquals(
                ProbeDecision.FAIL_ORDINARY,
                SecureLinkPolicy.decideProbeOutcome(
                    error = "Read failed with status $status",
                    attempt = last,
                    liveBondState = SecureLinkPolicy.BOND_STATE_BONDED,
                ),
            )
        }
        // Persistent GATT_AUTH_FAIL (137) is pairing_lost only when OS still holds BOND_BONDED.
        assertEquals(
            ProbeDecision.FAIL_PAIRING_LOST,
            SecureLinkPolicy.decideProbeOutcome(
                error = "Read failed with status 137",
                attempt = last,
                liveBondState = SecureLinkPolicy.BOND_STATE_BONDED,
            ),
        )
        assertEquals(
            ProbeDecision.FAIL_ORDINARY,
            SecureLinkPolicy.decideProbeOutcome(
                error = "Read failed with status 137",
                attempt = last,
                liveBondState = SecureLinkPolicy.BOND_STATE_NONE,
            ),
        )
        // A clean read admits only when live OS bondState is BOND_BONDED.
        assertEquals(
            ProbeDecision.ADMIT,
            SecureLinkPolicy.decideProbeOutcome(null, 0, SecureLinkPolicy.BOND_STATE_BONDED),
        )
        assertEquals(
            ProbeDecision.RETRY,
            SecureLinkPolicy.decideProbeOutcome(null, 0, SecureLinkPolicy.BOND_STATE_BONDING),
        )
        assertEquals(
            ProbeDecision.FAIL_ORDINARY,
            SecureLinkPolicy.decideProbeOutcome(null, 0, SecureLinkPolicy.BOND_STATE_NONE),
        )
    }

    @Test
    fun `a first enrollment retries a closed pairing window until the window ends`() {
        val now = 1_000_000L
        val until = SecureLinkPolicy.enrollmentDeadline(null, SecureLinkPolicy.BOND_STATE_NONE, now)!!
        assertEquals(now + SecureLinkPolicy.FIRST_ENROLLMENT_RETRY_MS, until)
        // The window is kept across retries, and ends once the phone holds a bond.
        assertEquals(until, SecureLinkPolicy.enrollmentDeadline(until, SecureLinkPolicy.BOND_STATE_NONE, now + 30_000))
        assertEquals(until, SecureLinkPolicy.enrollmentDeadline(until, SecureLinkPolicy.BOND_STATE_BONDING, now + 30_000))
        assertNull(SecureLinkPolicy.enrollmentDeadline(until, SecureLinkPolicy.BOND_STATE_BONDED, now))
        // A refusal (the pendant's window is closed) keeps reconnecting through the window;
        // a cancelled prompt, or a refusal after the window, does not.
        assertTrue(SecureLinkPolicy.retriesPairingFailure("pairing_refused", until, now + 60_000))
        assertFalse(SecureLinkPolicy.retriesPairingFailure("pairing_refused", until, until))
        assertFalse(SecureLinkPolicy.retriesPairingFailure("pairing_cancelled", until, now))
        assertFalse(SecureLinkPolicy.retriesPairingFailure("pairing_refused", null, now))
        // A pending first bond waits out the window, never less than the usual prompt time.
        assertEquals(SecureLinkPolicy.FIRST_ENROLLMENT_RETRY_MS, SecureLinkPolicy.bondTimeoutMs(until, now, 30_000L))
        assertEquals(30_000L, SecureLinkPolicy.bondTimeoutMs(until, until - 1_000L, 30_000L))
        assertEquals(30_000L, SecureLinkPolicy.bondTimeoutMs(null, now, 30_000L))
    }
}
