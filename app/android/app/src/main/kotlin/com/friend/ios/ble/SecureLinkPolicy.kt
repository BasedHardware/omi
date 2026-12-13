package com.friend.ios.ble

/** How one attempt to bond a link ended. */
internal enum class BondOutcome { BONDED, CANCELLED, REFUSED, TIMEOUT, DISCONNECTED, FAILED }

/** How a protected probe read error classifies on Android. */
internal enum class ProbeErrorKind {
    NONE,
    NOT_ADMITTED,    // ATT status 8: firmware is still admitting the encrypted link
    AMBIGUOUS_AUTH,  // ATT status 5/15: auth/encryption not yet elevated on the link
    AUTH_FAIL,       // GATT status 137: key mismatch or transient auth failure
    TRANSIENT,       // Timeout, status 133, or other ordinary read error
}

/** Next step after one protected probe read attempt on a bonded link. */
internal enum class ProbeDecision {
    ADMIT,
    RETRY,
    FAIL_PAIRING_LOST,
    FAIL_ORDINARY,
}

/**
 * CV1 firmware with [ENCRYPTED_LINK_FEATURE] rejects audio, storage, settings
 * and controls until the phone has bonded and the link is encrypted. Native
 * reports such a link ready only after the bond exists and a protected read
 * succeeded on that GATT generation.
 */
internal object SecureLinkPolicy {
    const val ENCRYPTED_LINK_FEATURE = 1 shl 12
    const val FEATURES_SERVICE = "19b10020-e8f2-537e-4f6c-d104768a1214"
    const val FEATURES_CHAR = "19b10021-e8f2-537e-4f6c-d104768a1214"
    const val PROBE_SERVICE = "19b10030-e8f2-537e-4f6c-d104768a1214"
    const val PROBE_CHAR = "19b10032-e8f2-537e-4f6c-d104768a1214"

    /** BluetoothDevice.BOND_* constants duplicated for pure JVM unit tests. */
    const val BOND_STATE_NONE = 10
    const val BOND_STATE_BONDING = 11
    const val BOND_STATE_BONDED = 12

    /** Bounded retries for ambiguous probe failures on one GATT link. */
    const val PROBE_MAX_ATTEMPTS = 4
    val PROBE_RETRY_DELAYS_MS = longArrayOf(400L, 800L, 1200L)

    /** BluetoothDevice.EXTRA_REASON, a hidden extra on BOND_NONE broadcasts. */
    const val EXTRA_UNBOND_REASON = "android.bluetooth.device.extra.REASON"

    private val STATUS_8 = Regex("status 8\\b")
    private val STATUS_5_OR_15 = Regex("status (5|15)\\b")
    private val STATUS_137 = Regex("status 137\\b")

    /** Hidden BluetoothDevice.UNBOND_REASON_* values. */
    fun fromUnbondReason(reason: Int): BondOutcome = when (reason) {
        1, 2 -> BondOutcome.REFUSED // AUTH_FAILED, AUTH_REJECTED
        3, 8 -> BondOutcome.CANCELLED // AUTH_CANCELED, REMOTE_AUTH_CANCELED
        4 -> BondOutcome.DISCONNECTED // REMOTE_DEVICE_DOWN
        6 -> BondOutcome.TIMEOUT // AUTH_TIMEOUT
        else -> BondOutcome.FAILED
    }

    /**
     * A first enrollment (no bond on this phone) can retry for as long as the
     * pendant's pairing window stays open after the tap the app prompts for
     * (PAIRING_WINDOW_NORMAL_MS in the firmware).
     */
    const val FIRST_ENROLLMENT_RETRY_MS = 120_000L

    /**
     * The end of this link's first-enrollment window: started by the first attempt
     * without a bond, kept across its retries, and none once the phone holds a bond.
     */
    fun enrollmentDeadline(current: Long?, bondState: Int, now: Long): Long? =
        if (bondState == BOND_STATE_BONDED) null else current ?: (now + FIRST_ENROLLMENT_RETRY_MS)

    /**
     * Whether a pairing failure still reconnects. A pendant whose pairing window is
     * closed refuses the bond until the prompted tap opens it, so during a first
     * enrollment that refusal retries; a cancelled prompt, or the window's end, does not.
     */
    fun retriesPairingFailure(reason: String?, enrollingUntil: Long?, now: Long): Boolean =
        reason == "pairing_refused" && enrollingUntil != null && now < enrollingUntil

    /** How long one bond attempt waits: a first enrollment waits out its window. */
    fun bondTimeoutMs(enrollingUntil: Long?, now: Long, defaultMs: Long): Long =
        if (enrollingUntil == null) defaultMs else maxOf(defaultMs, enrollingUntil - now)

    /** Disconnect reason for Flutter, or null when the link should just reconnect. */
    fun pairingFailureReason(outcome: BondOutcome): String? = when (outcome) {
        BondOutcome.REFUSED -> "pairing_refused"
        BondOutcome.CANCELLED -> "pairing_cancelled"
        else -> null
    }

