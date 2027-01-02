package com.friend.ios.ble

import android.app.Application
import android.app.NotificationManager
import android.content.ComponentName
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.ResolveInfo
import android.content.res.Resources
import android.net.ConnectivityManager
import android.net.Network
import android.os.Handler
import android.os.Looper
import com.friend.ios.R
import java.time.Duration
import org.junit.After
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadow.api.Shadow
import org.robolectric.shadows.ShadowNetwork
import org.robolectric.util.ReflectionHelpers

/** Simulate Android refusing a foreground start or a default-network callback. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class OmiBleForegroundServiceStartFailureTest {
    private val app = RuntimeEnvironment.getApplication()

    @After fun tearDown() {
        ReflectionHelpers.setStaticField(OmiBleManager::class.java, "_instance", null)
    }

    @Test fun refusedUpdateRestorePostsReconnectNoticeUnlessDisconnected() {
        val address = "AA:BB:CC:DD:EE:FF"
        shadowOf(app).grantPermissions("android.permission.BLUETOOTH_CONNECT")
        app.getSharedPreferences("ble_config", Context.MODE_PRIVATE).edit()
            .putString("managed_device", "$address|true").commit()
        app.getSharedPreferences("FlutterSharedPreferences", Context.MODE_PRIVATE).edit()
            .putBoolean("flutter.backgroundModeEnabled", true).commit()
        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER).setPackage(app.packageName)
        val activity = ActivityInfo().apply { packageName = app.packageName; name = "com.friend.ios.MainActivity" }
        shadowOf(app.packageManager).addResolveInfoForIntent(launcher, ResolveInfo().apply { activityInfo = activity })
        val texts = object : Resources(app.assets, app.resources.displayMetrics, app.resources.configuration) {
            override fun getString(id: Int) = when (id) {
                R.string.app_updated_title -> "updated title"
                R.string.app_updated_reconnect -> "open to reconnect"
                else -> super.getString(id)
            }
        }
        val context = object : ContextWrapper(app) {
            override fun getApplicationContext(): Context = this
            override fun getResources(): Resources = texts
            override fun startForegroundService(service: Intent): ComponentName =
                throw IllegalStateException("background start refused")
        }
        assertFalse(OmiBleForegroundService.startService(context, address, caller = "AppUpdated"))
        val manager = shadowOf(app.getSystemService(NotificationManager::class.java))
        val update = Intent(Intent.ACTION_MY_PACKAGE_REPLACED)
        AppUpdatedReceiver().onReceive(context, update)
        assertNotNull(manager.getNotification(2004))
        AppUpdatedReceiver.dismissNotice(context)
        OmiBleForegroundService.setUserDisconnected(context, true)
        AppUpdatedReceiver().onReceive(context, update)
        assertNull(manager.getNotification(2004))
    }

    @Implements(ConnectivityManager::class)
    class RefusingConnectivity {
        var attempts = 0
        var failures = 1
        var callback: ConnectivityManager.NetworkCallback? = null

        @Implementation fun getActiveNetwork(): Network? = null

        @Implementation
        fun registerDefaultNetworkCallback(listener: ConnectivityManager.NetworkCallback, handler: Handler) {
            if (++attempts <= failures) throw IllegalStateException("callback limit")
            callback = listener
        }

        @Implementation
        fun unregisterNetworkCallback(listener: ConnectivityManager.NetworkCallback) {
            if (callback === listener) callback = null
        }
    }

    @Test
    @Config(shadows = [RefusingConnectivity::class])
    fun networkCallbackRefusalKeepsOfflineSnapshotWithoutSpeculativeRetry() {
        val manager = app.getSystemService(ConnectivityManager::class.java)
        val fake = Shadow.extract<RefusingConnectivity>(manager)
        val controller = Robolectric.buildService(OmiBleForegroundService::class.java).create()
        val service = controller.get()
        val onlineField = OmiBleForegroundService::class.java.getDeclaredField("online").apply { isAccessible = true }
        assertFalse(onlineField.getBoolean(service))
        assertEquals(1, fake.attempts)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMinutes(1))
        assertEquals(1, fake.attempts)
        controller.destroy()
        assertNull(fake.callback)
    }

    @Test
    @Config(shadows = [RefusingConnectivity::class])
    fun registeredNetworkCallbackTracksAvailabilityAndUnregistersOnDestroy() {
        val manager = app.getSystemService(ConnectivityManager::class.java)
        val fake = Shadow.extract<RefusingConnectivity>(manager)
        fake.failures = 0
        val controller = Robolectric.buildService(OmiBleForegroundService::class.java).create()
        val service = controller.get()
        val onlineField = OmiBleForegroundService::class.java.getDeclaredField("online").apply { isAccessible = true }
        assertFalse(onlineField.getBoolean(service))
        assertNotNull(fake.callback)
        val network = ShadowNetwork.newInstance(42)
        fake.callback!!.onAvailable(network)
        assertTrue(onlineField.getBoolean(service))
        fake.callback!!.onLost(network)
        assertFalse(onlineField.getBoolean(service))
        controller.destroy()
        assertNull(fake.callback)
    }
}
