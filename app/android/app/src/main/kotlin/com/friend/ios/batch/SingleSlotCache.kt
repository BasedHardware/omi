package com.friend.ios.batch

/**
 * One retained value. Callers still re-read the key on every use, so a
 * preference change is observed on the next call; only the load (JSON parse)
 * is skipped while the key stays the same.
 */
internal class SingleSlotCache<K, V> {
    private var filled = false
    private var key: K? = null
    private var value: V? = null

    @Synchronized
    fun get(key: K, load: () -> V): V {
        if (filled && this.key == key) {
            @Suppress("UNCHECKED_CAST")
            return value as V
        }
        val loaded = load()
        this.key = key
        this.value = loaded
        this.filled = true
        return loaded
    }
}
