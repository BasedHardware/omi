package com.friend.ios

import android.app.Application
import android.app.Service
import android.content.Intent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], manifest = Config.NONE, application = Application::class)
class NotificationOnKillServiceTest {
    private val service = Robolectric.buildService(NotificationOnKillService::class.java).create().get()

    @Test
    fun `sticky restart with a null intent stops instead of rescheduling`() {
        assertEquals(Service.START_NOT_STICKY, service.onStartCommand(null, Service.START_FLAG_RETRY, 2))
        assertTrue(shadowOf(service).isStoppedBySelf)
    }

    @Test
    fun `blank texts stop the service`() {
        val intent = Intent(RuntimeEnvironment.getApplication(), NotificationOnKillService::class.java)
            .putExtra("title", "")
            .putExtra("description", "")
        assertEquals(Service.START_NOT_STICKY, service.onStartCommand(intent, 0, 1))
        assertTrue(shadowOf(service).isStoppedBySelf)
    }

    @Test
    fun `a configured service stays running but is not restarted after a process kill`() {
        val intent = Intent(RuntimeEnvironment.getApplication(), NotificationOnKillService::class.java)
            .putExtra("title", "Omi")
            .putExtra("description", "Still listening")
        assertEquals(Service.START_NOT_STICKY, service.onStartCommand(intent, 0, 1))
        assertFalse(shadowOf(service).isStoppedBySelf)
    }
}
