// Inert providers and fixtures shared by visual audit scenarios. Each stands in for a provider
// whose real constructor reaches BLE, audio, platform channels or an un-injectable HTTP call.
import 'dart:ui' as ui;

import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/foundation.dart' show ChangeNotifier, SynchronousFuture, ValueListenable, ValueNotifier;
import 'package:flutter/painting.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:nested/nested.dart';
import 'package:provider/provider.dart';

import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/backend/http/api/memories.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/speaker_tag_prompts_wire.g.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/capture_group.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';
import 'package:omi/pages/payments/payment_method_provider.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/appearance_provider.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/locale_provider.dart';
import 'package:omi/providers/mcp_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/speaker_tag_prompts_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/devices/battery_display_policy.dart';

/// A provider for every type a registered page reads, so any page pumps without a
/// ProviderNotFoundException. A scenario seeds state by passing its own provider of the same type.
///
/// [usage] replaces the real [UsageProvider] (the one that calls payment APIs). The demo walk
/// passes a local catalog. The default stays the real provider, so a capture still shows the
/// unloaded and failed plan states.
List<SingleChildWidget> defaultAuditProviders({UsageProvider Function()? usage}) => [
      ChangeNotifierProvider(create: (_) => MessageProvider()),
      ChangeNotifierProvider(
        create: (_) => ActionItemsProvider(
          getActionItems: (
                  {limit = 100,
                  offset = 0,
                  completed,
                  conversationId,
                  startDate,
                  endDate,
                  dueStartDate,
                  dueEndDate}) async =>
              const ActionItemsResponse(actionItems: []),
          deleteActionItemRequest: (_) async => true,
          updateActionItemRequest: (id, {description, completed, dueAt}) async => null,
        ),
      ),
      ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
      ChangeNotifierProvider(create: (_) => AppProvider()),
      ChangeNotifierProvider(create: (_) => ConversationProvider(isSignedIn: () => true)),
      ChangeNotifierProvider(create: (_) => HomeProvider()),
      ChangeNotifierProvider(create: (_) => IntegrationProvider()),
      ChangeNotifierProvider(create: (_) => MessagingChannelsProvider(readConfig: () async => ChatAppsConfig.off)),
      ChangeNotifierProvider(create: (_) => FolderProvider()),
      ChangeNotifierProvider(create: (_) => (usage ?? UsageProvider.new)()),
      ChangeNotifierProvider(create: (_) => VoiceRecorderProvider()),
      ChangeNotifierProvider(
        create: (_) => MemoriesProvider(
          fetchMemoriesRequest: ({limit = 100, offset = 0, thisDeviceOnly = false}) async =>
              const GetMemoriesResult([], true),
        ),
      ),
      ChangeNotifierProvider(create: (_) => GoalsProvider()),
      ChangeNotifierProvider<TaskIntegrationProvider>(create: (_) => LoadedTaskIntegrationProvider()),
      ChangeNotifierProvider<DeviceProvider>(create: (_) => AuditDeviceProvider()),
      ChangeNotifierProvider(create: (_) => CaptureProvider()),
      ChangeNotifierProvider(create: (_) => UserProvider()),
      ChangeNotifierProvider(create: (_) => LocaleProvider()),
      ChangeNotifierProvider(create: (_) => AppearanceProvider()),
      ChangeNotifierProvider<PhoneCallProvider>(create: (_) => InertPhoneCallProvider()),
      ChangeNotifierProvider<LocalRecordingsProvider>(create: (_) => InertLocalRecordingsProvider()),
      ChangeNotifierProvider<SyncProvider>(create: (_) => InertSyncProvider()),
      ChangeNotifierProvider(
        create: (_) => PeopleProvider(loadPeople: () async => const PeopleListResponse(people: [])),
      ),
      ChangeNotifierProvider(create: (_) => OnboardingProvider()),
      ChangeNotifierProvider(create: (_) => McpProvider()),
      ChangeNotifierProvider<PaymentMethodProvider>(create: (_) => InertPaymentMethodProvider()),
      ChangeNotifierProvider(create: (_) => AuthenticationProvider(initializeListeners: false)),
      ChangeNotifierProvider(create: (_) => SpeakerTagPromptsProvider()),
    ];

