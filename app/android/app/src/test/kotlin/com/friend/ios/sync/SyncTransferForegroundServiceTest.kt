package com.friend.ios.sync

import android.app.Application
import android.content.Intent
import android.content.ContextWrapper
import android.content.ComponentName
import android.content.pm.ServiceInfo
import android.os.Looper
import org.junit.Assert.*
import org.junit.Test
import org.junit.Before
import org.junit.After
import android.content.Context
import java.time.Instant
import java.util.concurrent.TimeUnit
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowPowerManager

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], manifest = Config.NONE, application = Application::class)
class SyncTransferForegroundServiceTest {
    @Before
    @After
    fun resetTimeoutPolicy() {
        preferences().edit().clear().commit()
    }

    private fun preferences() = RuntimeEnvironment.getApplication().getSharedPreferences(
        SyncTransferForegroundService.TIMEOUT_PREFS, Context.MODE_PRIVATE
    )

    @Test
    fun `bulk progress extends the native wake lock but queued progress loses ownership on stop`() {
        val context = RuntimeEnvironment.getApplication()
        assertTrue(SyncTransferForegroundService.start(context))
        val start = shadowOf(context).getNextStartedService()
        val controller = Robolectric.buildService(SyncTransferForegroundService::class.java).create()
        val service = controller.get()
        service.onStartCommand(start, 0, 1)
        val lock = ShadowPowerManager.getLatestWakeLock()
        val mainLooper = shadowOf(Looper.getMainLooper())
        assertTrue(lock.isHeld)

        mainLooper.idleFor(60, TimeUnit.SECONDS)
        SyncTransferForegroundService.onBleTransferProgress()
        mainLooper.idle()
        assertEquals(2, shadowOf(lock).timesHeld)

        mainLooper.idleFor(60, TimeUnit.SECONDS)
        SyncTransferForegroundService.onBleTransferProgress()
        SyncTransferForegroundService.stop(context)
        assertFalse(lock.isHeld)
        mainLooper.idle()
        assertEquals(2, shadowOf(lock).timesHeld)
        assertFalse(lock.isHeld)
        controller.destroy()
    }

    @Test
    fun `absent timeout marker permits normal starts`() {
        assertTrue(DataSyncTimeoutPolicy(preferences()).canStart(1_000L))
    }

    @Test
    fun `timeout refuses repeated starts across UTC midnight`() {
        val policy = DataSyncTimeoutPolicy(preferences())
        val timeout = Instant.parse("2026-10-09T23:50:00Z").toEpochMilli()
        policy.onTimeout(timeout)
        assertFalse(policy.canStart(timeout))
        assertFalse(policy.canStart(Instant.parse("2026-10-10T00:01:00Z").toEpochMilli()))
    }

    @Test
    fun `timeout permits restart at exactly 24 hours without an extra buffer`() {
        val policy = DataSyncTimeoutPolicy(preferences())
        val timeout = 1_000L
        val dayMs = 24L * 60 * 60 * 1000
        policy.onTimeout(timeout)
        assertFalse(policy.canStart(timeout + dayMs - 1))
        assertTrue(policy.canStart(timeout + dayMs))
        assertTrue(policy.canStart(timeout + dayMs + 1))
    }

    @Test
    fun `persisted timeout survives policy re-instantiation`() {
        val timeout = 1_000L
        DataSyncTimeoutPolicy(preferences()).onTimeout(timeout)
        val reopenedPreferences = RuntimeEnvironment.getApplication().getSharedPreferences(
            SyncTransferForegroundService.TIMEOUT_PREFS, Context.MODE_PRIVATE
        )
        assertEquals(timeout, reopenedPreferences.getLong(DataSyncTimeoutPolicy.TIMED_OUT_AT_KEY, -1))
        assertFalse(DataSyncTimeoutPolicy(reopenedPreferences).canStart(timeout + 1))
    }

    @Test
    fun `non-dataSync typed timeout does not stamp persisted marker`() {
        val controller = Robolectric.buildService(SyncTransferForegroundService::class.java).create()
        controller.get().onTimeout(1, ServiceInfo.FOREGROUND_SERVICE_TYPE_SHORT_SERVICE)
        assertFalse(preferences().contains(DataSyncTimeoutPolicy.TIMED_OUT_AT_KEY))
        assertTrue(DataSyncTimeoutPolicy(preferences()).canStart())
        controller.destroy()
    }

    @Test
    fun `dataSync timeout refuses new native starts before they are queued`() {
        val context = RuntimeEnvironment.getApplication()
        DataSyncTimeoutPolicy(preferences()).onTimeout()
        assertFalse(SyncTransferForegroundService.start(context))
        assertNull(shadowOf(context).getNextStartedService())
    }

