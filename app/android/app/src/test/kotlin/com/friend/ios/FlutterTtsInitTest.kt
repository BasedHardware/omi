package com.friend.ios

import android.app.Application
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.speech.tts.Voice
import com.eyedeadevelopment.fluttertts.FlutterTtsPlugin
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.util.Locale

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], manifest = Config.NONE, application = Application::class)
class FlutterTtsInitTest {
    private class Engine : TextToSpeech(RuntimeEnvironment.getApplication(), null) {
        val events = mutableListOf<String>()
        override fun getDefaultVoice(): Voice = error("Startup must not fetch the default voice")
        override fun getVoices() = mutableSetOf(Voice("chosen", Locale.FRANCE, 300, 300, false, emptySet()))
        override fun isLanguageAvailable(locale: Locale) = LANG_AVAILABLE
        override fun setLanguage(locale: Locale): Int {
            events.add(locale.toLanguageTag())
            return LANG_AVAILABLE
        }
        override fun setVoice(voice: Voice): Int {
            events.add(voice.name)
            return SUCCESS
        }
        override fun setOnUtteranceProgressListener(listener: UtteranceProgressListener): Int {
            events.add("listener")
            return SUCCESS
        }
    }

    private val engine = Engine()
    private val plugin = FlutterTtsPlugin()
    private fun initialize() {
        fun field(name: String) = plugin.javaClass.getDeclaredField(name).apply { isAccessible = true }
        field("tts").set(plugin, engine)
        val listener = field("onInitListenerWithoutCallback").get(plugin) as TextToSpeech.OnInitListener
        listener.onInit(TextToSpeech.SUCCESS)
    }

    @Test fun startupKeepsEngineDefault() {
        initialize()
        assertEquals(listOf("listener"), engine.events)
    }

    @Test fun queuedChoicesAreAppliedOnceInOrderAndNotReset() {
        val replies = mutableListOf<Any?>()
        val result = object : MethodChannel.Result {
            override fun success(result: Any?) { replies.add(result) }
            override fun error(code: String, message: String?, details: Any?) = error(code)
            override fun notImplemented() = error("Unexpected method")
        }
        plugin.onMethodCall(MethodCall("setLanguage", "fr-FR"), result)
        plugin.onMethodCall(MethodCall("setVoice", hashMapOf("name" to "chosen", "locale" to "fr-FR")), result)
        assertEquals(0, replies.size)
        initialize()
        assertEquals(listOf("fr-FR", "chosen", "listener"), engine.events)
        assertEquals(listOf(1, 1), replies)
    }
}
