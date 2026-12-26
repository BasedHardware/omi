// `Conversation Manual End`: one event per End the app showed feedback for, with whether the server
// accepted it and how long the app waited for that answer. It is the per-person count behind "how many
// conversations do people end themselves" and carries no ids and no content.
import 'package:clock/clock.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/services/capture/optimistic_processing.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

void main() {
  late _RecordingAdapter adapter;

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    adapter = _RecordingAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
  });
  tearDown(AnalyticsManager.resetForTesting);

  Future<List<Map<String, Object>>> sent() async {
    await AnalyticsManager.flushPending(force: true);
    return adapter.events
        .where((e) => e.$1 == 'Conversation Manual End')
        .map((e) => Map<String, Object>.fromEntries(
              e.$2.entries.where((p) => !p.key.startsWith('app_') && p.key != 'platform' && p.key != 'trigger'),
            ))
        .toList();
  }

  ConversationsV3Provider provider() => ConversationsV3Provider(uid: () => 'owner', cached: 'owner:1');

  test('an accepted End is recorded once, with the wait for the answer', () async {
    var now = DateTime.utc(2026, 11, 29, 12);
    await withClock(Clock(() => now), () async {
      final v3 = provider();
      final row = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'recording');
      v3.startManualFinish(row, 'recording', captureId: 'capture-1');
      expect(await sent(), isEmpty, reason: 'nothing is known until the server answers');

      now = now.add(const Duration(milliseconds: 1400));
      expect(v3.settleManualFinish(row, null, alreadyClosed: true), isTrue);
      // A second answer for the same End adds nothing.
      v3.settleManualFinish(row, null, alreadyClosed: true);
      expect(await sent(), [
        {'result': 'accepted', 'response_ms': 1400},
      ]);
      v3.dispose();
    });
  });

  test('an End the server did not accept is recorded as such, and the retry is its own End', () async {
    final v3 = provider();
    final row = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'recording');
    v3.startManualFinish(row, 'recording');
    expect(v3.settleManualFinish(row, null), isTrue);
    final retry = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'recording');
    v3.startManualFinish(retry, 'recording');
    expect(v3.settleManualFinish(retry, null, alreadyClosed: true), isTrue);
    final events = await sent();
    expect(events.map((e) => e['result']), ['not_accepted', 'accepted']);
    for (final event in events) {
      expect(event.keys.toSet(), {'result', 'response_ms'});
    }
    v3.dispose();
  });
}

class _RecordingAdapter implements AnalyticsAdapter {
  final events = <(String, Map<String, Object>)>[];
  bool initialized = false;

  @override
  bool get isInitialized => initialized;

  @override
  Future<void> init() async => initialized = true;

  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {}

  @override
  void alias({required String newUserId}) {}

  @override
  void track({required String eventName, Map<String, Object>? properties}) =>
      events.add((eventName, properties ?? const {}));

  @override
  void setInteractionContext({String? screenName, required String target}) {}

  @override
  void registerSuperProperties(Map<String, Object> properties) {}

  @override
  void enable() {}

  @override
  void disable() {}

  @override
  void reset() {}
}
