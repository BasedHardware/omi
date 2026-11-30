package com.friend.ios.ble

/** How one attempt to bond a link ended. */
internal enum class BondOutcome { BONDED, CANCELLED, REFUSED, TIMEOUT, DISCONNECTED, FAILED }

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

    /** BluetoothDevice.EXTRA_REASON, a hidden extra on BOND_NONE broadcasts. */
    const val EXTRA_UNBOND_REASON = "android.bluetooth.device.extra.REASON"

    /** Hidden BluetoothDevice.UNBOND_REASON_* values. */
    fun fromUnbondReason(reason: Int): BondOutcome = when (reason) {
        1, 2 -> BondOutcome.REFUSED // AUTH_FAILED, AUTH_REJECTED
        3, 8 -> BondOutcome.CANCELLED // AUTH_CANCELED, REMOTE_AUTH_CANCELED
        4 -> BondOutcome.DISCONNECTED // REMOTE_DEVICE_DOWN
        6 -> BondOutcome.TIMEOUT // AUTH_TIMEOUT
        else -> BondOutcome.FAILED
    }

    /** Disconnect reason for Flutter, or null when the link should just reconnect. */
    fun pairingFailureReason(outcome: BondOutcome): String? = when (outcome) {
        BondOutcome.REFUSED -> "pairing_refused"
        BondOutcome.CANCELLED -> "pairing_cancelled"
        else -> null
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

    /** The device entered BOND_BONDING: a later failure belongs to this attempt. */
    fun bondingStarted(address: String) = synchronized(this) { waiting[address]?.sawBonding = true }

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
