package com.friend.ios.ble

/** Binder threads append; the main thread drains and sends to Flutter. */
internal class BleAudioBatches<Link : Any, Messenger : Any>(
    private val schedule: (Runnable, Long) -> Unit,
    private val cancel: (Runnable) -> Unit,
    private val send: (Messenger, String, Stream, List<ByteArray>, Boolean) -> Unit,
) {
    data class Stream(val service: String, val characteristic: String)
    private data class Frame(val value: ByteArray, val batchable: Boolean)

    private inner class Batch(val messenger: Messenger, val stream: Stream) {
        val frames = mutableListOf<Frame>()
        lateinit var timer: Runnable
        var ready = false
    }

    private inner class Connection(val link: Link) {
        val batches = mutableMapOf<Stream, Batch>()
    }

    private val connections = mutableMapOf<String, Connection>()

    @Synchronized
    fun begin(address: String, link: Link) {
        end(address)
        connections[address] = Connection(link)
    }

    @Synchronized
    fun append(
        address: String, link: Link, messenger: Messenger, stream: Stream, frame: ByteArray,
        batchable: Boolean = true, isCurrentMessenger: () -> Boolean = { true },
    ) {
        val connection = connections[address]?.takeIf { it.link === link } ?: return
        if (!isCurrentMessenger()) return
        val batch = connection.batches.getOrPut(stream) {
            Batch(messenger, stream).also { pending ->
                pending.timer = Runnable { flush(address, connection, pending) }
                schedule(pending.timer, FLUSH_INTERVAL_MS)
            }
        }
        batch.frames.add(Frame(frame, batchable))
        if ((batch.frames.size == MAX_FRAMES || !batchable) && !batch.ready) {
            batch.ready = true
            cancel(batch.timer)
            schedule(batch.timer, 0)
        }
    }

    @Synchronized
    fun flushStream(address: String, stream: Stream) {
        val connection = connections[address] ?: return
        connection.batches[stream]?.let { flush(address, connection, it) }
    }

    @Synchronized
    fun flushAll(afterFlush: () -> Unit = {}) {
        connections.forEach { (address, connection) -> drain(address, connection) }
        afterFlush()
    }

    @Synchronized
    fun end(address: String, link: Link? = null) {
        val connection = connections[address] ?: return
        if (link != null && connection.link !== link) return
        connections.remove(address)
        drain(address, connection)
    }

    @Synchronized
    private fun flush(address: String, connection: Connection, batch: Batch) {
        if (connections[address] !== connection || connection.batches[batch.stream] !== batch) return
        connection.batches.remove(batch.stream)
        deliver(address, batch)
    }

    private fun drain(address: String, connection: Connection) {
        connection.batches.values.forEach { deliver(address, it) }
        connection.batches.clear()
    }

    private fun deliver(address: String, batch: Batch) {
        cancel(batch.timer)
        var audio = ArrayList<ByteArray>(MAX_FRAMES)
        for (frame in batch.frames) {
            if (frame.batchable) audio.add(frame.value)
            if (audio.isNotEmpty() && (!frame.batchable || audio.size == MAX_FRAMES)) {
                send(batch.messenger, address, batch.stream, audio, true)
                audio = ArrayList(MAX_FRAMES)
            }
            if (!frame.batchable) send(batch.messenger, address, batch.stream, listOf(frame.value), false)
        }
        if (audio.isNotEmpty()) send(batch.messenger, address, batch.stream, audio, true)
    }

    companion object {
        const val MAX_FRAMES = 12
        const val FLUSH_INTERVAL_MS = 200L
    }
}
