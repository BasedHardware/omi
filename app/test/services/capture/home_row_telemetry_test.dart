import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/capture_group.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/services/capture/home_row_telemetry.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/conversations/capture_groups.dart';

void main() {
  late int nowMs;
  late HomeRowClockStartedSurface state;
  late bool held;
  late int epoch;
  late List<RegisteredEvent> events;
  late HomeRowTelemetry telemetry;
  final audioAt = DateTime.utc(2026, 12, 1, 8);
  const window = (recordingId: 'capture', windowRevision: 1);

  ServerConversation row(String id, String recording, {DateTime? finishedAt, CaptureGroup? group}) =>
      ServerConversation(
        id: id,
        createdAt: audioAt,
        startedAt: audioAt.subtract(const Duration(seconds: 1)),
        finishedAt: finishedAt,
        structured: Structured('', ''),
        v3: ConversationV3Fields(recordingIds: [recording]),
        captureGroup: group,
      );

  setUp(() {
    nowMs = 1000;
    state = HomeRowClockStartedSurface.background;
    held = true;
    epoch = 1;
    events = [];
    telemetry = HomeRowTelemetry(
      elapsedMs: () => nowMs,
      appState: () => state,
      holdEnabled: () => held,
      identityEpoch: () => epoch,
      emit: events.add,
    );
    telemetry.batchFrame(window);
  });

  for (final preview in [
    HomeRowClockStartedSurface.foregroundPreviewOn,
    HomeRowClockStartedSurface.foregroundPreviewOff
  ]) {
    test('return to Home then End in ${preview.name} keeps a separate start context for each clock', () {
      telemetry.speech(window, audioAt);
      telemetry.speech(window, audioAt);
      expect(telemetry.observes(row('other-device', 'other-capture'), completed: false), isFalse);
      expect(
        telemetry.observes(row('previous', 'capture', finishedAt: audioAt.subtract(const Duration(milliseconds: 1))),
            completed: true),
        isFalse,
      );

      nowMs = 5000;
      state = preview;
      held = false;
      final matching = row('conversation', 'capture');
      telemetry.rowRendered(matching, completed: false, renderedAtMs: nowMs);
      telemetry.rowRendered(matching, completed: false, renderedAtMs: nowMs);

      nowMs = 6000;
      telemetry.endTap(window);
      telemetry.endTap(window);
      telemetry.bindClose(window, matching.id);
      nowMs = 9000;
      telemetry.rowRendered(row('unrelated', 'capture'), completed: true, renderedAtMs: nowMs);
      telemetry.rowRendered(matching, completed: false, renderedAtMs: nowMs);
      telemetry.rowRendered(matching, completed: true, renderedAtMs: nowMs);
      telemetry.rowRendered(matching, completed: true, renderedAtMs: nowMs);

      expect(events.map((event) => event.wireName),
          ['home_row_clock_started', 'home_row_first_visible', 'home_row_clock_started', 'home_row_completed_visible']);
      expect(events[0].properties['clock'], 'first_visible');
      expect(events[1].properties, containsPair('elapsed_ms', 4000));
      expect(events[1].properties, containsPair('correlation_id', events[0].properties['correlation_id']));
      expect(events[1].properties, containsPair('start_app_state', 'background'));
      expect(events[1].properties, containsPair('hold_arm', 'held'));
      expect(events[2].properties['clock'], 'completed_visible');
      expect(events[3].properties, containsPair('elapsed_ms', 3000));
      expect(events[3].properties, containsPair('correlation_id', events[2].properties['correlation_id']));
      expect(events[3].properties, containsPair('start_app_state', preview.wireName));
      expect(events[3].properties, containsPair('hold_arm', 'unheld'));
    });
  }

  test('records the End denominator even without detected speech or a visible outcome', () {
    telemetry.endTap(window, conversationId: 'conversation');
    final nextWindow = (recordingId: window.recordingId, windowRevision: 2);
    telemetry.batchFrame(nextWindow);
    telemetry.endTap(nextWindow, conversationId: 'conversation');
    telemetry.rowRendered(row('conversation', 'capture'), completed: false, renderedAtMs: 2000);
    expect(events.single.properties['clock'], 'completed_visible');
  });

  test('a desktop-primary Home row completes both clocks for its secondary mobile recording', () {
    const group = CaptureGroup(id: 'event', primaryId: 'desktop', members: [
      CaptureGroupMember(id: 'desktop', source: 'desktop'),
      CaptureGroupMember(id: 'mobile', source: 'omi'),
    ]);
    final mobile = row('mobile', 'capture', group: group);
    final desktop = row('desktop', 'desktop-recording', group: group);
    final shown = CaptureGroupPresentation.collapse([mobile, desktop]).single;
    expect(shown.id, 'desktop');

    telemetry.speech(window, audioAt);
    telemetry.bindClose(window, mobile.id);
    nowMs = 2000;
    telemetry.endTap(window, conversationId: mobile.id);
    expect(telemetry.observes(shown, completed: false), isTrue);
    telemetry.rowRendered(shown, completed: false, renderedAtMs: 2500);
    expect(telemetry.observes(shown, completed: false), isFalse);
    expect(telemetry.observes(shown, completed: true), isTrue);
    telemetry.rowRendered(shown, completed: true, renderedAtMs: 3000);
    telemetry.rowRendered(shown, completed: true, renderedAtMs: 4000);
    expect(telemetry.observes(shown, completed: true), isFalse);
    expect(events.whereType<HomeRowFirstVisible>().single.properties['elapsed_ms'], 1500);
    expect(events.whereType<HomeRowCompletedVisible>().single.properties['elapsed_ms'], 1000);
  });

  test('a resolved exact match cannot mask the next speech window on the same Home row', () {
    final sharedRow = row('conversation', 'capture');
    telemetry.speech(window, audioAt);
    telemetry.bindClose(window, sharedRow.id);
    telemetry.rowRendered(sharedRow, completed: false, renderedAtMs: 1500);

    const next = (recordingId: 'capture', windowRevision: 2);
    nowMs = 2000;
    telemetry.batchFrame(next);
    telemetry.speech(next, audioAt.add(const Duration(seconds: 1)));
    expect(telemetry.observes(sharedRow, completed: false), isTrue);
    telemetry.rowRendered(sharedRow, completed: false, renderedAtMs: 2250);
    expect(telemetry.observes(sharedRow, completed: false), isFalse);
    expect(events.whereType<HomeRowFirstVisible>().map((event) => event.properties['elapsed_ms']), [500, 250]);
  });

  test('a render before Finish confirmation uses the tap time and context', () {
    final report = telemetry.beginEndTap(window, conversationId: 'conversation')!;
    nowMs = 3000;
    held = false;
    state = HomeRowClockStartedSurface.foregroundPreviewOn;
    telemetry.rowRendered(row('conversation', 'capture'), completed: true, renderedAtMs: nowMs);
    expect(events, isEmpty);

    nowMs = 5000;
    report(true);
    report(true);
    expect(events.map((event) => event.wireName), ['home_row_clock_started', 'home_row_completed_visible']);
    expect(events.last.properties, containsPair('elapsed_ms', 2000));
    expect(events.last.properties, containsPair('start_app_state', 'background'));
    expect(events.last.properties, containsPair('hold_arm', 'held'));
  });

  test('a throwing analytics sink cannot escape speech, End or Home render', () {
    final attempted = <String>[];
    final telemetry = HomeRowTelemetry(
      elapsedMs: () => nowMs,
      appState: () => state,
      holdEnabled: () => held,
      identityEpoch: () => epoch,
      emit: (event) {
        attempted.add(event.wireName);
        throw StateError('analytics failed');
      },
    );
    telemetry.batchFrame(window);
    telemetry.speech(window, audioAt);
    telemetry.endTap(window, conversationId: 'conversation');
    final matching = row('conversation', 'capture');
    telemetry.rowRendered(matching, completed: true, renderedAtMs: 2000);
    expect(telemetry.observes(matching, completed: true), isFalse);
    expect(attempted,
        ['home_row_clock_started', 'home_row_clock_started', 'home_row_first_visible', 'home_row_completed_visible']);
  });

  test('drops pending clocks across an identity change', () {
    telemetry.speech(window, audioAt);
    telemetry.endTap(window, conversationId: 'conversation');
    epoch++;
    telemetry.rowRendered(row('conversation', 'capture'), completed: true, renderedAtMs: 2000);
    expect(events.map((event) => event.wireName), ['home_row_clock_started', 'home_row_clock_started']);
  });
}
