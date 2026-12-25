import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:geolocator/geolocator.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/capture/capture_composition.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/capture_session_owner.dart';
import 'package:omi/services/capture/conversation_location_capture.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/capture/recording_lifecycle_telemetry.dart';
import 'package:omi/services/notifications/notification_interface.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

import '../../support/capture/virtual_capture_time.dart';

class _MutePrefs implements SharedPreferencesUtil {
  @override
  bool get deviceMuted => true;
  // No Finish was left waiting by an earlier run; every other read is still unexpected.
  @override
  String getString(String key, {String defaultValue = ''}) =>
      key == 'pendingFinishConversationId' ? defaultValue : throw StateError('Unexpected preferences read: $key');
  @override
  dynamic noSuchMethod(Invocation i) => throw StateError('Unexpected preferences read: ${i.memberName}');
}

class _BatchPrefs extends _MutePrefs {
  bool muted = true;
  @override
  bool get batchMuted => muted;
}

class _InertWal implements IWalService {
  @override
  dynamic noSuchMethod(Invocation i) => throw StateError('Construction must not start WAL: ${i.memberName}');
}

class _Notifications implements NotificationInterface {
  final shown = <(String, String)>[];
  @override
  Future<bool> createNotification({
    String title = '',
    String body = '',
    int notificationId = 1,
    Map<String, String?>? payload,
  }) async {
    shown.add((title, body));
    return true;
  }

  @override
  dynamic noSuchMethod(Invocation i) => throw StateError('Unexpected notification call: ${i.memberName}');
}

