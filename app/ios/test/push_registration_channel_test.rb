# frozen_string_literal: true

require 'minitest/autorun'

# Production iOS logs showed `push_registration stage=apns result=unavailable` through every retry:
# under UIScene the launch-time APNs delivery can reach the Firebase plugin before Firebase is
# configured, or before this engine's plugin listens, and iOS does not repeat it. Dart re-requests
# registration over this channel when Firebase has no APNs token.
class PushRegistrationChannelTest < Minitest::Test
  APP_ROOT = File.expand_path('../..', __dir__)
  APP_DELEGATE = File.read(File.join(APP_ROOT, 'ios', 'Runner', 'AppDelegate.swift'))
  SERVICE = File.read(File.join(APP_ROOT, 'lib', 'services', 'notifications', 'notification_service_fcm.dart'))

  def channel_body
    start = APP_DELEGATE.index('FlutterMethodChannel(name: "com.omi/push_registration"')
    refute_nil start, 'the main engine registers the push registration channel'
    APP_DELEGATE[start...APP_DELEGATE.index("\n      }\n", start)]
  end

  def test_channel_lives_on_the_main_engine
    engine = APP_DELEGATE.index('func didInitializeImplicitFlutterEngine')
    channel = APP_DELEGATE.index('FlutterMethodChannel(name: "com.omi/push_registration"')
    assert_operator engine, :<, channel
  end

  def test_channel_reregisters_for_remote_notifications_on_main
    assert_includes channel_body, 'call.method == "registerForRemoteNotifications"'
    assert_includes channel_body, 'DispatchQueue.main.async { UIApplication.shared.registerForRemoteNotifications() }'
  end

  def test_dart_uses_the_same_channel_and_method_on_ios
    assert_includes SERVICE, "MethodChannel('com.omi/push_registration')"
    assert_match(/requestApns:\s+Platform\.isIOS \? \(\) => _pushRegistrationChannel\.invokeMethod<void>\('registerForRemoteNotifications'\) : null/,
                 SERVICE)
  end
end
