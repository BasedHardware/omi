import 'dart:async';
import 'dart:developer' as developer;
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// A rare state change worth seeing in a device power trace (SCA-9445): a Dart Timeline event, and on
/// iOS an os_signpost Point of Interest for Power Profiler. Never per packet.
///
/// The os_signpost needs a platform-channel call, so it is sent only from a build made for tracing:
/// a profile build (`flutter build ios --flavor prod --profile --dart-define=OMI_APP_PROFILE=mobile_beta`,
/// the phone power recipe) or any build with `--dart-define=OMI_POWER_SIGNPOSTS=true`. A release
/// build without that define never touches the channel.
class PowerSignpost {
  PowerSignpost._();

  /// Compile-time opt-in: true in profile builds and with `--dart-define=OMI_POWER_SIGNPOSTS=true`.
  static const bool tracing = kProfileMode || bool.fromEnvironment('OMI_POWER_SIGNPOSTS');

  static const _channel = MethodChannel('com.omi/power_signpost');
  static bool _native = _sendsNative(ios: Platform.isIOS, tracing: tracing);

  static bool _sendsNative({required bool ios, required bool tracing}) => ios && tracing;

  /// Test seam: re-decide, as on [ios] in a build whose opt-in is [tracing], whether [event] sends
  /// the os_signpost over the channel.
  @visibleForTesting
  static void debugReset({required bool ios, bool tracing = tracing}) =>
      _native = _sendsNative(ios: ios, tracing: tracing);

  static void event(String name, [String? detail]) {
    developer.Timeline.instantSync(name, arguments: detail == null ? null : {'reason': detail});
    if (!_native) return;
    unawaited(_channel.invokeMethod<void>('event', {'name': name, 'detail': detail ?? ''}).catchError((Object _) {
      _native = false; // No handler (an older host, a test): Timeline only.
    }));
  }
}
