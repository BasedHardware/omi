// Reads the Omi rules that keep Home's three discovery cards on. A rule that is on shows its card to
// every eligible account; turning it off restores the previous Home.
import 'package:flutter/foundation.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';

typedef HomeDiscoveryFlags = ({bool agent, bool mac, bool tasks});

abstract final class HomeDiscoveryPromptGate {
  static const _debugFlags = (
    agent: String.fromEnvironment('OMI_HOME_AI_CARD') == '1',
    mac: String.fromEnvironment('OMI_HOME_MAC_CARD') == '1',
    tasks: String.fromEnvironment('OMI_HOME_TASKS_CARD') == '1',
  );

  /// The three rules, or null when the read failed or ran late.
  static Future<HomeDiscoveryFlags?> read() async {
    if (kDebugMode && (_debugFlags.agent || _debugFlags.mac || _debugFlags.tasks)) return _debugFlags;
    if (!AnalyticsManager.trackingEnabled) return (agent: false, mac: false, tasks: false);
    final analytics = AnalyticsManager();
    try {
      if (!await analytics.reloadFeatureFlags().timeout(const Duration(seconds: 5))) return null;
      return (
        agent: analytics.isBooleanFeatureEnabledCached(_AgentPrompt.enabledFlag),
        mac: analytics.isBooleanFeatureEnabledCached(_MacPrompt.enabledFlag),
        tasks: analytics.isBooleanFeatureEnabledCached(_TasksPrompt.enabledFlag),
      );
    } catch (_) {
      return null;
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
