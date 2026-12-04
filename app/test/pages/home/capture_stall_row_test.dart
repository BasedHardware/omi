// SCA-6567: Home's capture-stall row and its place in the prompt slot.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/home/widgets/capture_stall_row.dart';
import 'package:omi/services/capture/capture_stall_notice.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/ui/ui.dart';

const _phone = CaptureStallNotice(
  condition: CaptureStallCondition.phoneQueueNotUploading,
  pendingAudio: Duration(minutes: 12, seconds: 40),
  stalledFor: Duration(hours: 6, minutes: 20),
);

const _device = CaptureStallNotice(
  condition: CaptureStallCondition.audioStuckOnDevice,
  pendingAudio: Duration(minutes: 35),
  stalledFor: Duration(hours: 7),
);

/// A monitor whose retry path records its calls instead of touching BLE or the transfer queue.
class _SpyMonitor extends CaptureWedgeMonitor {
  _SpyMonitor()
      : super(
          featureGate: () async => true,
          track: (_, __) {},
          bleRetry: (_) async {},
          appBuild: () => 'test',
          platform: () => 'ios',
        );

  final calls = <String>[];

  @override
  void onRecoveryActioned({required String surface}) => calls.add('actioned:$surface');

  @override
  void retryVisibleEpisode() => calls.add('retry');
}

Widget _app(Widget child) => MaterialApp(
      theme: buildOmiTheme(brightness: Brightness.dark),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: CustomScrollView(slivers: [SliverToBoxAdapter(child: child)])),
    );

void main() {
  setUp(() => OmiColors.active = OmiColors.forBrightness(Brightness.dark));

  testWidgets('phone queue: title, minutes and hours, and Fix opens the phone queue', (tester) async {
    final opened = <BuildContext>[];
    var retried = 0;
    await tester.pumpWidget(_app(CaptureStallRow(
      notice: _phone,
      openPhoneQueue: opened.add,
      retryTransfer: () => retried++,
    )));

    expect(find.text("Recordings aren't uploading"), findsOneWidget);
    expect(find.text("12 min are waiting on your phone and haven't moved for 6 h."), findsOneWidget);
    expect(find.text('Retry'), findsNothing);
    await tester.tap(find.byKey(const ValueKey('capture_stall_fix')));
    await tester.pump();
    expect(opened, hasLength(1));
    expect(retried, 0);
    expect(tester.takeException(), isNull);
  });

  testWidgets('audio on the Omi: title, minutes and hours, and Retry runs the transfer retry', (tester) async {
    final opened = <BuildContext>[];
    var retried = 0;
    await tester.pumpWidget(_app(CaptureStallRow(
      notice: _device,
      openPhoneQueue: opened.add,
      retryTransfer: () => retried++,
    )));

    expect(find.text('Audio is stuck on your Omi'), findsOneWidget);
    expect(find.text("35 min haven't come off your Omi for 7 h."), findsOneWidget);
    expect(find.text('Fix'), findsNothing);
    await tester.tap(find.byKey(const ValueKey('capture_stall_retry')));
    await tester.pump();
    expect(retried, 1);
    expect(opened, isEmpty);
  });

  testWidgets("Retry's default path is the monitor's retry, the live page's tap", (tester) async {
    final monitor = _SpyMonitor();
    addTearDown(monitor.dispose);
    await tester.pumpWidget(_app(CaptureStallRow(notice: _device, monitor: monitor)));

    await tester.tap(find.byKey(const ValueKey('capture_stall_retry')));
    await tester.pump();
    expect(monitor.calls, ['actioned:$captureStallRowSurface', 'retry']);
  });

  testWidgets('large text stacks the action under the message without overflow', (tester) async {
    await tester.pumpWidget(MediaQuery(
      data: const MediaQueryData(textScaler: TextScaler.linear(2)),
      child: _app(CaptureStallRow(notice: _phone, openPhoneQueue: (_) {})),
    ));
    expect(tester.takeException(), isNull);
    expect(find.text('Fix'), findsOneWidget);
  });

  group('prompt slot', () {
    late _SpyMonitor monitor;

    setUp(() => monitor = _SpyMonitor());
    tearDown(() => monitor.dispose());

    testWidgets('no row while the monitor has no notice', (tester) async {
      await tester.pumpWidget(_app(HomePromptSlot(captureWedgeMonitor: monitor)));
      await tester.pump();
      expect(find.byType(CaptureStallRow), findsNothing);
    });

    testWidgets('the row comes and goes with the notice', (tester) async {
      await tester.pumpWidget(_app(HomePromptSlot(captureWedgeMonitor: monitor)));
      await tester.pump();

      monitor.debugCaptureStallNotice = _device;
      await tester.pump();
      expect(find.byType(CaptureStallRow), findsOneWidget);
      expect(find.text('Audio is stuck on your Omi'), findsOneWidget);

      monitor.debugCaptureStallNotice = _phone;
      await tester.pump();
      expect(find.text("Recordings aren't uploading"), findsOneWidget);

      monitor.debugCaptureStallNotice = null;
      await tester.pump();
      expect(find.byType(CaptureStallRow), findsNothing);
    });

    testWidgets('a notice present at mount shows at once', (tester) async {
      monitor.debugCaptureStallNotice = _phone;
      await tester.pumpWidget(_app(HomePromptSlot(captureWedgeMonitor: monitor)));
      expect(find.byType(CaptureStallRow), findsOneWidget);
    });
  });
}
