import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/services/capture/home_row_telemetry.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

void main() {
  late int nowMs;
  late HomeRowClockStartedSurface state;
  late bool held;
  late int epoch;
  late List<RegisteredEvent> events;
  late HomeRowTelemetry telemetry;
  final audioAt = DateTime.utc(2026, 12, 1, 8);
  const window = (recordingId: 'capture', windowRevision: 1);

  ServerConversation row(String id, String recording, {DateTime? finishedAt}) => ServerConversation(
        id: id,
        createdAt: audioAt,
        startedAt: audioAt.subtract(const Duration(seconds: 1)),
        finishedAt: finishedAt,
        structured: Structured('', ''),
        v3: ConversationV3Fields(recordingIds: [recording]),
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

  test('drops pending clocks across an identity change', () {
    telemetry.speech(window, audioAt);
    telemetry.endTap(window, conversationId: 'conversation');
    epoch++;
    telemetry.rowRendered(row('conversation', 'capture'), completed: true, renderedAtMs: 2000);
    expect(events.map((event) => event.wireName), ['home_row_clock_started', 'home_row_clock_started']);
  });
}