    @Test
    fun `bringing the app to the foreground lifts the refusal until the next timeout`() {
        val context = RuntimeEnvironment.getApplication()
        DataSyncTimeoutPolicy(preferences()).onTimeout()
        assertFalse(SyncTransferForegroundService.start(context))

        SyncTransferForegroundService.onAppForegrounded(context)

        assertTrue(SyncTransferForegroundService.start(context))
        assertNotNull(shadowOf(context).getNextStartedService())

        DataSyncTimeoutPolicy(preferences()).onTimeout()
        assertFalse(SyncTransferForegroundService.start(context))
    }

    @Test
    fun `queued restart delivered after dataSync timeout promotes shortService before stopping`() {
        val context = RuntimeEnvironment.getApplication()
        assertTrue(SyncTransferForegroundService.start(context))
        val start = shadowOf(context).getNextStartedService()
        val controller = Robolectric.buildService(SyncTransferForegroundService::class.java).create()
        val service = controller.get()
        service.onStartCommand(start, 0, 1)
        val wakeLock = ShadowPowerManager.getLatestWakeLock()
        assertTrue(SyncTransferForegroundService.start(context))
        val restart = shadowOf(context).getNextStartedService()

        service.onTimeout(1, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        assertNull(shadowOf(service).lastForegroundNotification)
        assertTrue(preferences().contains(DataSyncTimeoutPolicy.TIMED_OUT_AT_KEY))

        assertEquals(android.app.Service.START_NOT_STICKY, service.onStartCommand(restart, 0, 2))
        assertNotNull(shadowOf(service).lastForegroundNotification)
        assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_SHORT_SERVICE, service.foregroundServiceType)
        assertEquals(2, shadowOf(service).stopSelfResultId)
        assertSame(wakeLock, ShadowPowerManager.getLatestWakeLock())
        assertFalse(wakeLock.isHeld)
        controller.destroy()
        assertNull(shadowOf(service).lastForegroundNotification)
        assertTrue(shadowOf(service).isForegroundStopped)
    }

    @Test
    fun `immediate cancellation is queued instead of cancelling an undelivered foreground start`() {
        val context = RuntimeEnvironment.getApplication()
        assertTrue(SyncTransferForegroundService.start(context))
        val start = shadowOf(context).getNextStartedService()
        SyncTransferForegroundService.stop(context)
        val stop = shadowOf(context).getNextStartedService()
        assertEquals(start.component, stop.component)
        assertEquals("com.friend.ios.sync.STOP", stop.action)
        assertNull(shadowOf(context).getNextStoppedService())

        val controller = Robolectric.buildService(SyncTransferForegroundService::class.java).create()
        val service = controller.get()
        assertNotNull(shadowOf(service).lastForegroundNotification)
        service.onStartCommand(start, 0, 1)
        // Cancellation arrived before delivery: promote, then stop without
        // ever acquiring a transfer wake lock.
        assertNull(ShadowPowerManager.getLatestWakeLock())
        service.onStartCommand(stop, 0, 2)
        assertEquals(2, shadowOf(service).stopSelfResultId)
        controller.destroy()
        assertNull(ShadowPowerManager.getLatestWakeLock())
    }

    @Test
    fun `a stale queued stop does not terminate a later accepted start`() {
        val context = RuntimeEnvironment.getApplication()
        assertTrue(SyncTransferForegroundService.start(context))
        val firstStart = shadowOf(context).getNextStartedService()
        SyncTransferForegroundService.stop(context)
        val staleStop = shadowOf(context).getNextStartedService()
        // The later start() resets cancellationRequested synchronously, before
        // the system delivers the queued stop above to onStartCommand.
        assertTrue(SyncTransferForegroundService.start(context))
        val laterStart = shadowOf(context).getNextStartedService()
        val controller = Robolectric.buildService(SyncTransferForegroundService::class.java).create()
        val service = controller.get()
        service.onStartCommand(firstStart, 0, 1)
        // The stale stop's own action is ACTION_STOP, but cancellationRequested
        // is already false, so it must not call stopSelfResult -- an id-based
        // staleness check on this intent could race against the OS still
        // believing it to be the most recently delivered command.
        service.onStartCommand(staleStop, 0, 2)
        assertEquals(0, shadowOf(service).stopSelfResultId)
        assertFalse(shadowOf(service).isForegroundStopped)
        assertTrue(ShadowPowerManager.getLatestWakeLock().isHeld)
        service.onStartCommand(laterStart, 0, 3)
        assertNotNull(shadowOf(service).lastForegroundNotification)
        assertTrue(ShadowPowerManager.getLatestWakeLock().isHeld)
        controller.destroy()
        assertFalse(ShadowPowerManager.getLatestWakeLock().isHeld)
    }

