// Resume on Home's paused row (the paused-pendant experiment), on the whole Home page.
// `--dart-define=OMI_RENDER_OUTPUT=<dir>` writes the page before (control) and after (test).
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/experiments/paused_pendant_reminder.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/enums.dart';

import '../../helpers/render_shells.dart';

class _Ble implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}
  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

class _PhoneSync {
  int getInFlightSeconds() => 0;
  List<dynamic> getSessionUnsyncedWals(int start) => const [];
  List<dynamic> getSessionWals(int start) => const [];
}

class _Syncs {
  final phone = _PhoneSync();
}

class _Wal implements IWalService {
  final _syncs = _Syncs();
  @override
  dynamic getSyncs() => _syncs;
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// A real CaptureProvider with a connected, paused pendant.
class _Capture extends CaptureProvider {
  _Capture()
      : super(
          walService: _Wal(),
          connectivity: CaptureConnectivityBoundary(
              initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
          bleListeners: _Ble(),
          inProgressConversationLoader: () async {},
          localSegmentStore: LocalSegmentStore.disabled(),
        );

  final resumes = <CaptureMuteSource>[];
  bool failResume = false;
  final _omi = BtDevice(id: 'omi', name: 'Omi', type: DeviceType.omi, rssi: -40);

  @override
  String? get liveCaptureSource => 'omi';
  @override
  RecordingState get recordingState => RecordingState.pause;
  @override
  bool get havingRecordingDevice => true;
  @override
  BtDevice? get recordingDevice => _omi;
  @override
  bool get transcriptServiceReady => true;
  @override
  Future<void> resumeCapture({CaptureMuteSource source = CaptureMuteSource.other}) async {
    resumes.add(source);
    if (failResume) throw StateError('no link');
    await SharedPreferencesUtil().setCaptureMuted(false);
    PausedPendantReminder.instance.pauseEnded(onHome: true);
    notifyListeners();
  }
}

void main() {
  setUpAll(loadFonts);

  final resume = find.byKey(const Key('home_live_resume'));
  final row = find.byKey(const Key('home_live_row'));

  Future<_Capture> pump(WidgetTester tester, String arm,
      {Brightness brightness = Brightness.light, double textScale = 1}) async {
    SharedPreferences.setMockInitialValues({'uid': 'owner', 'onboardingCompleted': true});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().setCaptureMuted(true);
    PausedPendantReminder.instance = PausedPendantReminder(
      arm: () => arm,
      notificationsAllowed: () async => true,
      post: (_) async => true,
      withdraw: () {},
      session: () => () => true,
      emit: (_) {},
    );
    addTearDown(PausedPendantReminder.resetForTesting);
    final now = DateTime(2026, 12, 28, 12);
    PausedPendantReminder.instance.check(pausedSince: now.subtract(const Duration(hours: 13)), now: now);
    tester.platformDispatcher.textScaleFactorTestValue = textScale;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    tester.binding.defaultBinaryMessenger
        .setMockMethodCallHandler(SystemChannels.platform, (_) async => null); // haptics
    final capture = _Capture();
    addTearDown(capture.dispose);
    await pumpHomeShell(tester, brightness: brightness, capture: capture);
    return capture;
  }

  testWidgets('the test arm resumes from Home, and the button leaves with the pause', (tester) async {
    final capture = await pump(tester, 'test');
    expect(find.descendant(of: row, matching: find.text('Paused')), findsWidgets);
    expect(find.descendant(of: resume, matching: find.text('Resume')), findsOneWidget);
    expect(capture.resumes, isEmpty);
    await tester.tap(resume);
    await settleRenderFrames(tester);
    expect(capture.resumes, [CaptureMuteSource.homeRow]);
    expect(resume, findsNothing);
  });

  testWidgets('a resume that fails says so and keeps the button', (tester) async {
    final capture = await pump(tester, 'test');
    capture.failResume = true;
    await tester.tap(resume);
    await settleRenderFrames(tester);
    expect(find.text('Try Again'), findsOneWidget);
    expect(resume, findsOneWidget);
    await tester.pump(const Duration(seconds: 10));
  });

  for (final arm in ['control', '']) {
    testWidgets('arm "$arm" keeps today\'s row', (tester) async {
      await pump(tester, arm);
      expect(row, findsOneWidget);
      expect(resume, findsNothing);
    });
  }

  // 3.12 is iOS's largest accessibility text size.
  for (final brightness in Brightness.values) {
    for (final (size, scale) in [('normal', 1.0), ('largest', 3.12)]) {
      for (final (version, arm) in [('before', 'control'), ('after', 'test')]) {
        testWidgets('Home $version, ${brightness.name}, $size text', (tester) async {
          await pump(tester, arm, brightness: brightness, textScale: scale);
          expect(resume, arm == 'test' ? findsOneWidget : findsNothing);
          if (arm == 'test') {
            final button = tester.getRect(resume);
            expect(button.left >= 0 && button.right <= defaultRenderViewport.width, isTrue);
            expect(button.height, greaterThanOrEqualTo(40));
          }
          await captureRenderFrame(tester, 'home-$version-${brightness.name}-$size');
        });
      }
    }
  }
}
