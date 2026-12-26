package com.friend.ios.batch

import android.content.SharedPreferences
import com.google.firebase.auth.FirebaseAuth

/** The signed-in account and a forced ID token refresh for it. */
internal interface IdTokenSource {
    fun uid(): String?
    fun refresh(onToken: (String?) -> Unit)
}

internal object FirebaseIdTokenSource : IdTokenSource {
    // Firebase is not initialized in every build target.
    private fun user() = try { FirebaseAuth.getInstance().currentUser } catch (_: IllegalStateException) { null }

    override fun uid(): String? = user()?.uid

    override fun refresh(onToken: (String?) -> Unit) {
        val user = user() ?: return onToken(null)
        user.getIdToken(true).addOnCompleteListener { task ->
            onToken(if (task.isSuccessful) task.result?.token else null)
        }
    }
}

/** Renews the Firebase ID token without Flutter and stores it where the native streamer reads it. */
internal class NativeAuthTokenRenewer(
    private val prefs: SharedPreferences,
    private val source: IdTokenSource = FirebaseIdTokenSource,
) {
    private val values = SharedPreferencesValues(prefs)

    fun renew(uid: String, onResult: (String?) -> Unit) {
        if (source.uid() != uid) {
            onResult(null)
            return
        }
        source.refresh { token ->
            // The account may have signed out or switched while the request was in flight.
            if (token.isNullOrEmpty() || AndroidBackgroundBatchUploadWorker.tokenSubject(token) != uid ||
                source.uid() != uid || values.string("uid") != uid) {
                onResult(null)
            } else {
                prefs.edit().putString("flutter.nativeAuthToken", token).apply()
                onResult(token)
            }
        }
    }
}