CaptureDependencies _deps({
  SharedPreferencesUtil? preferences,
  CaptureConnectivityBoundary? connectivity,
  CaptureScheduling? scheduling,
  Future<bool> Function(String, List<String>)? excludeSpeaker,
}) {
  final clock = VirtualClock(DateTime.utc(2026));
  return CaptureDependencies(
    ensureDeviceConnection: (_) async => null,
    wal: _InertWal(),
    auth: CaptureAuthBoundary(isSignedIn: () => true, refreshIdToken: () async => null),
    connectivity: connectivity ??
        CaptureConnectivityBoundary(initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
    now: clock.now,
    scheduling: scheduling ?? ManualScheduler(clock: clock),
    preferences: preferences ?? _MutePrefs(),
    ble: _NoopBle(),
    openSocket: ({
      required codec,
      required sampleRate,
      required language,
      required force,
      source,
      clientConversationId,
      customSttConfig,
    }) async =>
        null,
    owner: CaptureSessionOwner(
      coordinator: RecordingTransferCoordinator(
        reconcile: () async {},
        discover: () async {},
        refreshPending: () async {},
        drain: () async => const RecordingTransferDrainResult.skipped(),
        autoUploadEnabled: () => false,
      ),
      startForeground: () async {},
      stopForeground: () async {},
    ),
    location: ConversationLocationCapture(
      isLocationServiceEnabled: () async => false,
      checkPermission: () async => LocationPermission.denied,
      requestPermission: () async => LocationPermission.denied,
      upload: (_) async => false,
      now: clock.now,
    ),
    localSegments: LocalSegmentStore.disabled(),
    codec: (_) async => BleAudioCodec.pcm16,
    refreshConversation: () async {},
    telemetry: RecordingLifecycleTelemetry(emitter: (_, __) {}, idFactory: () => 'synthetic', clock: clock.now),
    excludeSpeaker: excludeSpeaker ?? (_, __) async => false,
  );
}

class _NoopBle implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}
  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('composeCaptureProvider routes wal/auth/clock/scheduling/connectivity/prefs/ble/socket', () {
    final source = File('lib/services/capture/capture_composition.dart').readAsStringSync();
    final start = source.indexOf('CaptureProvider composeCaptureProvider');
    final end = source.indexOf('CaptureProvider composeProductionCaptureProvider');
    final body = source.substring(start, end);
    expect(body, contains('walService: dependencies.wal'));
    expect(body, contains('authBoundary: dependencies.auth'));
    expect(body, contains('now: dependencies.now'));
    expect(body, contains('scheduling: dependencies.scheduling'));
    expect(body, contains('connectivity: dependencies.connectivity'));
    expect(body, contains('preferences: dependencies.preferences'));
    expect(body, contains('bleListeners: dependencies.ble'));
    expect(body, contains('openConversationSocket'));
    expect(body, contains('openConversationSocket ??'));
    expect(body, contains('dependencies.openSocket('));
    expect(body, contains('sessionOwner: dependencies.owner'));
    expect(body, contains('excludeSpeaker: dependencies.excludeSpeaker'));
    final providerSource = File('lib/providers/capture_provider.dart').readAsStringSync();
    expect(providerSource, contains('super.walService'));
    expect(providerSource, contains('super.authBoundary'));
    expect(providerSource, contains('super.now'));
    expect(providerSource, contains('super.scheduling'));
    expect(providerSource, contains('super.connectivity'));
    expect(providerSource, contains('super.preferences'));
    expect(providerSource, contains('super.bleListeners'));
    expect(providerSource, contains('super.openSocket'));
    expect(providerSource, contains('super.sessionOwner'));
    expect(providerSource, contains('super.excludeSpeaker'));
  });

  test('composeCaptureProvider uses injected connectivity, not ConnectivityService', () {
    final connectivity = CaptureConnectivityBoundary(
      initiallyConnected: false,
      changes: const Stream.empty(),
      isConnected: () => false,
    );
    final provider = composeCaptureProvider(_deps(connectivity: connectivity));
    expect(provider.runtimeType, CaptureProvider);
    expect(provider.isConnected, isFalse);
    expect(provider.isPaused, isTrue);
    provider.dispose();
  });

  test('composed provider routes not-a-person exclusion through the injected seam', () async {
    final calls = <(String, List<String>)>[];
    var succeeds = false;
    final provider = composeCaptureProvider(_deps(excludeSpeaker: (id, ids) async {
      calls.add((id, ids));
      return succeeds;
    }));
    addTearDown(provider.dispose);
    provider.applyInProgressConversation(
      ServerConversation(
        id: 'c',
        createdAt: DateTime(2026),
        structured: Structured('TV', 'TV'),
        transcriptSegments: [
          TranscriptSegment(
              id: 's1',
              text: 'TV',
              speaker: 'SPEAKER_04',
              isUser: true,
              personId: null,
              start: 0,
              end: 2,
              translations: []),
        ],
      ),
    );
    // A dropped seam would fall through to the global HTTP path, so a failing
    // fake must report failure without clearing the cluster hermetically.
    expect(await provider.assignSpeakerToConversation(4, '', '', ['s1'], notAPerson: true), isFalse);
    expect(provider.segments.single.isUser, isTrue);
    succeeds = true;
    expect(await provider.assignSpeakerToConversation(4, '', '', ['s1'], notAPerson: true), isTrue);
    // Both attempts hit the seam; only the successful one clears the cluster.
    expect(calls.length, 2);
    expect(calls.map((c) => c.$1), everyElement('c'));
    expect(calls.map((c) => c.$2), everyElement(['s1']));
    expect(provider.segments.single.isUser, isFalse);
    expect(provider.segments.single.personId, isNull);
  });

  test('injected preferences remain authoritative after construction', () {
    final prefs = _BatchPrefs();
    final provider = composeCaptureProvider(_deps(preferences: prefs));
    expect(provider.offlineMuted, isTrue);
    prefs.muted = false;
    expect(provider.offlineMuted, isFalse);
    provider.dispose();
  });

  test('composeProductionCaptureProvider cannot construct production health-URL connectivity', () {
    expect(
      () => composeProductionCaptureProvider(),
      throwsA(isA<UnsupportedError>().having((e) => e.toString(), 'message', contains('FLUTTER_TEST'))),
    );
    final source = File('lib/services/capture/capture_composition.dart').readAsStringSync();
    final start = source.indexOf('CaptureProvider composeProductionCaptureProvider');
    final body = source.substring(start);
    expect(body, isNot(contains('ConnectivityService')));
    expect(body, isNot(contains('CaptureConnectivityBoundary.production')));
    expect(body, isNot(contains('https://api.omi.me/v1/health')));
    final refuse = body.indexOf("throw UnsupportedError('composeProductionCaptureProvider refuses FLUTTER_TEST')");
    expect(refuse, greaterThan(0));
    final after = body.substring(refuse);
    expect(after, contains('sessionOwner:'));
    expect(after, contains('CaptureSessionOwner('));
    expect(after, contains('RecordingTransferCoordinator.instance'));
    expect(after, contains('ForegroundUtil.lazyAndroidLocationEnabled'));
    expect(after, contains('ForegroundUtil.startForegroundTask'));
    expect(after, contains('ForegroundUtil.startMicrophoneTask'));
    expect(after, contains('ForegroundUtil.stopForegroundTask'));
    expect(after, contains('Platform.isAndroid'));
  });

  testWidgets('a pendant that stayed paused is told by notification, only with the app in the background',
      (tester) async {
    await tester.pumpWidget(MaterialApp(
      navigatorKey: globalNavigatorKey,
      locale: const Locale('de'),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: const SizedBox(),
    ));
    final notifications = _Notifications();
    void move(List<AppLifecycleState> states) => states.forEach(tester.binding.handleAppLifecycleStateChanged);
    move([AppLifecycleState.resumed]);
    tellPendantStillPaused(notifications);
    expect(notifications.shown, isEmpty);
    move([AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]);
    tellPendantStillPaused(notifications);
    move([AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]);
    expect(notifications.shown, [('Anhänger', 'Pausiert – Audio wird nicht aufgenommen')]);
    final source = File('lib/services/capture/capture_composition.dart').readAsStringSync();
    expect(source, contains('provider.onResumeStayedPaused = tellPendantStillPaused;'));
  });

  test('main.dart default capture construction is composeProductionCaptureProvider', () {
    final main = File('lib/main.dart').readAsStringSync();
    expect(RegExp(r'(?<![A-Za-z])CaptureProvider\s*\(').allMatches(main), isEmpty);
    expect(RegExp(r'composeProductionCaptureProvider\s*\(').allMatches(main).length, 2);
  });
}
