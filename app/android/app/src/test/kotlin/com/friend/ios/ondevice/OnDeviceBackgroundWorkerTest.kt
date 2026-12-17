package com.friend.ios.ondevice

import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class OnDeviceBackgroundWorkerTest {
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

    @Test fun android17NeverRunsTheHeadlessWorker() {
        assertFalse(OnDeviceSherpaSupport.supported(sdk = 37, arch = "aarch64"))
        assertTrue(OnDeviceSherpaSupport.supported(sdk = 36, arch = "aarch64"))
        assertTrue(OnDeviceSherpaSupport.supported(sdk = 35, arch = "aarch64"))
        assertFalse(OnDeviceSherpaSupport.supported(sdk = 36, arch = "x86_64"))
        assertFalse(OnDeviceSherpaSupport.supported(sdk = 36, arch = null))
    }

    @Test fun unsupportedDevicesAreNotScheduledEvenWhenConfigured() {
        assertTrue(OnDeviceBackgroundWorker.shouldSchedule(enabled = true, supported = true))
        assertFalse(OnDeviceBackgroundWorker.shouldSchedule(enabled = true, supported = false))
        assertFalse(OnDeviceBackgroundWorker.shouldSchedule(enabled = false, supported = true))
    }

    @Test fun doWorkChecksSupportBeforeStartingAnEngine() {
        val worker = source("app/android/app/src/main/kotlin/com/friend/ios/ondevice/OnDeviceBackgroundWorker.kt")
        val doWork = worker.substring(worker.indexOf("override suspend fun doWork()"))
        val gate = doWork.indexOf("if (!OnDeviceSherpaSupport.supported())")
        val engine = doWork.indexOf("FlutterEngine(applicationContext)")
        assertTrue(doWork, gate >= 0 && engine > gate)
        assertTrue(doWork, doWork.substring(gate, engine).contains("cancelUniqueWork(NAME)"))
    }

    // The worker can only run Sherpa. Its gate must match Dart's, or a device Dart refuses would
    // still start a headless engine every period (Crashlytics 85c581ed on Android 17).
    @Test fun gateMatchesDartSupportsSherpa() {
        val catalog = source("app/lib/services/on_device/asr_model_catalog.dart")
        val getter = Regex("""bool get supportsSherpa => ([^;]+);""").find(catalog)?.groupValues?.get(1)
            ?: error("supportsSherpa getter not found")
        val blocked = OnDeviceSherpaSupport.blockedSdks.sorted().joinToString(" && ") { "androidSdk != $it" }
        assertEquals("arm64 && androidSdk != null && $blocked", getter.trim())
    }

    private fun source(relative: String): String {
        val file = generateSequence(File(System.getProperty("user.dir") ?: ".").absoluteFile) { it.parentFile }
            .map { File(it, relative) }
            .firstOrNull { it.isFile } ?: error("Could not locate $relative")
        return file.readText()
    }
}
