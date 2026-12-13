package com.friend.ios.sync

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SyncTransferKeepAlivePolicyTest {

    @Test
    fun `bulk progress renews a bounded lock and a retired ticket cannot reacquire it`() {
        val acquires = mutableListOf<Long?>()
        var held = false
        val lease = SyncTransferWakeLock(true, {
            acquires.add(it)
            held = true
        }, { held = false })
        lease.start(0)
        assertEquals(listOf(300_000L), acquires)
        assertTrue(held)
        assertNull(lease.claimProgress(59_999))

        val first = requireNotNull(lease.claimProgress(60_000))
        assertNull(lease.claimProgress(61_000))
        lease.renew(first, 61_000)
        assertEquals(listOf(300_000L, 300_000L), acquires)

        val stale = requireNotNull(lease.claimProgress(121_000))
        lease.stop()
        assertFalse(held)
        lease.renew(stale, 122_000)
        assertNull(lease.claimProgress(1_000_000))
        assertEquals(2, acquires.size)

        lease.start(123_000)
        val current = requireNotNull(lease.claimProgress(183_000))
        lease.renew(stale, 183_000)
        assertEquals(3, acquires.size)
        lease.renew(current, 183_000)
        assertEquals(4, acquires.size)
    }

    @Test
    fun `wake lock rollback uses an unbounded acquire without periodic renewals`() {
        val acquires = mutableListOf<Long?>()
        val lease = SyncTransferWakeLock(false, { acquires.add(it) }, {})
        lease.start(0)
        assertEquals(listOf<Long?>(null), acquires)
        assertNull(lease.claimProgress(1_000_000))
    }

    @Test
    fun `blank notification text falls back to syncing recordings`() {
        assertEquals(
            SyncTransferKeepAlivePolicy.DEFAULT_NOTIFICATION_TEXT,
            SyncTransferKeepAlivePolicy.resolveNotificationText(null),
        )
        assertEquals(
            SyncTransferKeepAlivePolicy.DEFAULT_NOTIFICATION_TEXT,
            SyncTransferKeepAlivePolicy.resolveNotificationText("   "),
        )
        assertEquals(
            "Uploading 3 files",
            SyncTransferKeepAlivePolicy.resolveNotificationText("Uploading 3 files"),
        )
    }

    @Test
    fun `keep-alive uses a dedicated dataSync notification and wake-lock tag`() {
        assertEquals(2003, SyncTransferKeepAlivePolicy.NOTIFICATION_ID)
        assertEquals("omi:sync-transfer", SyncTransferKeepAlivePolicy.WAKE_LOCK_TAG)
        assertEquals("com.friend.ios/sync_transfer", SyncTransferKeepAlivePolicy.METHOD_CHANNEL)
    }

    @Test
    fun `service promotes onCreate before processing any start intent`() {
        val relativePath = "app/android/app/src/main/kotlin/com/friend/ios/sync/SyncTransferForegroundService.kt"
        val sourceFile = generateSequence(File(System.getProperty("user.dir") ?: ".").absoluteFile) { it.parentFile }
            .map { File(it, relativePath) }
            .firstOrNull { it.isFile } ?: error("Could not locate $relativePath")
        val source = sourceFile.readText()
        val onCreate = source.substringAfter("override fun onCreate()").substringBefore("private fun promoteColdStart()")
        assertTrue(onCreate.contains("promoteColdStart()"))
        assertFalse(onCreate.contains("buildNotification("))
        assertFalse(onCreate.contains("getStringExtra("))
        val coldStart = source.substringAfter("private fun promoteColdStart()").substringBefore("override fun onStartCommand")
        assertTrue(coldStart.contains("ForegroundStartContract.coldStartType("))
        assertTrue(coldStart.contains("startForeground("))
        assertFalse(coldStart.contains("buildNotification("))
    }
}
