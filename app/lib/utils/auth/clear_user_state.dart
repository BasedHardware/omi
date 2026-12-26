import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/services/experiments/paused_pendant_reminder.dart';
import 'package:omi/services/home_widgets_service.dart';
import 'package:omi/services/notifications.dart' show NotificationService;
import 'package:omi/services/notifications/action_item_notification_handler.dart' show TaskReminders;
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// Clears what the leaving account shows outside the app. [reminders]: the clean-up of its task reminders, if a
/// provider already began it. Never throws; what fails is tried again, see [SharedPreferencesUtil.surfacesOwnerKey].
Future<void> clearAccountSurfaces({Future<bool>? reminders}) async {
  // No tasks or conversation titles stay on the Home Screen after signing out.
  final widgets = HomeWidgetsService.instance.clear();
  try {
    // One is about this account's recordings, the other about its pause. Under the next one nothing withdraws them.
    NotificationService.instance.clearNotification(SyncHealthWatchdog.syncStallNotificationId);
    NotificationService.instance.clearNotification(PausedPendantReminder.notificationId);
  } catch (e) {
    Logger.debug('A notification of this account could not be cleared: ${e.runtimeType}');
  }
  // Before the next account can set its own.
  final remindersGone = await (reminders ?? TaskReminders().cancelAll());
  if (await widgets && remindersGone) await SharedPreferencesUtil().remove(SharedPreferencesUtil.surfacesOwnerKey);
}

/// Retire services that outlive an account (capture, playback, scheduled
/// reminders and integrations). AccountProviders owns the remaining state.
Future<void> clearAllUserState(BuildContext context,
    {required String ownerUid, Future<bool>? captureRetirement}) async {
  final sync = context.read<SyncProvider>();
  context.read<ConversationProvider>().clearUserData();
  context.read<MessageProvider>().clearUserData(ownerUid: ownerUid);
  final retiringCapture = captureRetirement ?? context.read<CaptureProvider>().clearUserData();
  context.read<AppProvider>().clearUserData();
  context.read<PeopleProvider>().clearUserData();
  final surfaces = clearAccountSurfaces(reminders: context.read<ActionItemsProvider>().clearUserData());
  context.read<UsageProvider>().clearUserData();
  context.read<PhoneCallProvider>().clearUserData();
  context.read<LocalRecordingsProvider>().clearUserData();
  context.read<DeviceProvider>().clearUserData();
  context.read<TaskIntegrationProvider>().clearUserData();
  context.read<IntegrationProvider>().clearUserData();
  // A pending or in-flight voice note must not be retried or transcribed into the next account.
  unawaited(context.read<VoiceRecorderProvider>().clearUserData(ownerUid: ownerUid));
  final indexed = await sync.clearUserDataAfterCapture(retiringCapture, ownerUid: ownerUid);
  await surfaces;
  if (!indexed && context.mounted) OmiFeedback.error(context, context.l10n.homeRowCouldNotFinishUntitled);
}
