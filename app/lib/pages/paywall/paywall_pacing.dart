import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';

/// When this account last saw a paywall. Every paywall surface records itself when it appears, so
/// an automatic offer (`ValueMomentPaywall`) keeps [window] away from the last paywall, whatever
/// placement showed it.
abstract final class PaywallPacing {
  static const window = Duration(hours: 72);

  static String get _key => 'paywallLastShownMs:${SharedPreferencesUtil().uid}';

  /// The last onboarding paywall, and the last paywall of any other opener.
  static String get _onboardingKey => 'paywallLastOnboardingShownMs:${SharedPreferencesUtil().uid}';
  static String get _otherKey => 'paywallLastOtherShownMs:${SharedPreferencesUtil().uid}';

  /// Ticks each time a paywall records itself, so a surface that yields to paywalls can leave. A
  /// paywall records itself while it builds: a listener that rebuilds must wait for that frame to end.
  static final ValueNotifier<int> shown = ValueNotifier<int>(0);

  /// [source] is the paywall's opener; without one it counts as any paywall but onboarding's.
  static void markShown({DateTime? now, String? source}) {
    final at = (now ?? DateTime.now()).millisecondsSinceEpoch;
    SharedPreferencesUtil().saveInt(_key, at);
    SharedPreferencesUtil().saveInt(source == 'onboarding' ? _onboardingKey : _otherKey, at);
    shown.value++;
  }

  /// Home's free-minutes row was seen by this account in this app session. It was the session's
  /// offer, so an automatic one (`ValueMomentPaywall`) waits for a later session.
  static bool get homeOfferSeen => _homeOfferUid != null && _homeOfferUid == SharedPreferencesUtil().uid;
  static String? _homeOfferUid;

  static void markHomeOfferSeen() => _homeOfferUid = SharedPreferencesUtil().uid;

  /// Surfaces that decided to open a paywall which has not recorded itself yet.
  static int _presenting = 0;

  /// Opens a paywall as the one offer on its way to the screen. From this call until that paywall
  /// records itself ([markShown]), or [open] ends without one, [shownRecently] is true: nothing
  /// else offers in the frames (or the read) between the decision and the paywall. [onShown] runs
  /// when the paywall has appeared.
  static Future<void> present(Future<void> Function() open, {VoidCallback? onShown}) async {
    _presenting++;
    var held = true;
    late final VoidCallback appeared;
    void release() {
      if (!held) return;
      held = false;
      _presenting--;
      shown.removeListener(appeared);
    }

    appeared = () {
      release();
      onShown?.call();
    };
    shown.addListener(appeared);
    try {
      await open();
    } finally {
      release();
    }
  }

  @visibleForTesting
  static void resetSession() {
    _homeOfferUid = null;
    _presenting = 0;
  }

  /// The onboarding paywall is the only one that appeared within [window]. False while a paywall is
  /// on its way, and for one recorded by a build that did not keep its opener.
  static bool onlyOnboardingShownRecently({DateTime? now}) {
    if (_presenting > 0) return false;
    final prefs = SharedPreferencesUtil();
    final at = now ?? DateTime.now();
    bool recent(String key) {
      final ms = prefs.getInt(key);
      return ms > 0 && at.difference(DateTime.fromMillisecondsSinceEpoch(ms)) < window;
    }

    return recent(_onboardingKey) && !recent(_otherKey);
  }

  /// A paywall is on its way to the screen, or one appeared within [within].
  static bool shownRecently({DateTime? now, Duration within = window}) {
    if (_presenting > 0) return true;
    final last = SharedPreferencesUtil().getInt(_key);
    if (last <= 0) return false;
    return (now ?? DateTime.now()).difference(DateTime.fromMillisecondsSinceEpoch(last)) < within;
  }
}
