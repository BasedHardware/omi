package com.friend.ios.ble

import android.app.Application
import android.app.NotificationManager
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.ResolveInfo
import android.content.res.Resources
import com.friend.ios.R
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
        DeviceHealthPersistence.sessions(app).start(address, 1000, "1.0+1")
        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER).setPackage(app.packageName)
        val activity = ActivityInfo().apply { packageName = app.packageName; name = "com.friend.ios.MainActivity" }
        shadowOf(app.packageManager).addResolveInfoForIntent(launcher, ResolveInfo().apply { activityInfo = activity })
    }

    private fun prefs(name: String) = app.getSharedPreferences(name, Context.MODE_PRIVATE).edit()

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

    @Test fun `other broadcasts are ignored`() {
        update(Intent.ACTION_BOOT_COMPLETED)
        assertTrue(notices().isEmpty())
    }
}
