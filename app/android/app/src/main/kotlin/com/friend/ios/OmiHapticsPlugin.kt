package com.friend.ios

import android.content.Context
import android.os.Build
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.provider.Settings
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

/**
 * Native haptic bridge backing `OmiHaptics` (`com.omi/haptics`).
 *
 * Uses `VibrationEffect` predefined ticks/clicks and amplitude waveforms (minSdk 29 / Android 10+)
 * so Android gets the same tactile grammar as iOS (crisp rigid choice clicks, double-tap success,
 * triple-tap error, and a 3-beat rising celebration crescendo) while respecting the user's system
 * touch-feedback toggle.
 */
object OmiHapticsPlugin {
    private const val CHANNEL = "com.omi/haptics"

    fun register(context: Context, flutterEngine: FlutterEngine) {
        val appContext = context.applicationContext
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler { call, result ->
            if (play(appContext, call.method)) {
                result.success(null)
            } else {
                result.notImplemented()
            }
        }
    }

    private fun play(context: Context, method: String): Boolean {
        val effect = buildEffect(context, method) ?: return false
        val vibrator = resolveVibrator(context) ?: return true
        if (!vibrator.hasVibrator()) return true

        // Below API 33, VibrationAttributes.USAGE_TOUCH is unavailable, so honor the system toggle manually.
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU && !isTouchHapticsEnabled(context)) {
            return true
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val attrs = VibrationAttributes.Builder()
                .setUsage(VibrationAttributes.USAGE_TOUCH)
                .build()
            vibrator.vibrate(effect, attrs)
        } else {
            vibrator.vibrate(effect)
        }
        return true
    }

    private fun buildEffect(context: Context, method: String): VibrationEffect? {
        val vibrator = resolveVibrator(context)
        val ampControl = vibrator?.hasAmplitudeControl() == true

        fun oneShot(ms: Long, amplitude: Int, predefined: Int): VibrationEffect {
            return if (ampControl) {
                VibrationEffect.createOneShot(ms, amplitude)
            } else {
                VibrationEffect.createPredefined(predefined)
            }
        }

        fun waveform(timings: LongArray, amplitudes: IntArray): VibrationEffect {
            return if (ampControl) {
                VibrationEffect.createWaveform(timings, amplitudes, -1)
            } else {
                VibrationEffect.createWaveform(timings, -1)
            }
        }

        return when (method) {
            "selection" -> VibrationEffect.createPredefined(VibrationEffect.EFFECT_TICK)
            "soft" -> oneShot(14L, 75, VibrationEffect.EFFECT_TICK)
            "light" -> oneShot(12L, 115, VibrationEffect.EFFECT_TICK)
            "rigid" -> VibrationEffect.createPredefined(VibrationEffect.EFFECT_CLICK)
            "medium" -> oneShot(18L, 175, VibrationEffect.EFFECT_CLICK)
            "heavy" -> VibrationEffect.createPredefined(VibrationEffect.EFFECT_HEAVY_CLICK)
            "success" -> waveform(
                longArrayOf(0, 20, 62, 30),
                intArrayOf(0, 145, 0, 240)
            )
            "warning" -> waveform(
                longArrayOf(0, 28, 75, 22),
                intArrayOf(0, 210, 0, 130)
            )
            "error" -> waveform(
                longArrayOf(0, 20, 52, 20, 52, 28),
                intArrayOf(0, 195, 0, 195, 0, 245)
            )
            "celebration" -> waveform(
                longArrayOf(0, 18, 72, 24, 78, 42),
                intArrayOf(0, 115, 0, 185, 0, 255)
            )
            else -> null
        }
    }

    private fun resolveVibrator(context: Context): Vibrator? {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            val manager = context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
            manager?.defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
        }
    }

    private fun isTouchHapticsEnabled(context: Context): Boolean {
        return try {
            Settings.System.getInt(context.contentResolver, Settings.System.HAPTIC_FEEDBACK_ENABLED, 1) != 0
        } catch (_: Throwable) {
            true
        }
    }
}
