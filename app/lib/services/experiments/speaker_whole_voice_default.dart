// Mobile kill switch for the guarded "whole voice" default on the name-speaker sheet.
import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

abstract final class SpeakerWholeVoiceDefault {
  /// True restores the always-off default (name just this line); absent, false or unreadable keeps the guarded default.
  static const killSwitchFlag = 'mobile-speaker-whole-voice-default-off';

  @visibleForTesting
  static bool Function(String)? readFlag;

  static bool get enabled {
    try {
      return !(readFlag ?? AnalyticsManager().isBooleanFeatureEnabledCached)(killSwitchFlag);
    } catch (_) {
      return true;
    }
  }
}
