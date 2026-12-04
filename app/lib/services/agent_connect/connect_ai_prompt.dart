// When Home offers "Bring Omi into the AI you already use": once per account, on the first open at
// least 12 hours after onboarding finished, and only once the person has a conversation to ask
// about. Anyone who already connects anything to Omi (a live OAuth grant or any MCP key) never
// sees it. Existing accounts that onboarded before this shipped are eligible on their next open.

import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/utils/logger.dart';

class ConnectAiPrompt {
  ConnectAiPrompt({
    DateTime Function()? now,
    Future<bool> Function()? hasConversation,
    Future<bool> Function()? hasAnyConnection,
    Duration? delay,
  })  : _now = now ?? DateTime.now,
        _hasConversation = hasConversation ?? _userHasConversation,
        _hasAnyConnection = hasAnyConnection ?? (() => AgentConnectService().hasAnyConnection()),
        delay = delay ?? configuredDelay;

  /// The app-wide gate Home asks.
  static ConnectAiPrompt instance = ConnectAiPrompt();

  static const defaultDelay = Duration(hours: 12);

  /// 12 hours, or `--dart-define=OMI_CONNECT_AI_PROMPT_DELAY_SECONDS=<n>` in a debug or profile
  /// build, so the prompt can be tried on a device without waiting. Release builds ignore it.
  static Duration get configuredDelay {
    if (!kReleaseMode) {
      const seconds = int.fromEnvironment('OMI_CONNECT_AI_PROMPT_DELAY_SECONDS', defaultValue: -1);
      if (seconds >= 0) return const Duration(seconds: seconds);
    }
    return defaultDelay;
  }

  static String anchorKey(String uid) => 'connectAiPrompt/v1/anchorMs/$uid';
  static String doneKey(String uid) => 'connectAiPrompt/v1/done/$uid';

  final DateTime Function() _now;
  final Future<bool> Function() _hasConversation;
  final Future<bool> Function() _hasAnyConnection;
  final Duration delay;

  bool _heldThisOpen = false;
  bool _checking = false;

  String get _uid => SharedPreferencesUtil().uid;

  /// Starts the clock when onboarding finishes on this device.
  void armAfterOnboarding() {
    final uid = _uid;
    if (uid.isEmpty) return;
    SharedPreferencesUtil().saveInt(anchorKey(uid), _now().millisecondsSinceEpoch);
  }

  /// Another first-open prompt (the trial sheet) owns this open: wait for a later one.
  void holdForThisOpen() => _heldThisOpen = true;

  /// The app came back to the foreground: a new open, so an earlier hold no longer applies.
  void releaseHold() => _heldThisOpen = false;

  bool get isDone {
    final uid = _uid;
    return uid.isEmpty || SharedPreferencesUtil().getBool(doneKey(uid));
  }

  /// Shown, answered, or not needed: never offer it again to this account on this device.
  void markDone() {
    final uid = _uid;
    if (uid.isNotEmpty) SharedPreferencesUtil().saveBool(doneKey(uid), true);
  }

  /// Whether to offer the prompt on this open. [onboardingLaunch] is true when this launch of the
  /// app began before onboarding was finished. A failed network check answers no and keeps the
  /// prompt armed for the next open.
  Future<bool> shouldShow({required bool onboardingLaunch}) async {
    if (_checking || isDone || _heldThisOpen) return false;
    final prefs = SharedPreferencesUtil();
    // The trial sheet owns the first cold launch after onboarding, and decides a few seconds in;
    // until then the two must not stack. In the launch that ran onboarding it never shows (Home
    // arms it only on a later launch), so there it does not hold this page back.
    if (prefs.homeTrialSheetPending && !onboardingLaunch) return false;
    final uid = _uid;
    final anchor = prefs.getInt(anchorKey(uid), defaultValue: -1);
    if (anchor < 0) {
      // No clock yet. In the launch that signed in (onboarding skipped because the server already
      // had it done), start the clock now; otherwise this account onboarded before this shipped.
      if (onboardingLaunch) {
        armAfterOnboarding();
        return false;
      }
    } else if (_now().isBefore(DateTime.fromMillisecondsSinceEpoch(anchor).add(delay))) {
      return false;
    }
    _checking = true;
    try {
      // Nothing to ask about yet: stay armed and look again on a later open.
      if (!await _hasConversation()) return false;
      if (await _hasAnyConnection()) {
        markDone();
        return false;
      }
      return true;
    } catch (e) {
      // Offline or a failed list: the person sees nothing and the next open checks again.
      Logger.debug('ConnectAiPrompt check failed: $e');
      return false;
    } finally {
      _checking = false;
    }
  }

  static Future<bool> _userHasConversation() async {
    final result = await getConversationsResult(limit: 1);
    if (!result.ok) throw Exception('conversations did not load');
    return result.items.isNotEmpty;
  }

  @visibleForTesting
  static void resetInstance() => instance = ConnectAiPrompt();
}
