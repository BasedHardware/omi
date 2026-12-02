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

  @visibleForTesting
  static void resetSession() => _homeOfferUid = null;

  static bool shownRecently({DateTime? now}) {
    final last = SharedPreferencesUtil().getInt(_key);
    if (last <= 0) return false;
    return (now ?? DateTime.now()).difference(DateTime.fromMillisecondsSinceEpoch(last)) < window;
  }
}
