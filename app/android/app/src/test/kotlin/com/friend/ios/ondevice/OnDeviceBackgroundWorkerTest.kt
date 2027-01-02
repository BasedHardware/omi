package com.friend.ios.ondevice

import android.content.Context
import android.os.Build
import org.robolectric.RuntimeEnvironment
import androidx.work.Configuration
import androidx.work.ListenableWorker
import androidx.work.WorkInfo
import androidx.work.WorkManager
import androidx.work.testing.SynchronousExecutor
import androidx.work.testing.TestListenableWorkerBuilder
import androidx.work.testing.WorkManagerTestInitHelper
import io.flutter.FlutterInjector
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.util.ReflectionHelpers
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class OnDeviceBackgroundWorkerTest {
    private lateinit var context: Context
    private val originalSdk = Build.VERSION.SDK_INT

    @Before fun setUp() {
        context = RuntimeEnvironment.getApplication()
        WorkManagerTestInitHelper.initializeTestWorkManager(
            context, Configuration.Builder().setExecutor(SynchronousExecutor()).build())
        context.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE).edit()
            .putBoolean("flutter.onDeviceOverflowConfigured", true).commit()
        FlutterInjector.reset()
    }

    @After fun tearDown() {
        setSdk(originalSdk)
        OnDeviceSherpaSupport.blockedSdks = emptySet()
        FlutterInjector.reset()
    }

    @Test fun chargingScheduleRequiresExternalPower() {
        val request = OnDeviceBackgroundWorker.request(true, "while_charging")
        assertTrue(request.workSpec.constraints.requiresCharging())
        assertEquals(TimeUnit.MINUTES.toMillis(15), request.workSpec.intervalDuration)
    }

    @Test fun intervalScheduleUsesThreeHoursWithoutChargingConstraint() {
        val request = OnDeviceBackgroundWorker.request(false, "every_few_hours")
        assertFalse(request.workSpec.constraints.requiresCharging())
        assertEquals(TimeUnit.HOURS.toMillis(3), request.workSpec.intervalDuration)
    }

    @Test fun supportedRejectsEveryBlockedSdkOnly() {
        (29..37).forEach { assertTrue("sdk $it", OnDeviceSherpaSupport.supported(it)) }
        OnDeviceSherpaSupport.blockedSdks = setOf(37)
        assertFalse(OnDeviceSherpaSupport.supported(37))
        (29..36).forEach { assertTrue("sdk $it", OnDeviceSherpaSupport.supported(it)) }
    }

    @Test fun android16Schedules() = assertSchedules()

    @Test fun android17Schedules() {
        setSdk(37)
        assertSchedules()
    }

    private fun assertSchedules() {
        OnDeviceBackgroundWorker.schedule(context, charging = true, schedule = "while_charging")

        val work = uniqueWork()
        assertEquals(1, work.size)
        assertEquals(WorkInfo.State.ENQUEUED, work.single().state)
        assertTrue(work.single().constraints.requiresCharging())
    }

    @Test fun blockedSdkScheduleLeavesNoEnqueuedWork() {
        OnDeviceBackgroundWorker.schedule(context, charging = true, schedule = "while_charging")
        block37()

        OnDeviceBackgroundWorker.schedule(context, charging = true, schedule = "while_charging")

        assertTrue(uniqueWork().none { it.state == WorkInfo.State.ENQUEUED || it.state == WorkInfo.State.RUNNING })
    }

    // Work queued by an older build or before the OS upgrade: one run cancels it, and the run
    // returns before the Flutter loader that every engine start needs is even initialised.
    @Test fun blockedSdkRunCancelsQueuedJobWithoutStartingAnEngine() {
        OnDeviceBackgroundWorker.schedule(context, charging = true, schedule = "while_charging")
        assertEquals(WorkInfo.State.ENQUEUED, uniqueWork().single().state)
        block37()

        val worker = TestListenableWorkerBuilder<OnDeviceBackgroundWorker>(context).build()
        // Off the main looper: without the gate the engine path dispatches to Main and never returns here.
        val result = Executors.newSingleThreadExecutor().submit<ListenableWorker.Result> { runBlocking { worker.doWork() } }
            .get(10, TimeUnit.SECONDS)

        assertEquals(ListenableWorker.Result.success(), result)
        assertEquals(WorkInfo.State.CANCELLED, uniqueWork().single().state)
        assertFalse(FlutterInjector.instance().flutterLoader().initialized())
    }

    @Test fun engineDestructionReleasesOnlyItsOwnInstallLease() {
        val headless = SpeechInstallLease()
        val live = SpeechInstallLease()
        try {
            assertTrue(headless.acquire())
            assertFalse(headless.acquire())
            live.release()
            assertFalse(live.acquire())
            headless.onEngineWillDestroy()
            assertFalse(headless.acquire())
            assertTrue(live.acquire())
            headless.release()
            assertFalse(live.acquire())
            live.onPreEngineRestart()
            assertTrue(live.acquire())
        } finally {
            headless.onEngineWillDestroy()
            live.onEngineWillDestroy()
        }
    }

    // The worker's SDK exclusions must match Dart's, or a device Dart refuses
    // would still start a headless engine every period.
    @Test fun blockedSdksMatchDartSupportsTinyAsr() {
        val catalog = source("app/lib/services/on_device/asr_model_catalog.dart")
        val getter = Regex("""bool\s+get\s+supportsTinyAsr\s*=>\s*([^;]+);""").find(catalog)?.groupValues?.get(1)
            ?.replace(Regex("""\s+"""), " ") ?: error("supportsTinyAsr getter not found")
        assertTrue(getter, getter.contains("androidSdk != null"))
        val dartBlocked = Regex("""androidSdk\s*!=\s*(\d+)""").findAll(getter).map { it.groupValues[1].toInt() }.toSet()
        assertEquals(getter, OnDeviceSherpaSupport.blockedSdks, dartBlocked)
    }

    private fun uniqueWork(): List<WorkInfo> =
        WorkManager.getInstance(context).getWorkInfosForUniqueWork(OnDeviceBackgroundWorker.NAME).get()

    private fun block37() {
        OnDeviceSherpaSupport.blockedSdks = setOf(37)
        setSdk(37)
    }

    private fun setSdk(sdk: Int) = ReflectionHelpers.setStaticField(Build.VERSION::class.java, "SDK_INT", sdk)

    private fun source(relative: String): String {
        val file = generateSequence(File(System.getProperty("user.dir") ?: ".").absoluteFile) { it.parentFile }
            .map { File(it, relative) }
            .firstOrNull { it.isFile } ?: error("Could not locate $relative")
        return file.readText()
    }
}
