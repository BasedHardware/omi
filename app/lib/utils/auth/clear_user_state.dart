import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:provider/provider.dart';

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
import 'package:omi/services/home_widgets_service.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Retire services that outlive an account (capture, playback, scheduled
/// reminders and integrations). AccountProviders owns the remaining state.
Future<void> clearAllUserState(BuildContext context, {Future<bool>? captureRetirement}) async {
  final sync = context.read<SyncProvider>();
  context.read<ConversationProvider>().clearUserData();
  context.read<MessageProvider>().clearUserData();
  final retiringCapture = captureRetirement ?? context.read<CaptureProvider>().clearUserData();
  context.read<AppProvider>().clearUserData();
  context.read<PeopleProvider>().clearUserData();
  context.read<ActionItemsProvider>().clearUserData();
  context.read<UsageProvider>().clearUserData();
  context.read<PhoneCallProvider>().clearUserData();
  context.read<LocalRecordingsProvider>().clearUserData();
  context.read<DeviceProvider>().clearUserData();
  context.read<TaskIntegrationProvider>().clearUserData();
  context.read<IntegrationProvider>().clearUserData();
  // A pending or in-flight voice note must not be retried or transcribed into the next account.
  unawaited(context.read<VoiceRecorderProvider>().clearUserData());
  // No tasks or conversation titles stay on the Home Screen after signing out.
  unawaited(HomeWidgetsService.instance.clear());
  // Keep the retiring generation alive until its accepted microphone tail is sealed.
  final indexed = await retiringCapture;
  // A failed seal parked its accepted WAL rows under the old owner for the next flush.
  sync.clearUserData();
  if (!indexed && context.mounted) OmiFeedback.error(context, context.l10n.homeRowCouldNotFinishUntitled);
}
