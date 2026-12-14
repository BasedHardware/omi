import 'package:flutter/foundation.dart';

import 'package:omi/pages/voice_profile/teach_voice_view.dart' show TeachVoiceEvents;
import 'package:omi/utils/analytics/analytics_manager.dart' show AnalyticsManager;
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/services/experiments/guided_first_memory_gate.dart';

/// What the guided first memory reports: the experiment's exposure and its typed events
/// (contracts/analytics/consumers/onboarding-guided-first-memory.json). Counts, choices and yes/no
/// only; never what the reader said or what Omi saved.
class GuidedFirstMemoryEvents {
  const GuidedFirstMemoryEvents();

  static GuidedFirstMemoryEvents _current = const GuidedFirstMemoryEvents();

  /// Where the step and the flow send their events.
  static GuidedFirstMemoryEvents get current => _current;

  /// Tests put a recorder here; null puts the real one back.
  @visibleForTesting
  static void debugUse(GuidedFirstMemoryEvents? events) => _current = events ?? const GuidedFirstMemoryEvents();

  /// The reader reached the first-memory step while the experiment's rule reaches them: once per
  /// identity, in both groups, so day-7 retention can be compared by group.
  void exposure({required bool guided}) =>
      AnalyticsManager().recordFeatureFlagExposure(GuidedFirstMemoryGate.enabledFlag, guided ? 'guided' : 'control');

  void emit(RegisteredEvent event) => const TypedEvents().emit(event);

  /// Today's first-memory events ([TeachVoiceEvents.onboarding]: Started, Completed, Skipped), sent
  /// by the guided step too, so the onboarding charts count both groups the same way. `guided` tells
  /// the two steps apart.
  void firstMemory(String event, Map<String, Object> properties) =>
      PlatformManager.instance.analytics.track(event, properties: {...properties, 'guided': true});

  void firstMemoryStarted() =>
      firstMemory(TeachVoiceEvents.onboarding.started, {'result': 'listening', 'source': 'device'});

  void firstMemoryCompleted({required int words}) =>
      firstMemory(TeachVoiceEvents.onboarding.completed, {'words': words, 'source': 'device', 'auto': false});

  /// [phase] uses today's names: `starting` before listening began, `listening` after.
  void firstMemorySkipped({required String phase}) =>
      firstMemory(TeachVoiceEvents.onboarding.skipped, {'phase': phase});
}
