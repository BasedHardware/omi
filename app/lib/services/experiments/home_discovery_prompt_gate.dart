// Resolves Omi's enrollment gates and splits each enrolled account independently for PostHog.
// PostHog records exposures and does not assign participants.
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

typedef HomeDiscoveryFlags = ({bool agent, bool mac, bool tasks});

abstract final class HomeDiscoveryPromptGate {
  static const _debugFlags = (
    agent: String.fromEnvironment('OMI_HOME_AI_CARD') == '1',
    mac: String.fromEnvironment('OMI_HOME_MAC_CARD') == '1',
    tasks: String.fromEnvironment('OMI_HOME_TASKS_CARD') == '1',
  );

  static Future<HomeDiscoveryFlags?> read(String uid) async {
    if (kDebugMode && (_debugFlags.agent || _debugFlags.mac || _debugFlags.tasks)) return _debugFlags;
    if (!AnalyticsManager.trackingEnabled) return (agent: false, mac: false, tasks: false);
    if (AnalyticsManager.settledIdentity.value != uid) return null;
    final analytics = AnalyticsManager();
    try {
      if (!await analytics.reloadFeatureFlags().timeout(const Duration(seconds: 5))) return null;
      if (AnalyticsManager.settledIdentity.value != uid) return null;
      return (
        agent: analytics.isBooleanFeatureEnabledCached(_AgentPrompt.enabledFlag),
        mac: analytics.isBooleanFeatureEnabledCached(_MacPrompt.enabledFlag),
        tasks: analytics.isBooleanFeatureEnabledCached(_TasksPrompt.enabledFlag),
      );
    } catch (_) {
      return null;
    }
  }

  static String agentArm(String uid) => kDebugMode && const String.fromEnvironment('OMI_HOME_AI_CARD') == '1'
      ? 'test'
      : arm(_AgentPrompt.enabledFlag, uid);

  static String macArm(String uid) => kDebugMode && const String.fromEnvironment('OMI_HOME_MAC_CARD') == '1'
      ? 'test'
      : arm(_MacPrompt.enabledFlag, uid);

  static String tasksArm(String uid) => kDebugMode && const String.fromEnvironment('OMI_HOME_TASKS_CARD') == '1'
      ? 'test'
      : arm(_TasksPrompt.enabledFlag, uid);

  // Separate salt so a card's priority reveals nothing about its arm.
  static int slot(String uid, int count) =>
      count == 1 ? 0 : sha256.convert(utf8.encode('home.discovery.slot.v2.$uid')).bytes.first % count;

  static String arm(String key, String uid) =>
      sha256.convert(utf8.encode('$key.arm.v1.$uid')).bytes.first < 128 ? 'control' : 'test';

  static void recordAgent(String arm) => _record(_AgentPrompt.enabledFlag, arm);
  static void recordMac(String arm) => _record(_MacPrompt.enabledFlag, arm);
  static void recordTasks(String arm) => _record(_TasksPrompt.enabledFlag, arm);

  static void _record(String key, String arm) {
    AnalyticsManager().recordFeatureFlagExposure(key, arm, cohort: 'eligible_first_v2');
  }
}

abstract final class _AgentPrompt {
  static const enabledFlag = 'mobile-home-ai-card';
}

abstract final class _MacPrompt {
  static const enabledFlag = 'mobile-home-mac-card';
}

abstract final class _TasksPrompt {
  static const enabledFlag = 'mobile-home-tasks-card';
}
