package com.friend.ios.batch

import android.content.SharedPreferences
import com.google.firebase.auth.FirebaseAuth

/** Renews the Firebase ID token without Flutter and stores it where the native streamer reads it. */
internal class NativeAuthTokenRenewer(private val prefs: SharedPreferences) {
    private val values = SharedPreferencesValues(prefs)

    fun renew(uid: String, onResult: (String?) -> Unit) {
        // Firebase is not initialized in every build target.
        val auth = try { FirebaseAuth.getInstance() } catch (_: IllegalStateException) { null }
        val user = auth?.currentUser
        if (auth == null || user == null || user.uid != uid) {
            onResult(null)
            return
        }
        user.getIdToken(true).addOnCompleteListener { task ->
            val token = if (task.isSuccessful) task.result?.token else null
            // The account may have signed out or switched while the request was in flight.
            if (token.isNullOrEmpty() || auth.currentUser?.uid != uid || values.string("uid") != uid) {
                onResult(null)
            } else {
                prefs.edit().putString("flutter.nativeAuthToken", token).apply()
                onResult(token)
            }
        }
    }
}
