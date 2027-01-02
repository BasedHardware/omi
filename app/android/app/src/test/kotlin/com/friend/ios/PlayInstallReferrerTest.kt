package com.friend.ios

import android.app.Application
import android.content.Context
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], manifest = Config.NONE, application = Application::class)
class PlayInstallReferrerTest {
    private val prefs = RuntimeEnvironment.getApplication().getSharedPreferences("referrer", Context.MODE_PRIVATE)
    private val box = "utm_source=box_qr&utm_medium=packaging"
    private val fields = mapOf("install_source" to "box_qr", "install_medium" to "packaging")

    @Test fun parsesPlayUrlAndDecodedQueryWithoutPassingThroughOtherFields() {
        val url = "https://play.google.com/store/apps/details?id=com.friend.ios" +
            "&referrer=utm_source%3Dbox_qr%26utm_medium%3Dpackaging"
        assertEquals(fields, PlayInstallReferrer.parse(url))
        assertEquals(fields, PlayInstallReferrer.parse(url.substringAfter("referrer=")))
        assertEquals(fields, PlayInstallReferrer.parse("$box&gclid=other&email=private"))
        assertEquals(fields + ("install_campaign" to "batch-2"),
            PlayInstallReferrer.parse("utm_medium=Packaging&utm_source=BOX%5FQR&utm_campaign=Batch-2"))
    }

    @Test fun rejectsAmbiguousUnknownOrUnboundedValues() {
        for (input in listOf(null, "", "utm_source=other&utm_medium=packaging", "utm_source=box_qr",
            "$box&utm_medium=second", "$box&x=" + "a".repeat(2048))) {
            assertTrue(PlayInstallReferrer.parse(input).isEmpty())
        }
        for (bad in listOf("user%40example.org", "5551234567", "two+words", "bad%ZZ", "a".repeat(49))) {
            assertEquals(fields, PlayInstallReferrer.parse("$box&utm_campaign=$bad"))
        }
        val limit = "a".repeat(48)
        assertEquals(limit, PlayInstallReferrer.parse("$box&utm_campaign=$limit")["install_campaign"])
    }

    @Test fun survivesRelaunchUntilConsumedOnceAndNeverPersistsRawReferrer() {
        var calls = 0
        fun launch() = PlayInstallReferrer.capture(prefs) {
            calls++
            "$box&gclid=private"
        }
        launch()
        launch()
        assertEquals(fields + ("attempted" to true), prefs.all)
        assertEquals(fields, PlayInstallReferrer.take(prefs))
        launch()
        assertTrue(PlayInstallReferrer.take(prefs).isEmpty())
        assertEquals(1, calls)
    }

    @Test fun playFailureIsSilentAndFinal() {
        PlayInstallReferrer.capture(prefs) { throw SecurityException() }
        PlayInstallReferrer.capture(prefs) { box }
        assertTrue(PlayInstallReferrer.take(prefs).isEmpty())
    }
}
