// Whether Home offers the Connect an Agent card, and the AI tools a person named in onboarding.
//
// The card replaces the full-screen page that used to open once, 12 hours after onboarding. It sits
// in Home's prompt slot until the person connects something, dismisses it, or said in onboarding
// that they use no AI tools. It needs a conversation to exist, so there is something to ask about.

import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/utils/logger.dart';

/// The answers to onboarding's "Which AI do you use?". Stored by [name].
enum AiTool { chatgpt, claude, codingAgents, personalAgents, other, none }

class AgentCardGate {
  AgentCardGate({Future<bool> Function()? hasAnyConnection, DateTime Function()? now})
      : _hasAnyConnection = hasAnyConnection ?? (() => AgentConnectService().hasAnyConnection()),
        _now = now ?? DateTime.now;

  /// The app-wide gate Home and onboarding use.
  static AgentCardGate instance = AgentCardGate();

  static String dismissedKey(String uid) => 'agentCard/v1/dismissed/$uid';
  static String dismissedAtKey(String uid) => 'agentCard/v1/dismissedAt/$uid';
  static String connectedKey(String uid) => 'agentCard/v1/connected/$uid';
  static String shownDayKey(String uid) => 'agentCard/v1/shownDay/$uid';
  static String aiToolsKey(String uid) => 'onboarding/aiTools/v1/$uid';

  /// Set by the full-screen page this card replaced, once it was shown or found a connection.
  static String _legacyPromptDoneKey(String uid) => 'connectAiPrompt/v1/done/$uid';

  final Future<bool> Function() _hasAnyConnection;
  final DateTime Function() _now;

  /// One connection check per account per app session (or until [refresh]), shared by every
  /// rebuild. Keyed by uid so a later sign-in on the same device never reuses another account's answer.
  Future<bool>? _connectionCheck;
  String? _checkedUid;

  /// Days after which a dismissed card may come back, from the card's rule. Null keeps a dismissal final.
  int? quietDaysAfterDismiss;

  String get _uid => SharedPreferencesUtil().uid;

  bool _dismissed(String uid) {
    final prefs = SharedPreferencesUtil();
    if (!prefs.getBool(dismissedKey(uid))) return false;
    final quiet = quietDaysAfterDismiss;
    final at = prefs.getInt(dismissedAtKey(uid));
    return quiet == null || at == 0 || _now().millisecondsSinceEpoch - at < Duration(days: quiet).inMilliseconds;
  }

  /// The tools the person picked in onboarding, or null when they never answered.
  Set<AiTool>? get aiTools {
    final uid = _uid;
    if (uid.isEmpty) return null;
    final saved = SharedPreferencesUtil().getStringList(aiToolsKey(uid));
    if (saved.isEmpty) return null;
    return {
      for (final name in saved)
        for (final tool in AiTool.values)
          if (tool.name == name) tool,
    };
  }

  void saveAiTools(Set<AiTool> tools) {
    final uid = _uid;
    if (uid.isEmpty || tools.isEmpty) return;
    SharedPreferencesUtil().saveStringList(aiToolsKey(uid), [for (final tool in tools) tool.name]);
  }

  /// Dismissed, connected, already shown the old page, or no AI tools: never offer the card again
  /// to this account on this device.
  bool get isDone {
    final uid = _uid;
    if (uid.isEmpty) return true;
    final prefs = SharedPreferencesUtil();
    return _dismissed(uid) ||
        prefs.getBool(connectedKey(uid)) ||
        prefs.getBool(_legacyPromptDoneKey(uid)) ||
        (aiTools?.contains(AiTool.none) ?? false);
  }

  void dismiss() {
    final uid = _uid;
    if (uid.isEmpty) return;
    SharedPreferencesUtil().saveBool(dismissedKey(uid), true);
    SharedPreferencesUtil().saveInt(dismissedAtKey(uid), _now().millisecondsSinceEpoch);
  }

  void _markConnected() {
    final uid = _uid;
    if (uid.isNotEmpty) SharedPreferencesUtil().saveBool(connectedKey(uid), true);
  }

  /// Whether nothing is connected yet, so the card may show. A failed check answers no for this
  /// session; the next app launch checks again.
  Future<bool> nothingConnected() {
    final uid = _uid;
    if (_checkedUid != uid) {
      _checkedUid = uid;
      _connectionCheck = null;
    }
    return _connectionCheck ??= () async {
      try {
        if (await _hasAnyConnection()) {
          _markConnected();
          return false;
        }
        return true;
      } catch (e) {
        Logger.debug('AgentCardGate check failed: $e');
        return false;
      }
    }();
  }

  /// A first-run user sees the examples in onboarding before Home can offer the same setup.
  void deferAfterOnboarding() {
    final uid = _uid;
    if (uid.isEmpty) return;
    SharedPreferencesUtil()
        .saveInt('agentCard/v1/eligibleAt/$uid', _now().add(const Duration(days: 1)).millisecondsSinceEpoch);
  }

  Duration get timeUntilEligible {
    final eligibleAt = SharedPreferencesUtil().getInt('agentCard/v1/eligibleAt/$_uid');
    return Duration(milliseconds: eligibleAt - _now().millisecondsSinceEpoch);
  }

  /// Checks the connection again: after Connect an Agent closes, wherever it was opened from.
  void refresh() => _connectionCheck = null;

  /// True the first time it is asked on a local day, so "shown" counts once per account a day.
  bool takeShownToday() {
    final uid = _uid;
    if (uid.isEmpty) return false;
    final now = _now();
    final today = '${now.year}-${now.month}-${now.day}';
    final prefs = SharedPreferencesUtil();
    if (prefs.getString(shownDayKey(uid)) == today) return false;
    prefs.saveString(shownDayKey(uid), today);
    return true;
  }

  @visibleForTesting
  static void resetInstance([AgentCardGate? gate]) => instance = gate ?? AgentCardGate();
}
