import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

/// The plugin can return immediately, without the OS showing a dialog.
Future<bool> observeOnboardingNotificationRequest(
  Future<bool> Function() request, {
  required bool Function() enabled,
  void Function(RegisteredEvent)? emit,
}) async {
  final epoch = AnalyticsManager.identityEpoch;
  bool record(OnboardingNotificationRequestStage stage) {
    try {
      if (epoch != AnalyticsManager.identityEpoch || !enabled()) return false;
      (emit ?? const TypedEvents().emit)(OnboardingNotificationRequest(stage: stage));
      return true;
    } catch (_) {
      return false;
    }
  }

  if (!record(OnboardingNotificationRequestStage.requested)) return request();
  try {
    final granted = await request();
    record(granted ? OnboardingNotificationRequestStage.allowed : OnboardingNotificationRequestStage.notAllowed);
    return granted;
  } catch (_) {
    record(OnboardingNotificationRequestStage.error);
    rethrow;
  }
}
