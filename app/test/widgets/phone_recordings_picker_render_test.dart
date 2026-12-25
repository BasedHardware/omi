import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:intl/intl.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/conversations/widgets/phone_recordings_picker.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart' show PhoneRecordingReview;
import 'package:omi/services/wals/wal.dart';

import '../helpers/render_shells.dart';

/// On-device recordings picker on an iPhone-sized screen: a backlog over several days, phone and
/// pendant audio, nothing picked until the user taps. `--dart-define=OMI_RENDER_OUTPUT=<dir>` writes
/// the PR evidence PNGs.
class _Sync extends ChangeNotifier implements SyncProvider {
  _Sync(this.candidates);

  final List<Wal> candidates;
  final reviewed = <List<Wal>>[];

  @override
  List<Wal> get phoneReviewCandidates => candidates;
  @override
  PhoneRecordingReview? reviewPhoneRecordings(Iterable<Wal> selected) {
    reviewed.add(selected.toList());
    return null;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  setUpAll(loadFonts);

  testWidgets('a backlog is browsed by day, searched, and picked one recording at a time', (tester) async {
    // The picker reads the clock for "Today", "Yesterday", the year and capture plausibility: pin it
    // so the fixture and the screen agree whenever CI runs. Search also matches clock times, so the
    // searched day token stays distinct from every other clip's time.
    final anchor = DateTime(2026, 12, 15);
    await withClock(Clock.fixed(DateTime(anchor.year, anchor.month, anchor.day, 17)), () async {
      var n = 0;
      Wal clip(DateTime start, int seconds, {bool fromOmi = false}) => Wal(
            timerStart: start.millisecondsSinceEpoch ~/ 1000,
            codec: BleAudioCodec.opus,
            seconds: seconds,
            status: WalStatus.miss,
            storage: WalStorage.disk,
            device: fromOmi ? 'pendant' : 'phone',
            filePath: 'clip-${n++}.bin',
            onDeviceOnly: true,
            capturedOnDeviceOnly: true,
            originalStorage: fromOmi ? WalStorage.flashPage : null,
          );
      DateTime at(int daysAgo, int hour, int minute) =>
          DateTime(anchor.year, anchor.month, anchor.day - daysAgo, hour, minute);
      final meeting = clip(at(1, 15, 45), 4 * 60);
      final sync = _Sync([
        clip(at(0, 8, 10), 75),
        meeting,
        clip(at(1, 9, 2), 12 * 60, fromOmi: true),
        clip(at(3, 18, 30), 26 * 60),
        clip(at(3, 12, 5), 3 * 60, fromOmi: true),
      ]);
      await pumpRenderApp(tester, PhoneRecordingsPicker(sync: sync));
      expect(find.text('On-device recordings'), findsOneWidget);
      expect(find.text('Send to cloud'), findsOneWidget, reason: 'nothing is picked for the user');
      expect(find.textContaining('From Omi'), findsWidgets);
      expect(find.textContaining('26m'), findsOneWidget);
      await captureRenderFrame(tester, '001-mobile-ios-on-device-recordings-picker');

      final day = DateFormat.MMMd('en').format(at(1, 15, 45));
      await tester.enterText(find.byType(TextField), day);
      await settleRenderFrames(tester);
      expect(find.byKey(ValueKey('phone_recording_${meeting.id}')), findsOneWidget);
      expect(find.textContaining('26m'), findsNothing, reason: 'other days are filtered out');
      await tester.tap(find.byKey(ValueKey('phone_recording_${meeting.id}')));
      await settleRenderFrames(tester);
      expect(find.text('1 recording selected'), findsOneWidget);
      expect(find.text('Send 4m to Cloud'), findsOneWidget);
      FocusManager.instance.primaryFocus?.unfocus();
      await settleRenderFrames(tester);
      await captureRenderFrame(tester, '002-mobile-ios-on-device-recordings-search-pick');
    });
  });
}
