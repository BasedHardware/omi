package com.friend.ios.ble

import android.app.Application
import android.app.ApplicationExitInfo
import android.app.NotificationManager
import android.bluetooth.BluetoothManager
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.ResolveInfo
import android.content.res.Resources
import com.friend.ios.R
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class AppUpdatedReceiverTest {
    private val app = RuntimeEnvironment.getApplication()

    // JVM tests do not load the app's resource table.
    private val texts = object : Resources(app.assets, app.resources.displayMetrics, app.resources.configuration) {
        override fun getString(id: Int) = when (id) {
            R.string.app_updated_title -> "updated title"
            R.string.app_updated_reconnect -> "open to reconnect"
            else -> super.getString(id)
        }
    }
    private val context = object : ContextWrapper(app) {
        override fun getApplicationContext(): Context = this
        override fun getResources(): Resources = texts
    }
    private val address = "AA:BB:CC:DD:EE:FF"

    @Before fun connectedOwnerWithBackgroundModeOff() {
        shadowOf(app).grantPermissions("android.permission.BLUETOOTH_CONNECT")
        prefs("ble_config").putString("managed_device", "$address|true").commit()
        DeviceHealthPersistence.setPolicy(app, true, 7, true)
        run(startedAt = 1_000, endedAt = 90_000)
        DeviceHealthPersistence.sessions(app).start(address, 5_000, "1.0+1")
        updatedAt(90_500)
        bluetooth(true)
        OmiBleManager.isAppForeground = false
        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER).setPackage(app.packageName)
        val activity = ActivityInfo().apply { packageName = app.packageName; name = "com.friend.ios.MainActivity" }
        shadowOf(app.packageManager).addResolveInfoForIntent(launcher, ResolveInfo().apply { activityInfo = activity })
    }

    private fun prefs(name: String) = app.getSharedPreferences(name, Context.MODE_PRIVATE).edit()

    /** What MyApp records about the process that ended before this one. */
    private fun run(startedAt: Long, endedAt: Long?, reason: Int = UPDATED) = prefs("ble_diagnostics")
        .putLong("previous_run_started_at_ms", startedAt)
        .putString("previous_run_exit", JSONObject().put("exit", endedAt?.let { JSONObject().put("timestamp_ms", it).put("reason", reason) }
            ?: JSONObject.NULL).toString())
        .commit()

    private fun updatedAt(time: Long) {
        shadowOf(app.packageManager).getInternalMutablePackageInfo(app.packageName).lastUpdateTime = time
    }

    private fun bluetooth(on: Boolean) =
        shadowOf(app.getSystemService(BluetoothManager::class.java).adapter).setEnabled(on)

    private fun update(action: String = Intent.ACTION_MY_PACKAGE_REPLACED) =
        AppUpdatedReceiver().onReceive(context, Intent(action))

    private fun notices() =
        shadowOf(app.getSystemService(NotificationManager::class.java)).allNotifications

    @Test fun `an update that cut a live link asks to open the app once`() {
        update()
        update()

        val notice = notices().single()
        assertEquals("updated title", notice.extras.getString("android.title"))
        assertEquals("open to reconnect", notice.extras.getString("android.text"))
        val tap = shadowOf(notice.contentIntent).savedIntent
        assertEquals("com.friend.ios.MainActivity", tap.component?.className)
        assertNull(shadowOf(app).nextStartedService)
    }

    @Test fun `opening the app removes the notice`() {
        update()
        AppUpdatedReceiver.dismissNotice(app)
        assertTrue(notices().isEmpty())
    }

    @Test fun `background mode reconnects instead of asking`() {
        prefs("FlutterSharedPreferences").putBoolean("flutter.backgroundModeEnabled", true).commit()
        update()
        assertTrue(notices().isEmpty())
        assertEquals(address, shadowOf(app).nextStartedService.getStringExtra("device_address"))
    }

    @Test fun `no notice when the link was already closed`() {
        DeviceHealthPersistence.sessions(app).end(address, 2000)
        update()
        assertTrue(notices().isEmpty())
    }

    @Test fun `no notice after the owner disconnected, without a pendant, or without Bluetooth access`() {
        prefs("ble_config").putBoolean("user_disconnected", true).commit()
        update()
        prefs("ble_config").putBoolean("user_disconnected", false).remove("managed_device").commit()
        update()
        prefs("ble_config").putString("managed_device", "11:22:33:44:55:66|true").commit()
        update()
        prefs("ble_config").putString("managed_device", "$address|true").commit()
        shadowOf(app).denyPermissions("android.permission.BLUETOOTH_CONNECT")
        update()
        assertTrue(notices().isEmpty())
    }

    @Test fun `no notice when a crash ended the link right before the update`() {
        run(startedAt = 1_000, endedAt = 90_000, reason = ApplicationExitInfo.REASON_CRASH)
        update()
        assertTrue(notices().isEmpty())
    }

    @Test fun `asks even when Android compiled the new version for minutes before stopping the app`() {
        updatedAt(90_000 - 10 * 60_000L)
        update()
        assertEquals(1, notices().size)
    }

    @Test fun `before Android 14 the exit has to coincide with the update`() {
        val reason = ApplicationExitInfo.REASON_USER_REQUESTED
        assertTrue(exitedForUpdate(33, reason, endedAt = 90_000, updatedAt = 90_500))
        assertFalse(exitedForUpdate(33, reason, endedAt = 90_000, updatedAt = 3 * 24 * 3600_000L))
        assertFalse(exitedForUpdate(34, reason, endedAt = 90_000, updatedAt = 90_500))
    }

    @Test fun `no notice when the updated process never held the link`() {
        // The row is from an older run; a push started this one, or an earlier update asked already.
        run(startedAt = 60_000, endedAt = 90_000)
        update()
        assertTrue(notices().isEmpty())
    }

    @Test fun `no notice when Android did not record the exit`() {
        run(startedAt = 1_000, endedAt = null)
        update()
        assertTrue(notices().isEmpty())
    }

    @Test fun `no notice with Bluetooth off or with the app already open`() {
        bluetooth(false)
        update()
        bluetooth(true)
        OmiBleManager.isAppForeground = true
        update()
        assertTrue(notices().isEmpty())
    }

    @Test fun `other broadcasts are ignored`() {
        update(Intent.ACTION_BOOT_COMPLETED)
        assertTrue(notices().isEmpty())
    }

    private companion object {
        const val UPDATED = ApplicationExitInfo.REASON_PACKAGE_UPDATED
    }
}
