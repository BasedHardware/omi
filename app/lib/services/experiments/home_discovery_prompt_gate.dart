// Resolves Omi's enrollment gates and splits each enrolled account independently for PostHog.
// PostHog records exposures and does not assign participants.
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

abstract final class HomeDiscoveryPromptGate {
  static Future<({bool agent, bool mac, bool tasks})> read() async {
    final answers = await Future.wait([
      _enabled(_AgentPrompt.enabledFlag, const String.fromEnvironment('OMI_HOME_AI_CARD')),
      _enabled(_MacPrompt.enabledFlag, const String.fromEnvironment('OMI_HOME_MAC_CARD')),
      _enabled(_TasksPrompt.enabledFlag, const String.fromEnvironment('OMI_HOME_TASKS_CARD')),
    ]);
    return (agent: answers[0], mac: answers[1], tasks: answers[2]);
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

  static String arm(String key, String uid) =>
      sha256.convert(utf8.encode('$key.arm.v1.$uid')).bytes.first < 128 ? 'control' : 'test';

  static void recordAgent(String arm) => _record(_AgentPrompt.enabledFlag, arm);
  static void recordMac(String arm) => _record(_MacPrompt.enabledFlag, arm);
  static void recordTasks(String arm) => _record(_TasksPrompt.enabledFlag, arm);

  static void _record(String key, String arm) {
    AnalyticsManager().recordFeatureFlagExposure(key, arm);
  }

  static Future<bool> _enabled(String flag, String debugOverride) async {
    if (kDebugMode && debugOverride == '1') return true;
    try {
      return await AnalyticsManager().isFeatureEnabled(flag).timeout(const Duration(seconds: 2));
    } catch (_) {
      return false;
    }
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
