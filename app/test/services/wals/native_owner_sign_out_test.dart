// A native writer closed a file, but Flutter has not received its finalized callback yet.
// Exercise the mounted sign-out flow without replacing the phone ledger between logins.
import 'dart:async';
import 'dart:io';

import 'package:firebase_auth/firebase_auth.dart' show User;
import 'package:flutter/cupertino.dart' show CupertinoAlertDialog;
import 'package:flutter/foundation.dart' show defaultTargetPlatform, listEquals;
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/auth_provider.dart';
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
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_service.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../../support/custody_test_helpers.dart';
import '../../support/on_device_fakes.dart';

class _User extends Fake implements User {
  _User(this.uid);
  @override
  final String uid;
}

class _Firebase implements AuthTokenGateway {
  final auth = AuthenticationProvider(initializeListeners: false);
  final signedOut = <String>[];

  @override
  AuthUserSnapshot? currentUser;

  void signIn(String uid) {
    currentUser = AuthUserSnapshot(uid: uid);
    AuthService.instance.markAuthenticatedUser(uid);
    SharedPreferencesUtil().uid = uid;
    auth.user = _User(uid);
  }

  @override
  Future<void> signOut() async {
    signedOut.add(currentUser!.uid);
    currentUser = null;
    AuthService.instance.handleAuthUserChanged(null);
    auth.user = null;
  }

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
}