/// The three things voice learning needs (the owner's own voice, cloud audio, Remember voices), as
/// the People card, the person page and the tag outcome card read them. Only the two settings
/// fetchers and writers are local; the providers are the production ones.
List<SingleChildWidget> auditVoiceSettings({bool ownVoice = true, bool cloudAudio = true, bool rememberVoices = true}) {
  var remember = rememberVoices;
  return [
    ChangeNotifierProvider<UserProvider>(
      create: (_) =>
          UserProvider(privateCloudSyncFetcher: () async => cloudAudio, privateCloudSyncSetter: (_) async => true),
    ),
    ChangeNotifierProvider<SpeakerTagPromptsProvider>(
      create: (_) => SpeakerTagPromptsProvider(
        fetchSettings: () async => ApiSuccess(GeneratedVoiceProfileSettings(saveOtherVoiceProfiles: remember)),
        updateSettings: ({saveOtherVoiceProfiles, speakerTagPromptsEnabled, required source}) async {
          remember = saveOtherVoiceProfiles ?? remember;
          return ApiSuccess(GeneratedVoiceProfileSettings(saveOtherVoiceProfiles: remember));
        },
        emit: (_) {},
      ),
    ),
    ChangeNotifierProvider<HomeProvider>(
        create: (_) => HomeProvider()
          ..hasSpeakerProfile = ownVoice
          ..speakerProfileKnown = true),
  ];
}

/// A device provider with no BLE behind it.
class AuditDeviceProvider extends ChangeNotifier implements DeviceProvider {
  AuditDeviceProvider({
    this.connected = false,
    this.battery = -1,
    this.charging = false,
    this.newFirmware = false,
    this.device,
    this.syncStalled = false,
  });
  final bool connected;
  final int battery;
  final bool charging;
  final bool newFirmware;
  final BtDevice? device;
  final bool syncStalled;

  @override
  bool get isConnected => connected;
  @override
  bool get supportsInteractiveTutorial =>
      connectedDevice?.type == DeviceType.omi &&
      DeviceUtils.isOmiCv1(modelNumber: device?.modelNumber, deviceName: device?.name);

  @override
  BtDevice? get connectedDevice => connected ? device : null;
  @override
  BtDevice? get pairedDevice => device;
  @override
  BtDevice? get accountPairedDevice => device;
  @override
  BtDevice? get capabilityNormalizedDevice => device;
  @override
  bool get hasRememberedDevice => device?.id.isNotEmpty ?? false;
  @override
  int get batteryLevel => battery;

  @override
  int get displayBatteryLevel => batteryLevel;

