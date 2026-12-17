/// Mobile emitter for the shared fallback contract. Never accept payloads,
/// URLs, record ids, exception messages, or arbitrary labels.
library;

import 'package:omi/utils/analytics/analytics_manager.dart';

enum ApiFallbackReason { partialDecode, staleData, timeout, error, offline }

enum ApiFallbackOutcome { degraded, recovered, exhausted }

/// One fallback observation as the shared closed fields.
abstract class FallbackEvent {
  const FallbackEvent();
  Map<String, String> toFields();
}

class ApiFallbackEvent extends FallbackEvent {
  const ApiFallbackEvent({required this.reason, required this.outcome});
  final ApiFallbackReason reason;
  final ApiFallbackOutcome outcome;
  @override
  Map<String, String> toFields() => {
        'component': 'other',
        'area': 'other',
        'from': 'none',
        'to': 'none',
        'reason': switch (reason) {
          ApiFallbackReason.timeout => 'timeout',
          ApiFallbackReason.error => 'error',
          ApiFallbackReason.offline => 'offline',
          _ => 'other',
        },
        'outcome': outcome.name,
      };
}

/// Why a `Mobile Device Health Daily` row was deferred or lost.
enum DeviceHealthFallbackReason {
  /// Native recorded under another identity epoch; the policy was re-sent.
  identityMismatch('identity_mismatch'),

  /// Native recording was off (the start handshake never landed); re-sent.
  policyMissing('policy_missing'),

  /// This engine has no policy channel (Android registers it on the main activity engine only).
  policyUnavailable('policy_unavailable'),

  /// The policy call or its retirement cleanup threw.
  policyFailed('policy_failed'),

  /// Native diagnostics could not be read or decoded.
  diagnosticsUnreadable('diagnostics_unreadable'),

  /// The daily emitter threw before finishing its days.
  emitFailed('emit_failed'),

  /// A day can be neither reported nor called unworn; it gets no row.
  dayUnobserved('day_unobserved');

  const DeviceHealthFallbackReason(this.wireName);
  final String wireName;
}

class DeviceHealthFallbackEvent extends FallbackEvent {
  const DeviceHealthFallbackEvent({required this.reason, required this.outcome});
  final DeviceHealthFallbackReason reason;
  final ApiFallbackOutcome outcome;
  @override
  Map<String, String> toFields() => {
        'component': 'device_health',
        'area': 'device_health',
        'from': 'none',
        'to': 'none',
        'reason': reason.wireName,
        'outcome': outcome.name,
      };
}

/// Default sink is AnalyticsManager's existing track method; injected sink is
/// the test seam. Event name: fallback_triggered, shared closed field names.
void recordFallback(FallbackEvent event, {void Function(String, Map<String, String>)? emit}) {
  final sink = emit ?? (name, fields) => AnalyticsManager().track(name, properties: fields);
  sink('fallback_triggered', event.toFields());
}
