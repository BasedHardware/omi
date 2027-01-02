package com.friend.ios.ble

import android.app.Activity
import android.app.Application
import android.app.PendingIntent
import android.companion.CompanionDeviceManager
import android.content.Context
import android.content.Intent
import android.content.IntentSender
import android.os.Looper
import com.friend.ios.FlutterError
import java.time.Duration
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.assertSame
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.util.ReflectionHelpers

/** Connect waits for this answer with every device row disabled, so it must always come, once. */
@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class, sdk = [35])
class CompanionAssociationAnswerTest {
    class ChooserActivity : Activity() {
        var refuse = false
        var choosers = 0

        override fun startIntentSenderForResult(
            intent: IntentSender, requestCode: Int, fillInIntent: Intent?, flagsMask: Int, flagsValues: Int, extraFlags: Int,
        ) {
            if (refuse) throw IntentSender.SendIntentException("refused")
            choosers++
        }
    }

    private val address = "AA:BB:CC:DD:EE:FF"
    private val activity = Robolectric.buildActivity(ChooserActivity::class.java).get()
    private var current: Activity? = activity
    private val host = BleHostApiImpl { current }.apply { initCompanionManager(activity) }
    private val answers = mutableListOf<String>()
    private val system = shadowOf(activity.getSystemService(Context.COMPANION_DEVICE_SERVICE) as CompanionDeviceManager)
    private val chooser = PendingIntent.getActivity(activity, 0, Intent(), PendingIntent.FLAG_IMMUTABLE).intentSender

    private fun ask(): CompanionDeviceManager.Callback {
        host.requestCompanionDeviceAssociation(address) { answers += it.getOrThrow() }
        return system.lastAssociationCallback
    }

    private fun idle(seconds: Long) = shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(seconds))

    @Test fun `a failed search answers once, and a later result does not answer again`() {
        ask().onFailure("no device")
        assertEquals(listOf(""), answers)
        host.onActivityResult(OmiCompanionManager.COMPANION_REQUEST_CODE, Activity.RESULT_CANCELED, null)
        idle(60)
        assertEquals(listOf(""), answers)
    }

    @Test fun `a cancelled chooser keeps the pendants already associated`() {
        system.addAssociation("11:22:33:44:55:66")
        ask().onDeviceFound(chooser)
        host.onActivityResult(OmiCompanionManager.COMPANION_REQUEST_CODE, Activity.RESULT_CANCELED, null)
        assertEquals(listOf(""), answers)
        assertTrue(host.hasCompanionDeviceAssociation())
    }

    @Test fun `an already associated pendant answers at once without a chooser`() {
        system.addAssociation(address.lowercase())
        system.addAssociation("11:22:33:44:55:66")
        host.requestCompanionDeviceAssociation(address) { answers += it.getOrThrow() }
        assertEquals(listOf(address), answers)
        assertNull(system.lastAssociationCallback)
        assertTrue(address.equals(system.lastObservingDevicePresenceDeviceAddress, ignoreCase = true))
    }

    @Test fun `a chooser that cannot open answers`() {
        activity.refuse = true
        ask().onDeviceFound(chooser)
        assertEquals(listOf(""), answers)

        current = null
        ask().onDeviceFound(chooser)
        assertEquals(listOf("", ""), answers)
    }

    @Test fun `a search that never answers ends, and its late chooser stays closed`() {
        val callback = ask()
        idle(29)
        assertEquals(emptyList<String>(), answers)
        idle(2)
        assertEquals(listOf(""), answers)
        callback.onDeviceFound(chooser)
        assertEquals(0, activity.choosers)
    }

    @Test fun `an open chooser waits for the person, not for the clock or another screen`() {
        ask().onDeviceFound(chooser)
        assertEquals(1, activity.choosers)
        idle(300)
        host.onActivityResult(9001, Activity.RESULT_OK, Intent())
        assertEquals(emptyList<String>(), answers)
        host.onActivityResult(OmiCompanionManager.COMPANION_REQUEST_CODE, Activity.RESULT_CANCELED, null)
        assertEquals(listOf(""), answers)
    }

    @Test fun `a second request is refused before it changes anything, and the first keeps its answer`() {
        val first = ask()
        var refused: Throwable? = null
        host.requestCompanionDeviceAssociation("11:22:33:44:55:66") { refused = it.exceptionOrNull() }
        assertEquals("busy", (refused as FlutterError).code)
        assertSame("a second search started", first, system.lastAssociationCallback)
        assertEquals(emptyList<String>(), answers)

        first.onDeviceFound(chooser) // still refused while the first chooser is open
        host.requestCompanionDeviceAssociation(address) { refused = it.exceptionOrNull() }
        assertEquals("busy", (refused as FlutterError).code)
        host.onActivityResult(OmiCompanionManager.COMPANION_REQUEST_CODE, Activity.RESULT_CANCELED, null)
        assertEquals(listOf(""), answers)

        ask().onFailure("no device") // free again
        assertEquals(listOf("", ""), answers)
    }

    @Test fun `closing the activity answers a running search once, and its late chooser stays closed`() {
        val callback = ask()
        host.onActivityDestroyed()
        host.onActivityDestroyed()
        callback.onDeviceFound(chooser)
        callback.onFailure("late")
        idle(60)
        assertEquals(listOf(""), answers)
        assertEquals(0, activity.choosers)
    }

    @Test fun `closing the activity answers an open chooser once`() {
        ask().onDeviceFound(chooser)
        host.onActivityDestroyed()
        host.onActivityResult(OmiCompanionManager.COMPANION_REQUEST_CODE, Activity.RESULT_CANCELED, null)
        assertEquals(listOf(""), answers)
    }
}
