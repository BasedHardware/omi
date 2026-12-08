import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Home with nothing listed under a live Omi: say when the conversation shows up.
///
/// Omi flag [enabledFlag]. On only while the signed-in account's analytics identity has settled to
/// it, its last flag reload succeeded and the answer is on; anything else (signed out, anonymous,
/// an account handoff, a failed reload, no rule) is off. Follows every flag reload in the app, so
/// a rule change reaches an open Home at the next successful one.
abstract final class HomeEmptyListeningHint {
  static const enabledFlag = 'home-empty-listening-hint';

  /// Home asks for a reload at most this often for one account, on opening and on coming back to
  /// the front, and not at all when any reload for it succeeded this recently.
  static const refreshEvery = Duration(minutes: 15);

  static final ValueNotifier<bool> _on = ValueNotifier(false);
  static bool _started = false;
  static bool _pinned = false;
  static String? _askedFor;
  static DateTime? _askedAt;

  /// Rebuild on this; [enabled] is its current value.
  static ValueListenable<bool> get listenable => _on;

  static bool get enabled => _on.value;

  /// Called when Home opens; later calls do nothing.
  static void start() {
    if (_started || _pinned) return;
    _started = true;
    AnalyticsManager.settledIdentity.addListener(_resolve);
    AnalyticsManager.flagReloads.addListener(_resolve);
    _resolve();
  }

  /// The signed-in account, once analytics has settled to it; null signed out, anonymous or mid-handoff.
  static String? _owner() {
    final uid = SharedPreferencesUtil().uid;
    return uid.isNotEmpty && AnalyticsManager.settledIdentity.value == uid ? uid : null;
  }

  static void _resolve() {
    if (_pinned) return;
    final owner = _owner();
    final last = AnalyticsManager.flagReloads.value;
    _on.value = owner != null &&
        last != null &&
        last.identity == owner &&
        last.ok &&
        AnalyticsManager().isBooleanFeatureEnabledCached(enabledFlag);
  }

  /// Home opened or came back to the front: reload the account's flags unless that is not due.
  /// Joins a reload already running; its outcome arrives through [AnalyticsManager.flagReloads].
  static void refreshIfDue() {
    if (_pinned) return;
    final owner = _owner();
    if (owner == null) return;
    final now = DateTime.now();
    final last = AnalyticsManager.flagReloads.value;
    if (last != null && last.identity == owner && last.ok && now.difference(last.at) < refreshEvery) return;
    final askedAt = _askedAt;
    if (_askedFor == owner && askedAt != null && now.difference(askedAt) < refreshEvery) return;
    _askedFor = owner;
    _askedAt = now;
    unawaited(AnalyticsManager().reloadFeatureFlags());
  }

  /// Tests and debug harnesses: pins the answer; no account read follows until [debugReset].
  @visibleForTesting
  static void debugSetFlag(bool flag) {
    _pinned = true;
    _on.value = flag;
  }

  @visibleForTesting
  static void debugReset() {
    if (_started) {
      AnalyticsManager.settledIdentity.removeListener(_resolve);
      AnalyticsManager.flagReloads.removeListener(_resolve);
    }
    _started = false;
    _pinned = false;
    _askedFor = null;
    _askedAt = null;
    _on.value = false;
  }
}
