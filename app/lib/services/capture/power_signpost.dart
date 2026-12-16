import 'dart:async';
import 'dart:developer' as developer;
import 'dart:io';

import 'package:flutter/services.dart';

/// A rare state change worth seeing in a device power trace (SCA-9445): a Dart Timeline event, and on
/// iOS an os_signpost Point of Interest, which Power Profiler records in every build. Never per packet.
class PowerSignpost {
  PowerSignpost._();

  static const _channel = MethodChannel('com.omi/power_signpost');
  static bool _native = Platform.isIOS;

  static void event(String name, [String? detail]) {
    developer.Timeline.instantSync(name, arguments: detail == null ? null : {'reason': detail});
    if (!_native) return;
    unawaited(_channel.invokeMethod<void>('event', {'name': name, 'detail': detail ?? ''}).catchError((Object _) {
      _native = false; // No handler (an older host, a test): Timeline only.
    }));
  }
}
