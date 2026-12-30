package com.friend.ios.ble

import java.util.UUID

/** GATT callbacks see a handful of characteristic UUIDs, not a new one per packet. */
internal class UuidTextCache {
    private val values = HashMap<UUID, String>()

    @Synchronized
    fun lower(uuid: UUID): String = values.getOrPut(uuid) { uuid.toString().lowercase() }
}