    fun classifyProbeError(error: String?): ProbeErrorKind = when {
        error == null -> ProbeErrorKind.NONE
        STATUS_8.containsMatchIn(error) -> ProbeErrorKind.NOT_ADMITTED
        STATUS_5_OR_15.containsMatchIn(error) -> ProbeErrorKind.AMBIGUOUS_AUTH
        STATUS_137.containsMatchIn(error) -> ProbeErrorKind.AUTH_FAIL
        else -> ProbeErrorKind.TRANSIENT
    }

    /**
     * Decides how [verifySecureLink] reacts to a probe outcome while validating
     * the device's live OS bond state. Ambiguous ATT/auth errors (5, 8, 15, 137)
     * stay in a bounded retry instead of immediately claiming key loss.
     */
    fun decideProbeOutcome(
        error: String?,
        attempt: Int,
        liveBondState: Int,
        maxAttempts: Int = PROBE_MAX_ATTEMPTS,
    ): ProbeDecision {
        val canRetry = attempt + 1 < maxAttempts
        if (error == null) {
            return when (liveBondState) {
                BOND_STATE_BONDED -> ProbeDecision.ADMIT
                BOND_STATE_BONDING -> if (canRetry) ProbeDecision.RETRY else ProbeDecision.FAIL_ORDINARY
                else -> ProbeDecision.FAIL_ORDINARY
            }
        }
        val kind = classifyProbeError(error)
        return when (kind) {
            ProbeErrorKind.NONE -> ProbeDecision.ADMIT
            ProbeErrorKind.NOT_ADMITTED, ProbeErrorKind.AMBIGUOUS_AUTH ->
                if (canRetry) ProbeDecision.RETRY else ProbeDecision.FAIL_ORDINARY
            ProbeErrorKind.AUTH_FAIL -> when {
                canRetry -> ProbeDecision.RETRY
                liveBondState == BOND_STATE_BONDED -> ProbeDecision.FAIL_PAIRING_LOST
                else -> ProbeDecision.FAIL_ORDINARY
            }
            ProbeErrorKind.TRANSIENT -> {
                val timedOut = error.contains("timed out", ignoreCase = true)
                if (!timedOut && canRetry) ProbeDecision.RETRY else ProbeDecision.FAIL_ORDINARY
            }
        }
    }

    /**
     * Ready, and the background audio subscription, for [gattHash] only while it
     * is the current link and, when [gated] (an Omi with the features
     * characteristic), the link whose security was classified.
     */
    fun readyAllowed(gattHash: Int?, currentGattHash: Int?, gated: Boolean, classifiedGattHash: Int?): Boolean =
        gattHash != null && gattHash == currentGattHash && (!gated || classifiedGattHash == gattHash)

    /** Little-endian features bitmap, or null for a short read. */
    fun featuresFrom(value: ByteArray): Int? {
        if (value.size < 4) return null
        return (value[0].toInt() and 0xff) or
            ((value[1].toInt() and 0xff) shl 8) or
            ((value[2].toInt() and 0xff) shl 16) or
            ((value[3].toInt() and 0xff) shl 24)
    }
}

/**
 * Bond waiters per address, coalesced per GATT generation: a second request
 * for the same generation joins the first instead of calling createBond()
 * again, and a new generation ends the old one's waiters as DISCONNECTED.
 */
internal class BondWaiters {
    private class Entry(
        val generation: Int,
        val callbacks: MutableList<(BondOutcome) -> Unit>,
        var sawBonding: Boolean,
    )

    private val waiting = HashMap<String, Entry>()

    /**
     * True when this is the first waiter for (address, generation): the caller
     * starts the bond. [bonding] is true when the device is already bonding, so
     * its outcome belongs to this attempt.
     */
    fun add(address: String, generation: Int, bonding: Boolean = false, callback: (BondOutcome) -> Unit): Boolean {
        val stale: Entry?
        synchronized(this) {
            val existing = waiting[address]
            if (existing != null && existing.generation == generation) {
                existing.callbacks += callback
                existing.sawBonding = existing.sawBonding || bonding
                return false
            }
            stale = existing
            waiting[address] = Entry(generation, mutableListOf(callback), bonding)
        }
        stale?.callbacks?.forEach { it(BondOutcome.DISCONNECTED) }
        return true
    }

    fun isWaiting(address: String): Boolean = synchronized(this) { waiting.containsKey(address) }

    fun currentGeneration(address: String): Int? = synchronized(this) { waiting[address]?.generation }

    /** The device entered BOND_BONDING: a later failure belongs to this attempt. */
    fun bondingStarted(address: String, generation: Int? = null) = synchronized(this) {
        val current = waiting[address] ?: return@synchronized
        if (generation == null || current.generation == generation) {
            current.sawBonding = true
        }
    }

    /**
     * Completes [address]'s waiters, only for [generation] when it is given. A
     * failure broadcast ([requireBonding]) completes an attempt only after it was
     * seen bonding: a BOND_NONE left over from an earlier link's attempt does not
     * fail the current one.
     */
    fun complete(address: String, outcome: BondOutcome, generation: Int? = null, requireBonding: Boolean = false): Boolean {
        val entry = synchronized(this) {
            val current = waiting[address] ?: return false
            if (generation != null && current.generation != generation) return false
            if (requireBonding && !current.sawBonding) return false
            waiting.remove(address)
        } ?: return false
        entry.callbacks.forEach { it(outcome) }
        return true
    }
}
