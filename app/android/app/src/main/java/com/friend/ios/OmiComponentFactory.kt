package com.friend.ios

import android.app.Activity
import android.app.AlertDialog
import android.app.Application
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.util.Log
import androidx.core.app.AppComponentFactory
import com.google.firebase.crashlytics.FirebaseCrashlytics
import dalvik.system.BaseDexClassLoader
import java.io.IOException
import java.util.zip.ZipFile

// FlutterActivity attaches its engine inside onCreate. A missing ABI split must be
// handled before that point, while Android can still create a plain Activity.
class OmiComponentFactory : AppComponentFactory() {
    private var app: Application? = null

    override fun instantiateApplicationCompat(cl: ClassLoader, className: String): Application =
        super.instantiateApplicationCompat(cl, className).also { app = it }

    override fun instantiateActivityCompat(cl: ClassLoader, className: String, intent: Intent?): Activity {
        if (className == MainActivity::class.java.name && cl is BaseDexClassLoader &&
            cl.findLibrary("flutter") == null
        ) {
            // ReLinker can still extract a packaged library the system loader missed.
            app?.applicationInfo?.let { info ->
                val apks = listOf(info.sourceDir) + info.splitSourceDirs.orEmpty()
                if (missingFlutterLibrary(apks, Build.SUPPORTED_ABIS)) return IncompleteInstallActivity()
            }
        }
        return super.instantiateActivityCompat(cl, className, intent)
    }
}

internal fun missingFlutterLibrary(apks: List<String>, abis: Array<String>): Boolean {
    if (apks.isEmpty() || abis.isEmpty()) return false
    return try {
        apks.none { path ->
            ZipFile(path).use { apk -> abis.any { apk.getEntry("lib/$it/libflutter.so") != null } }
        }
    } catch (_: IOException) {
        false // An unreadable APK is inconclusive. Leave it to the normal loader.
    }
}

internal class IncompleteInstallActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        setTheme(android.R.style.Theme_DeviceDefault_DayNight)
        super.onCreate(savedInstanceState)
        actionBar?.hide()
        if (savedInstanceState == null) reportMissingLibrary()
        AlertDialog.Builder(this)
            .setMessage(R.string.incomplete_install)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.open_google_play) { _, _ ->
                val url = Uri.parse("https://play.google.com/store/apps/details?id=$packageName")
                try {
                    startActivity(Intent(Intent.ACTION_VIEW, url))
                } catch (_: ActivityNotFoundException) {
                    Log.w("OmiInstall", "No handler for the store link")
                }
            }
            .setOnDismissListener { finish() }
            .show()
    }

    @Suppress("DEPRECATION")
    private fun reportMissingLibrary() {
        val installer = runCatching {
            if (Build.VERSION.SDK_INT >= 30) packageManager.getInstallSourceInfo(packageName).installingPackageName
            else packageManager.getInstallerPackageName(packageName)
        }.getOrNull()
        val origin = when (installer) {
            "com.android.vending" -> "play"
            null -> "unknown"
            else -> "other"
        }
        val count = applicationInfo.splitSourceDirs?.size ?: 0
        val error = IllegalStateException("Missing libflutter.so (installer=$origin, splits=$count)")
        // A partial install can also lack Crashlytics' own native libraries.
        runCatching { FirebaseCrashlytics.getInstance().recordException(error) }
            .onFailure { Log.w("OmiInstall", error.message.orEmpty()) }
    }
}