  @override
  bool get batteryReadingStuck => false;
  @override
  bool get awaitingFirstBatteryReading => false;
  @override
  BatteryHideReason? get batteryHideReason => null;
  @override
  int get settingsBatteryLevel => batteryLevel;
  @override
  bool get isCharging => charging;
  @override
  bool? get observedChargingStatus => charging;
  @override
  VoidCallback prepareFirstChargeCheck(String deviceId) => () {};
  @override
  bool get havingNewFirmware => newFirmware;
  @override
  bool get isSyncStalled => syncStalled;
  @override
  SyncHealthEvaluation? get syncHealth => null;
  @override
  String get latestStableFirmwareVersion => '';
  @override
  bool get offersStableFirmwareRollback => false;
  @override
  String get currentFirmwareVersion => 'Unknown';
  @override
  Future<void> getDeviceInfo({bool forceRefresh = false}) async {}
  @override
  Future<void> refreshRingStorageStatus() async {}
  @override
  OfflineStorageCapability get offlineStorageCapability => OfflineStorageCapability.unverified;
  @override
  bool get isConnecting => false;
  @override
  void setIsConnected(bool value) {}
  @override
  Future<void> initiateConnection(String source, {bool boundDeviceOnly = false}) async {}
  @override
  void setOnFirmwareUpdatePage(bool value) {}
  @override
  void resetFirmwareUpdateState() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class InertSyncProvider extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  @override
  SyncState get syncState => const SyncState();
  @override
  List<Wal> get allWals => const [];
  @override
  List<Wal> get pendingLocalTranscriptionWals => const [];
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) => const [];
  @override
  bool canPlayOrShareWal(Wal wal) => false;
  @override
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {}
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(const []);
  @override
  int get missingWalsInSeconds => 0;
  @override
  int get needsAttentionWalsCount => 0;
  @override
  List<Wal> get retryableAttentionWals =>
      allWals.where((w) => w.syncDisplayState == WalSyncDisplayState.failed).toList();
  @override
  Future<void> retryNeedsAttentionWals() async {}
  @override
  bool get isSyncing => false;
  @override
  bool get syncCompleted => false;
  @override
  List<SyncedConversationPointer> get syncedConversationsPointers => const [];
  @override
  List<Wal> get uploadedWals => const [];
  @override
  List<Wal> get displaySortedWals => const [];
  @override
  bool get isRateLimited => false;
  @override
  ({int doneSeconds, int totalSeconds, bool tracked}) get offlineServerProcessingSeconds =>
      (doneSeconds: 0, totalSeconds: 0, tracked: false);
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class InertLocalRecordingsProvider extends ChangeNotifier implements LocalRecordingsProvider {
  @override
  List<LocalRecording> get recordings => const [];
  @override
  bool get hasOwnerUnknownAudio => false;
  @override
  Future<void> refresh() async {}
  @override
  Future<void> refreshExportAvailability() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class InertPhoneCallProvider extends ChangeNotifier implements PhoneCallProvider {
  @override
  PhoneCallState get callState => PhoneCallState.idle;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class LoadedTaskIntegrationProvider extends TaskIntegrationProvider {
  @override
  bool get hasLoaded => true;
}

/// AddAppProvider's catalog calls have no injectable fetcher; keep its default empty catalog.
class InertAddAppProvider extends AddAppProvider {
  InertAddAppProvider()
      : super(listApiKeysServerFn: (_) async => const [], deleteApiKeyServerFn: (_, __) async => true);
  @override
  Future<void> getCategories() async {
    // mapCategoryIdToName() has no orElse; an empty list throws as soon as a category is shown.
    categories = [Category(title: 'Productivity', id: 'productivity')];
  }

  @override
  Future<void> getAppCapabilities() async {
    // Without any, the form is held back as "not loaded".
    capabilities = [AppCapability(title: 'Chat', id: 'chat')];
  }

  @override
  Future<void> getPaymentPlans() async {}
}

/// PaymentMethodProvider's calls have no injectable fetcher; keep its not-connected default.
class InertPaymentMethodProvider extends PaymentMethodProvider {
  @override
  Future getPaymentMethodsStatus() async {}
  @override
  Future getSupportedCountries() async {}
  @override
  Future<String?> connectStripe() async => null;
}

/// A completed synthetic conversation from 2026-09-20 10:00 local.
ServerConversation auditConversation(
  String id, {
  String title = 'Standup notes',
  bool discarded = false,
  List<TranscriptSegment> segments = const [],
  CaptureGroup? captureGroup,
}) {
  return ServerConversation(
    id: id,
    createdAt: DateTime(2026, 9, 20, 10),
    structured: Structured(
      title,
      'We agreed to simplify the recording flow and ship the revised notes Friday.',
      emoji: '\u{1F4AC}',
      category: 'work',
    ),
    status: ConversationStatus.completed,
    discarded: discarded,
    transcriptSegments: segments,
    captureGroup: captureGroup,
  );
}

/// Fills Flutter's image cache with a flat tile for each of [urls], so CachedNetworkImage renders
/// without reaching flutter_cache_manager (whose sqflite and path_provider plugins have no test
/// implementation) or the network.
Future<void> primeNetworkImages(WidgetTester tester, Iterable<String> urls) async {
  final tile = await tester.runAsync(() {
    final recorder = ui.PictureRecorder();
    Canvas(recorder).drawRect(const Rect.fromLTWH(0, 0, 8, 8), Paint()..color = const Color(0xFF5B5B66));
    return recorder.endRecording().toImage(8, 8);
  });
  for (final url in urls) {
    PaintingBinding.instance.imageCache.putIfAbsent(
      CachedNetworkImageProvider(url),
      () => OneFrameImageStreamCompleter(SynchronousFuture(ImageInfo(image: tile!.clone()))),
    );
  }
}

/// The voice step's capture (first run and the voice profile page) "hearing" what a scenario
/// says, with no audio or network.
class AuditVoiceCapture
    implements ActivationCapture, VoiceSampleProgress, EndsRecordingInProgress, ResumesPausedCapture {
  AuditVoiceCapture({required this.device, this.startResult = ActivationStart.listening});

  final bool device;
  final ActivationStart startResult;
  final ValueNotifier<String> _live = ValueNotifier('');
  final ValueNotifier<double> _voice = ValueNotifier(0);

  void say(String text, {required double voice}) {
    _live.value = text;
    _voice.value = voice;
  }

  @override
  bool get usesDevice => device && startResult == ActivationStart.listening;
  @override
  ValueListenable<String> get liveText => _live;
  @override
  ValueListenable<String> get heardText => _live;
  @override
  ValueListenable<double> get level => ValueNotifier(0.4);
  @override
  ValueListenable<double> get voiceProgress => _voice;
  @override
  Future<ActivationStart> start() async => _ended ? ActivationStart.listening : startResult;
  @override
  Future<ActivationResult> finish({Duration timeout = const Duration(seconds: 30)}) async =>
      ActivationResult(transcript: _live.value);
  @override
  Future<void> cancel() async {}

  /// Set by End Conversation and Teach or Resume Recording: the next start listens.
  bool _ended = false;
  @override
  bool get canEndRecordingInProgress => startResult == ActivationStart.busy && !_ended;
  @override
  Future<bool> endRecordingInProgress() async => _ended = true;
  @override
  Future<bool> resumePausedCapture() async => _ended = true;
}
