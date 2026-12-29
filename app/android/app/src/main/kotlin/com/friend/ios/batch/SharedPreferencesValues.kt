package com.friend.ios.batch

import android.content.SharedPreferences
import java.security.MessageDigest

/** Typed reads avoid SharedPreferences.getAll(), which copies the entire preferences map.
 * Retain legacy scalar representations used by Flutter's preferences bridge. */
internal class SharedPreferencesValues(private val prefs: SharedPreferences) : NativeBlePreferences {
    // A START_STICKY restart can restore the same Flutter config before Dart runs.
    // Commit before exposing the live ID, under a native key separate from Flutter's config.
    override fun claimJournalHandoff(uid: String, deviceId: String, session: String): Boolean {
        val scope = "$uid\u0000${deviceId.lowercase()}".toByteArray()
        val hash = MessageDigest.getInstance("SHA-256").digest(scope).joinToString("") { "%02x".format(it) }
        val key = "omi.journalHandoff.$hash"
        return synchronized(prefs) {
            prefs.getString(key, null) != session && prefs.edit().putString(key, session).commit()
        }
    }

    override fun contains(key: String): Boolean = prefs.contains("flutter.$key")

    override fun string(key: String, defaultValue: String): String {
        val name = "flutter.$key"
        return try { prefs.getString(name, defaultValue) ?: defaultValue } catch (_: ClassCastException) {
            scalar(name)?.toString() ?: defaultValue
        }
    }

    override fun boolean(key: String, defaultValue: Boolean): Boolean {
        val name = "flutter.$key"
        return try { prefs.getBoolean(name, defaultValue) } catch (_: ClassCastException) {
            string(key).toBooleanStrictOrNull() ?: defaultValue
        }
    }

    override fun integer(key: String, defaultValue: Int): Int {
        val name = "flutter.$key"
        return try { prefs.getLong(name, defaultValue.toLong()).toInt() } catch (_: ClassCastException) {
            try { prefs.getInt(name, defaultValue) } catch (_: ClassCastException) {
                string(key).toIntOrNull() ?: defaultValue
            }
        }
    }

    override fun long(key: String, defaultValue: Long): Long {
        val name = "flutter.$key"
        return try { prefs.getLong(name, defaultValue) } catch (_: ClassCastException) {
            try { prefs.getInt(name, 0).toLong() } catch (_: ClassCastException) {
                string(key).toLongOrNull() ?: defaultValue
            }
        }
    }

    private fun scalar(name: String): Any? {
        try { return prefs.getBoolean(name, false) } catch (_: ClassCastException) { }
        try { return prefs.getLong(name, 0) } catch (_: ClassCastException) { }
        try { return prefs.getInt(name, 0) } catch (_: ClassCastException) { }
        return try { prefs.getFloat(name, 0f) } catch (_: ClassCastException) { null }
    }
}
