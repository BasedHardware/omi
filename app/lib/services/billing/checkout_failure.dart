import 'dart:async';

import 'package:omi/utils/debugging/crashlytics_manager.dart';

/// Only closed categories reach diagnostics. A checkout response can contain a
/// live session URL, and even a server's "code" can contain arbitrary text.
enum CheckoutFailureCode {
  busy('provider'),
  unexpected('provider'),
  authUnavailable('request'),
  timeout('request'),
  connection('request'),
  requestFailed('request'),
  trialUnavailable('response'),
  useGooglePlay('response'),
  playOnHold('response'),
  playCheckUnavailable('response'),
  httpError('response'),
  invalidBody('decode'),
  missingSession('decode'),
  missingReactivation('decode');

  const CheckoutFailureCode(this.stage);
  final String stage;

  static CheckoutFailureCode refusal(Object? code) => switch (code) {
        'trial_unavailable' => trialUnavailable,
        'use_google_play' => useGooglePlay,
        'play_subscription_on_hold' => playOnHold,
        'play_check_unavailable' => playCheckUnavailable,
        _ => httpError,
      };
}

final class CheckoutFailure implements Exception {
  const CheckoutFailure(this.code, {required this.superwall, this.status});

  final CheckoutFailureCode code;
  final bool superwall;
  final int? status;

  @override
  String toString() => 'Checkout session failed stage=${code.stage} code=${code.name} '
      'superwall=$superwall http=${switch (status ?? 0) { >= 100 && <= 599 => status, _ => 'none' }}';

  // Never set persistent custom keys on unrelated crashes. Never wait on the
  // reporter or let a reporting error change a purchase result.
  void report() {
    unawaited(CrashlyticsManager.instance.reportNonFatal(this, StackTrace.current).catchError((Object _) {}));
  }
}