    @Test
    fun `one hundred queued start-stop pairs cannot terminate the final accepted start`() {
        // The emulator probe's burst case: every command below is sent on the
        // main thread before any of them is delivered, so the final start()
        // has already cleared cancellationRequested when the first one lands.
        val context = RuntimeEnvironment.getApplication()
        val queued = ArrayList<Intent>()
        repeat(100) {
            assertTrue(SyncTransferForegroundService.start(context))
            queued.add(shadowOf(context).getNextStartedService())
            SyncTransferForegroundService.stop(context)
            queued.add(shadowOf(context).getNextStartedService())
        }
        assertTrue(SyncTransferForegroundService.start(context))
        queued.add(shadowOf(context).getNextStartedService())
        val controller = Robolectric.buildService(SyncTransferForegroundService::class.java).create()
        val service = controller.get()
        queued.forEachIndexed { index, intent ->
            assertEquals(android.app.Service.START_NOT_STICKY, service.onStartCommand(intent, 0, index + 1))
        }
        assertEquals(0, shadowOf(service).stopSelfResultId)
        assertFalse(shadowOf(service).isForegroundStopped)
        assertNotNull(shadowOf(service).lastForegroundNotification)
        assertTrue(ShadowPowerManager.getLatestWakeLock().isHeld)
        // Only the transfer's own later stop ends it.
        SyncTransferForegroundService.stop(context)
        service.onStartCommand(shadowOf(context).getNextStartedService(), 0, queued.size + 1)
        assertEquals(queued.size + 1, shadowOf(service).stopSelfResultId)
        controller.destroy()
        assertFalse(ShadowPowerManager.getLatestWakeLock().isHeld)
    }

    @Test
    fun `dataSync time limit stops the service and releases the wake lock`() {
        val context = RuntimeEnvironment.getApplication()
        assertTrue(SyncTransferForegroundService.start(context))
        val start = shadowOf(context).getNextStartedService()
        val controller = Robolectric.buildService(SyncTransferForegroundService::class.java).create()
        val service = controller.get()
        service.onStartCommand(start, 0, 1)
        assertTrue(ShadowPowerManager.getLatestWakeLock().isHeld)

        service.onTimeout(1, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)

        assertTrue(shadowOf(service).isStoppedBySelf)
        assertTrue(shadowOf(service).isForegroundStopped)
        assertFalse(ShadowPowerManager.getLatestWakeLock().isHeld)
        controller.destroy()
    }

    @Test
    fun `shortService time limit stops the service`() {
        val controller = Robolectric.buildService(SyncTransferForegroundService::class.java).create()
        val service = controller.get()

        service.onTimeout(1)
        assertTrue(DataSyncTimeoutPolicy(preferences()).canStart())
        assertFalse(preferences().contains(DataSyncTimeoutPolicy.TIMED_OUT_AT_KEY))

        assertTrue(shadowOf(service).isStoppedBySelf)
        assertTrue(shadowOf(service).isForegroundStopped)
        controller.destroy()
    }

    @Test
    fun `rejected stop retires the running service using its latest delivered start id`() {
        checkRejectedStop { throw IllegalStateException("Background service start denied") }
    }

    @Test
    fun `unresolved stop retires the running service using its latest delivered start id`() {
        checkRejectedStop { null }
    }

    private fun checkRejectedStop(reject: () -> ComponentName?) {
        val context = RuntimeEnvironment.getApplication()
        val controller = Robolectric.buildService(SyncTransferForegroundService::class.java).create()
        val service = controller.get()
        try {
            for (id in 7..8) {
                assertTrue(SyncTransferForegroundService.start(context))
                service.onStartCommand(shadowOf(context).getNextStartedService(), 0, id)
            }
            val lock = ShadowPowerManager.getLatestWakeLock()
            assertTrue(lock.isHeld)
            SyncTransferForegroundService.stop(object : ContextWrapper(context) {
                override fun startService(intent: Intent) = reject()
            })
            assertFalse(lock.isHeld)
            assertEquals(8, shadowOf(service).stopSelfResultId)
        } finally {
            controller.destroy()
        }
    }

    @Test
    fun `rejected background stop remains cancelled until the pending start promotes`() {
        val context = RuntimeEnvironment.getApplication()
        assertTrue(SyncTransferForegroundService.start(context))
        val start = shadowOf(context).getNextStartedService()
        val rejectingContext = object : ContextWrapper(context) {
            override fun startService(intent: Intent): ComponentName? {
                throw IllegalStateException("Background service start denied")
            }
        }
        SyncTransferForegroundService.stop(rejectingContext)
        val controller = Robolectric.buildService(SyncTransferForegroundService::class.java).create()
        val service = controller.get()
        service.onStartCommand(start, 0, 1)
        assertNotNull(shadowOf(service).lastForegroundNotification)
        assertEquals(1, shadowOf(service).stopSelfResultId)
        assertNull(ShadowPowerManager.getLatestWakeLock())
        controller.destroy()
    }
}
