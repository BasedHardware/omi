// Fence onboarding notification telemetry before setup can suspend. The OS
// may return immediately, so a request does not prove a dialog was visible.
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

class OnboardingNotificationObserver {
  OnboardingNotificationObserver._(this._enabled, this._emit);

  final int _epoch = AnalyticsManager.identityEpoch;
  final bool Function() _enabled;
  final void Function(RegisteredEvent) _emit;

  static OnboardingNotificationObserver? begin({
    required bool Function() enabled,
    void Function(RegisteredEvent)? emit,
  }) {
    try {
      if (enabled()) return OnboardingNotificationObserver._(enabled, emit ?? const TypedEvents().emit);
    } catch (_) {
      // Missing telemetry must never suppress the request.
    }
    return null;
  }

  bool _record(OnboardingNotificationRequestStage stage) {
    try {
      if (_epoch != AnalyticsManager.identityEpoch || !_enabled()) return false;
      _emit(OnboardingNotificationRequest(stage: stage));
      return true;
    } catch (_) {
      return false;
    }
  }

  Future<bool> observe(Future<bool> Function() request) async {
    if (!_record(OnboardingNotificationRequestStage.requested)) return request();
    try {
      final granted = await request();
      _record(granted ? OnboardingNotificationRequestStage.allowed : OnboardingNotificationRequestStage.notAllowed);
      return granted;
    } catch (_) {
      _record(OnboardingNotificationRequestStage.error);
      rethrow;
    }
  }
}
