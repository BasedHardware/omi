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
 * Uses `VibrationEffect` predefined ticks/clicks and amplitude waveforms so Android gets the same
 * tactile grammar as iOS (crisp rigid choice clicks, double-tap success, triple-tap error, and a
 * 3-beat rising celebration crescendo) while respecting the user's system touch-feedback toggle.
 */
object OmiHapticsPlugin {
    private const val CHANNEL = "com.omi/haptics"

    fun register(context: Context, flutterEngine: FlutterEngine) {
        val appContext = context.applicationContext
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler { call, result ->
            val handled = play(appContext, call.method)
            if (handled) {
                result.success(null)
            } else {
                result.notImplemented()
            }
        }
    }

    private fun play(context: Context, method: String): Boolean {
        val recognized = method in setOf(
            "selection", "soft", "light", "rigid", "medium", "heavy",
            "success", "warning", "error", "celebration"
        )
        if (!recognized) return false

        val vibrator = resolveVibrator(context) ?: return true
        if (!vibrator.hasVibrator()) return true

        // Below API 33, VibrationAttributes.USAGE_TOUCH is unavailable, so honor the system toggle manually.
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU && !isTouchHapticsEnabled(context)) {
            return true
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val effect = buildEffect(vibrator, method) ?: return true
            vibrate(vibrator, effect)
        } else {
            @Suppress("DEPRECATION")
            when (method) {
                "selection", "soft", "light" -> vibrator.vibrate(10L)
                "rigid", "medium" -> vibrator.vibrate(18L)
                "heavy" -> vibrator.vibrate(26L)
                "success" -> vibrator.vibrate(longArrayOf(0, 20, 62, 30), -1)
                "warning" -> vibrator.vibrate(longArrayOf(0, 28, 75, 22), -1)
                "error" -> vibrator.vibrate(longArrayOf(0, 20, 52, 20, 52, 28), -1)
                "celebration" -> vibrator.vibrate(longArrayOf(0, 18, 72, 24, 78, 42), -1)
            }
        }
        return true
    }

    private fun buildEffect(vibrator: Vibrator, method: String): VibrationEffect? {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return null
        val ampControl = vibrator.hasAmplitudeControl()

        fun oneShot(ms: Long, amplitude: Int, predefined: Int? = null): VibrationEffect {
            if (!ampControl && predefined != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                return VibrationEffect.createPredefined(predefined)
            }
            return VibrationEffect.createOneShot(
                ms,
                if (ampControl) amplitude else VibrationEffect.DEFAULT_AMPLITUDE
            )
        }

        fun waveform(timings: LongArray, amplitudes: IntArray): VibrationEffect {
            return if (ampControl) {
                VibrationEffect.createWaveform(timings, amplitudes, -1)
            } else {
                VibrationEffect.createWaveform(timings, -1)
            }
        }

        return when (method) {
            "selection" -> if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                VibrationEffect.createPredefined(VibrationEffect.EFFECT_TICK)
            } else {
                oneShot(8L, 70)
            }
            "soft" -> oneShot(14L, 75, if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) VibrationEffect.EFFECT_TICK else null)
            "light" -> oneShot(12L, 115, if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) VibrationEffect.EFFECT_TICK else null)
            "rigid" -> if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                VibrationEffect.createPredefined(VibrationEffect.EFFECT_CLICK)
            } else {
                oneShot(12L, 200)
            }
            "medium" -> oneShot(18L, 175, if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) VibrationEffect.EFFECT_CLICK else null)
            "heavy" -> if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                VibrationEffect.createPredefined(VibrationEffect.EFFECT_HEAVY_CLICK)
            } else {
                oneShot(26L, 255)
            }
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

    private fun vibrate(vibrator: Vibrator, effect: VibrationEffect) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val attrs = VibrationAttributes.Builder()
                .setUsage(VibrationAttributes.USAGE_TOUCH)
                .build()
            vibrator.vibrate(effect, attrs)
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            vibrator.vibrate(effect)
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