// Unrelated providers that clearAllUserState also retires.
class _Unrelated extends ChangeNotifier {
  void clearUserData() {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Conversations extends _Unrelated implements ConversationProvider {}

class _Messages extends _Unrelated implements MessageProvider {}

class _Apps extends _Unrelated implements AppProvider {}

class _People extends _Unrelated implements PeopleProvider {}

class _Actions extends _Unrelated implements ActionItemsProvider {}

class _Usage extends _Unrelated implements UsageProvider {}

class _Calls extends _Unrelated implements PhoneCallProvider {}

class _Devices extends _Unrelated implements DeviceProvider {}

class _Tasks extends _Unrelated implements TaskIntegrationProvider {}

class _Integrations extends _Unrelated implements IntegrationProvider {}

class _Recorder extends _Unrelated implements VoiceRecorderProvider {
  @override
  Future<void> clearUserData() async {}
}

Future<void> _signOut(WidgetTester tester, _Firebase firebase, CaptureProvider capture, SyncProvider sync,
    LocalRecordingsProvider view, LocalWalSyncImpl phone) async {
  final uid = SharedPreferencesUtil().uid;
  final generation = phone.sessionGeneration;
  final done = ValueNotifier(false);
  await SharedPreferencesUtil().saveString('testAccountPreference', uid);
  await tester.pumpWidget(MultiProvider(
    providers: [
      ChangeNotifierProvider<AuthenticationProvider>.value(value: firebase.auth),
      ChangeNotifierProvider<CaptureProvider>.value(value: capture),
      ChangeNotifierProvider<SyncProvider>.value(value: sync),
      ChangeNotifierProvider<LocalRecordingsProvider>.value(value: view),
      ChangeNotifierProvider<ConversationProvider>(create: (_) => _Conversations()),
      ChangeNotifierProvider<MessageProvider>(create: (_) => _Messages()),
      ChangeNotifierProvider<AppProvider>(create: (_) => _Apps()),
      ChangeNotifierProvider<PeopleProvider>(create: (_) => _People()),
      ChangeNotifierProvider<ActionItemsProvider>(create: (_) => _Actions()),
      ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage()),
      ChangeNotifierProvider<PhoneCallProvider>(create: (_) => _Calls()),
      ChangeNotifierProvider<DeviceProvider>(create: (_) => _Devices()),
      ChangeNotifierProvider<TaskIntegrationProvider>(create: (_) => _Tasks()),
      ChangeNotifierProvider<IntegrationProvider>(create: (_) => _Integrations()),
      ChangeNotifierProvider<VoiceRecorderProvider>(create: (_) => _Recorder()),
    ],
    child: ValueListenableBuilder<bool>(
      valueListenable: done,
      builder: (_, finished, __) => finished
          ? const SizedBox.shrink()
          : MaterialApp(
              navigatorKey: globalNavigatorKey,
              localizationsDelegates: AppLocalizations.localizationsDelegates,
              home: const Scaffold(body: Text('Settings')),
            ),
    ),
  ));
  expect(globalNavigatorKey.currentContext!.mounted, isTrue);
  // Keep disk work and the singleton auth mutation queue on the real clock.
  late Future<void> leaving;
  await tester.runAsync(() async {
    leaving = confirmAndSignOut(tester.element(find.text('Settings')), onSignedOut: () => done.value = true);
  });
  await tester.pumpAndSettle();
  expect(find.byType(defaultTargetPlatform == TargetPlatform.iOS ? CupertinoAlertDialog : AlertDialog), findsOneWidget);
  await tester.tap(find.text('Sign Out'));
  await tester.pump();
  await tester.runAsync(() => leaving.timeout(const Duration(seconds: 15)));
  expect(done.value, isTrue);
  expect(firebase.signedOut.last, uid);
  expect(phone.sessionGeneration, generation + 1, reason: 'the mounted provider tree retired the live ledger');
  expect(sync.allWals, isEmpty);
  expect(view.recordings, isEmpty);
  expect(SharedPreferencesUtil().uid, isEmpty);
  expect(SharedPreferencesUtil().getString('batchAudioDir'), isEmpty);
  expect(SharedPreferencesUtil().getString('testAccountPreference'), isEmpty);
  await tester.pumpWidget(const SizedBox.shrink());
  done.dispose();
}

Future<void> _decode(LocalWalSyncImpl phone, List<String> decoded) async {
  final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource());
  controller.debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
  final runner = OnDeviceRunner(
    sync: phone,
    controller: controller,
    publish: (_) {},
    emitUsage: (_) {},
    transcribeChunk: (bytes, language) async {
      decoded.add(SharedPreferencesUtil().uid);
      return const OnDeviceBatchResult(engine: 'test', text: 'test', words: [OnDeviceWord('test', 0, 1)]);
    },
  );
  try {
    await runner.run(transcribeNow: true, forceOverflowScan: true);
  } finally {
    runner.dispose();
    controller.dispose();
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const platforms = TargetPlatformVariant({TargetPlatform.android, TargetPlatform.iOS});
  for (final overflow in [false, true]) {
    for (final switchAccounts in [false, true]) {
      final marker = overflow ? 'omibatchoverflow' : 'omibatchphoneauto';
      final flow = switchAccounts ? 'A to B to A' : 'A to A';
      testWidgets('Sign Out before intake, $marker, $flow', (tester) async {
        final visibility = ListenClientState.instance;
        final wasForeground = visibility.value.foreground;
        addTearDown(() => visibility.resetForTest(foreground: wasForeground));
        final firebase = _Firebase();
        final sqliteOverride = walSqliteStoreOverride;
        final uploaded = <String>[];
        final decoded = <String>[];
        final gate = SyncUploadGate(
          limiter: SyncRateLimiter.instance,
          fairUseStatusLoader: () async => {'stage': 'none'},
          uploader: (files,
              {onUploadProgress,
              conversationId,
              captureEvidence,
              recordingSessionId,
              audioStartSeconds,
              audioEndSeconds,
              claimLiveCapture = false,
              geolocation}) async {
            uploaded.addAll(files.map((_) => SharedPreferencesUtil().uid));
            return UploadFilesResult.done(
                SyncLocalFilesResponse(newConversationIds: const [], updatedConversationIds: const []));
          },
        );
        late LocalWalSyncImpl phone;
        late Directory documents;
        late CaptureProvider capture;
        late SyncProvider sync;
        late LocalRecordingsProvider view;
        final name = 'audio_${marker}_pcm16_16000_1_fs160_1760000000.bin';
        final bytes = <int>[
          for (var i = 0; i < 600; i++) ...[64, 1, 0, 0, ...List<int>.filled(320, i % 120)]
        ];
        await tester.runAsync(() async {
          FlutterSecureStorage.setMockInitialValues({});
          documents = await custodyDirectory();
          walSqliteStoreOverride = true;
          AuthService.installLocalHarnessTokenGateway(firebase);
          firebase.signIn('alice');
          final directory = await configureNativeRecordingDirectory();
          expect(SharedPreferencesUtil().getString('batchAudioDir'), directory.path);
          final service = WalService(phoneUploadGate: gate, phoneFreeDiskBytes: () async => 1 << 34);
          phone = service.syncs.phone;
          await WalFileManager.resetIndexStoreForTesting();
          await WalFileManager.init();
          await phone.loadForOnDeviceWorker();
          expect(WalFileManager.sqliteIndexActive, isTrue);
          capture = CaptureProvider(
              walService: service,
              connectivity: CaptureConnectivityBoundary(
                  initiallyConnected: false, changes: const Stream.empty(), isConnected: () => false));
          sync = SyncProvider(walService: service, uploadGate: gate, startBackgroundSync: false);
          await sync.initialized;
          view = LocalRecordingsProvider(ledger: phone, initialize: false);
          await File('${directory.path}/$name').writeAsBytes(bytes, flush: true);
          expect(phone.nativeWalForFileName(name), isNull);
          expect(await phone.getAllWals(), isEmpty);
        });
        addTearDown(() async {
          capture.dispose();
          sync.dispose();
          view.dispose();
          firebase.auth.dispose();
          (await phone.indexWorkerForTesting)?.close();
          WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
          await WalFileManager.resetIndexStoreForTesting();
          walSqliteStoreOverride = sqliteOverride;
          await documents.delete(recursive: true);
          resetAccountNavigator();
        });
        Future<void> signInAndProcess(String uid) async {
          firebase.signIn(uid);
          await configureNativeRecordingDirectory();
          if (defaultTargetPlatform == TargetPlatform.iOS) {
            visibility.onLifecycle(AppLifecycleState.paused);
            await view.refresh();
            expect(await phone.getAllWals(), isEmpty, reason: 'locked refresh must defer native intake');
            visibility.onLifecycle(AppLifecycleState.resumed);
          }
          await view.refresh();
          await sync.refreshWals();
          final rows = await phone.getAllWals();
          if (uid == 'alice') {
            expect(rows, hasLength(1));
            expect(rows.single.ownerUid, uid);
            expect(rows.single.onDeviceOnly, overflow);
            final path = await Wal.getFilePath(rows.single.filePath);
            expect(listEquals(await File(path!).readAsBytes(), bytes), isTrue);
            expect(sync.allWals.single.ownerUid, uid);
          } else {
            expect(rows, isEmpty);
            expect(sync.allWals, isEmpty);
            expect(view.recordings, isEmpty);
            await view.refreshExportAvailability();
            expect(view.hasOwnerUnknownAudio, isFalse);
          }
          await phone.syncAll();
          if (overflow || uid == 'bob') await _decode(phone, decoded);
          if (uid == 'bob') expect(await phone.getAllWals(), isEmpty);
          expect(uploaded, uid == 'alice' && !overflow ? ['alice'] : isEmpty);
          expect(decoded, uid == 'alice' && overflow ? ['alice'] : isEmpty);
        }

        await _signOut(tester, firebase, capture, sync, view, phone);
        if (switchAccounts) {
          await tester.runAsync(() => signInAndProcess('bob').timeout(const Duration(seconds: 15)));
          await _signOut(tester, firebase, capture, sync, view, phone);
        }
        await tester.runAsync(() => signInAndProcess('alice').timeout(const Duration(seconds: 15)));
        expect(firebase.signedOut, switchAccounts ? ['alice', 'bob'] : ['alice']);
      }, variant: platforms, timeout: const Timeout(Duration(seconds: 45)));
    }
  }
}
