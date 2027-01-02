package com.friend.ios.ble

/** A tag owns HIGH while its transfer is making progress. Each link has independent leases. */
internal class BleTransferPriority<Link : Any>(
    private val now: () -> Long,
    private val schedule: (Runnable, Long) -> Unit,
    private val cancel: (Runnable) -> Unit,
    private val requestHigh: (Link, Boolean) -> Boolean,
) {
    enum class Transfer { RING, STORAGE, OTA }

    private class Lease(var expiresAt: Long, val timeout: Runnable)
    private class Connection<Link>(val link: Link) {
        val leases = mutableMapOf<Transfer, Lease>()
        var desiredHigh: Boolean? = null
        var retry: Runnable? = null
    }

    private val connections = mutableMapOf<String, Connection<Link>>()

    @Synchronized
    fun begin(address: String, link: Link) {
        end(address)
        val connection = Connection(link)
        connections[address] = connection
        applyPriority(address, connection)
    }

    @Synchronized
    fun renew(address: String, link: Link, tag: Transfer) {
        val connection = connections[address]?.takeIf { it.link === link } ?: return
        val expiresAt = now() + IDLE_TIMEOUT_MS
        val existing = connection.leases[tag]
        if (existing == null) {
            val timeout = object : Runnable {
                override fun run() = expire(address, connection, tag, this)
            }
            connection.leases[tag] = Lease(expiresAt, timeout)
            schedule(timeout, IDLE_TIMEOUT_MS)
        } else {
            existing.expiresAt = expiresAt
        }
        applyPriority(address, connection)
    }

    // READ acquires HIGH. Control chatter and empty DATA must not keep a stalled lease alive.
    fun ringProgress(address: String, link: Link, opcode: Int, size: Int): Boolean =
        opcode == 0x03 && size > 1 && progress(address, link, Transfer.RING)

    @Synchronized
    fun progress(address: String, link: Link, tag: Transfer): Boolean {
        if (connections[address]?.takeIf { it.link === link }?.leases?.containsKey(tag) != true) return false
        renew(address, link, tag)
        return true
    }

    @Synchronized
    fun release(address: String, link: Link, tag: Transfer) {
        val connection = connections[address]?.takeIf { it.link === link } ?: return
        connection.leases.remove(tag)?.let { cancel(it.timeout) }
        applyPriority(address, connection)
    }

    @Synchronized
    fun end(address: String, link: Link? = null) {
        val connection = connections[address] ?: return
        if (link != null && connection.link !== link) return
        connections.remove(address)
        connection.retry?.let(cancel)
        connection.leases.values.forEach { cancel(it.timeout) }
    }

    @Synchronized
    private fun expire(address: String, connection: Connection<Link>, tag: Transfer, timer: Runnable) {
        if (connections[address] !== connection) return
        val lease = connection.leases[tag]?.takeIf { it.timeout === timer } ?: return
        val remaining = lease.expiresAt - now()
        if (remaining > 0) schedule(timer, remaining) else release(address, connection.link, tag)
    }

    private fun applyPriority(address: String, connection: Connection<Link>) {
        val high = connection.leases.isNotEmpty()
        if (connection.desiredHigh == high) return
        connection.desiredHigh = high
        connection.retry?.let(cancel)
        connection.retry = null
        if (requestHigh(connection.link, high)) return
        val retry = object : Runnable {
            private var remaining = 2

            override fun run() {
                synchronized(this@BleTransferPriority) {
                    if (connections[address] !== connection || connection.retry !== this) return
                    remaining--
                    if (requestHigh(connection.link, high) || remaining == 0) {
                        connection.retry = null
                    } else {
                        schedule(this, 1_000L)
                    }
                }
            }
        }
        connection.retry = retry
        schedule(retry, 1_000L)
    }

    companion object {
        const val IDLE_TIMEOUT_MS = 10_000L
    }
}
