import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';

/// When this account last saw a paywall. Every paywall surface records itself when it appears, so
/// an automatic offer (`ValueMomentPaywall`) keeps [window] away from the last paywall, whatever
/// placement showed it.
abstract final class PaywallPacing {
  static const window = Duration(hours: 72);

  static String get _key => 'paywallLastShownMs:${SharedPreferencesUtil().uid}';

  /// Ticks each time a paywall records itself, so a surface that yields to paywalls can leave. A
  /// paywall records itself while it builds: a listener that rebuilds must wait for that frame to end.
  static final ValueNotifier<int> shown = ValueNotifier<int>(0);

  static void markShown({DateTime? now}) {
    SharedPreferencesUtil().saveInt(_key, (now ?? DateTime.now()).millisecondsSinceEpoch);
    shown.value++;
  }

  /// Home's free-minutes row was seen by this account in this app session. It was the session's
  /// offer, so an automatic one (`ValueMomentPaywall`) waits for a later session.
  static bool get homeOfferSeen => _homeOfferUid != null && _homeOfferUid == SharedPreferencesUtil().uid;
  static String? _homeOfferUid;

  static void markHomeOfferSeen() => _homeOfferUid = SharedPreferencesUtil().uid;

  /// This account put away an offer that is not a paywall (Home's free-minutes row, the new-owner
  /// row or its sheet) in this app session. A Pro moment waits for a later one.
  static bool get offerDeclined => _declinedUid != null && _declinedUid == SharedPreferencesUtil().uid;
  static String? _declinedUid;

  static void markOfferDeclined() => _declinedUid = SharedPreferencesUtil().uid;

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
    _declinedUid = null;
    _presenting = 0;
  }

  /// A paywall is on its way to the screen, or one appeared within [within]. [holding]: the caller's
  /// own [present] is running, so that one does not count.
  static bool shownRecently({DateTime? now, Duration within = window, bool holding = false}) {
    if (_presenting > (holding ? 1 : 0)) return true;
    final last = SharedPreferencesUtil().getInt(_key);
    if (last <= 0) return false;
    return (now ?? DateTime.now()).difference(DateTime.fromMillisecondsSinceEpoch(last)) < within;
  }
}
