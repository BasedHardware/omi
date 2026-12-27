package com.friend.ios

import com.google.firebase.messaging.RemoteMessage
import com.klaviyo.pushFcm.KlaviyoNotification
import com.klaviyo.pushFcm.KlaviyoRemoteMessage.isKlaviyoMessage
import com.klaviyo.pushFcm.KlaviyoRemoteMessage.isKlaviyoNotification
import io.flutter.plugins.firebase.messaging.FlutterFirebaseMessagingService

/**
 * Single authoritative FirebaseMessagingService for Omi Android.
 *
 * Android delivers `com.google.firebase.MESSAGING_EVENT` to only one service in
 * the merged manifest. Extending [FlutterFirebaseMessagingService] preserves all
 * Omi backend FCM foreground, background, and token-refresh callbacks while
 * routing Klaviyo push payloads (which carry the `_k` tracking parameter) to
 * [KlaviyoNotification].
 *
 * Push token forwarding to Klaviyo is handled on the Dart side under Omi's
 * production-flavor and session-generation fence (`com.klaviyo.push.automatic_push_token_forwarding=false`),
 * so `onNewToken` simply delegates to `super.onNewToken(token)`.
 */
class OmiFirebaseMessagingService : FlutterFirebaseMessagingService() {
    override fun onMessageReceived(remoteMessage: RemoteMessage) {
        if (remoteMessage.isKlaviyoMessage) {
            if (remoteMessage.isKlaviyoNotification) {
                KlaviyoNotification(remoteMessage).displayNotification(this)
            }
            return
        }
        super.onMessageReceived(remoteMessage)
    }
}
