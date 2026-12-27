import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/mcp_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/review_provider.dart';
import 'package:omi/providers/speaker_tag_prompts_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/pages/payments/payment_method_provider.dart';

class _ActionItemsProvider extends ChangeNotifier implements ActionItemsProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _AppProvider extends ChangeNotifier implements AppProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _CaptureProvider extends ChangeNotifier implements CaptureProvider {
  @override
  Future<bool> clearUserData({bool accountDeleted = false}) async => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _ConversationProvider extends ChangeNotifier implements ConversationProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _DeviceProvider extends ChangeNotifier implements DeviceProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FolderProvider extends ChangeNotifier implements FolderProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _GoalsProvider extends ChangeNotifier implements GoalsProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _HomeProvider extends ChangeNotifier implements HomeProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _IntegrationProvider extends ChangeNotifier implements IntegrationProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _LocalRecordingsProvider extends ChangeNotifier implements LocalRecordingsProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _McpProvider extends ChangeNotifier implements McpProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _MemoriesProvider extends ChangeNotifier implements MemoriesProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _MessageProvider extends ChangeNotifier implements MessageProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _MessagingChannelsProvider extends ChangeNotifier implements MessagingChannelsProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _PaymentMethodProvider extends ChangeNotifier implements PaymentMethodProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _PeopleProvider extends ChangeNotifier implements PeopleProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _PhoneCallProvider extends ChangeNotifier implements PhoneCallProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _ReviewProvider extends ChangeNotifier implements ReviewProvider {
  @override
  Future<void> clearUserData() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _SpeakerTagPromptsProvider extends ChangeNotifier implements SpeakerTagPromptsProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _SyncProvider extends ChangeNotifier implements SyncProvider {
  _SyncProvider(this.phone);
  final LocalWalSyncImpl Function() phone;
  @override
  void clearUserData() => phone().clearUserData();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _TaskIntegrationProvider extends ChangeNotifier implements TaskIntegrationProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _UsageProvider extends ChangeNotifier implements UsageProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _UserProvider extends ChangeNotifier implements UserProvider {
  @override
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _VoiceRecorderProvider extends ChangeNotifier implements VoiceRecorderProvider {
  @override
  Future<void> clearUserData() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// Every provider that the clean-up of an account reads. Only the recordings do anything.
Widget withUserState(LocalWalSyncImpl Function() phone, Widget child) => MultiProvider(providers: [
      ChangeNotifierProvider<ActionItemsProvider>(create: (_) => _ActionItemsProvider()),
      ChangeNotifierProvider<AppProvider>(create: (_) => _AppProvider()),
      ChangeNotifierProvider<CaptureProvider>(create: (_) => _CaptureProvider()),
      ChangeNotifierProvider<ConversationProvider>(create: (_) => _ConversationProvider()),
      ChangeNotifierProvider<DeviceProvider>(create: (_) => _DeviceProvider()),
      ChangeNotifierProvider<FolderProvider>(create: (_) => _FolderProvider()),
      ChangeNotifierProvider<GoalsProvider>(create: (_) => _GoalsProvider()),
      ChangeNotifierProvider<HomeProvider>(create: (_) => _HomeProvider()),
      ChangeNotifierProvider<IntegrationProvider>(create: (_) => _IntegrationProvider()),
      ChangeNotifierProvider<LocalRecordingsProvider>(create: (_) => _LocalRecordingsProvider()),
      ChangeNotifierProvider<McpProvider>(create: (_) => _McpProvider()),
      ChangeNotifierProvider<MemoriesProvider>(create: (_) => _MemoriesProvider()),
      ChangeNotifierProvider<MessageProvider>(create: (_) => _MessageProvider()),
      ChangeNotifierProvider<MessagingChannelsProvider>(create: (_) => _MessagingChannelsProvider()),
      ChangeNotifierProvider<PaymentMethodProvider>(create: (_) => _PaymentMethodProvider()),
      ChangeNotifierProvider<PeopleProvider>(create: (_) => _PeopleProvider()),
      ChangeNotifierProvider<PhoneCallProvider>(create: (_) => _PhoneCallProvider()),
      ChangeNotifierProvider<ReviewProvider>(create: (_) => _ReviewProvider()),
      ChangeNotifierProvider<SpeakerTagPromptsProvider>(create: (_) => _SpeakerTagPromptsProvider()),
      ChangeNotifierProvider<SyncProvider>(create: (_) => _SyncProvider(phone)),
      ChangeNotifierProvider<TaskIntegrationProvider>(create: (_) => _TaskIntegrationProvider()),
      ChangeNotifierProvider<UsageProvider>(create: (_) => _UsageProvider()),
      ChangeNotifierProvider<UserProvider>(create: (_) => _UserProvider()),
      ChangeNotifierProvider<VoiceRecorderProvider>(create: (_) => _VoiceRecorderProvider()),
    ], child: child);
