// Reliability experiment `summary_as_written`: an End the server stored before its conversation
// existed names no conversation, so the waiting requests of `fast_end_feedback` never started for it.
// The app now looks for the conversation that carries the End's time and starts them.
import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/conversations_v3.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/coordinators/provider_capture_external_actions.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/stored_end_summary_seek.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/capture/optimistic_processing.dart';
import 'package:omi/utils/reliability_experiments.dart';

final endAt = DateTime.utc(2026, 12, 2, 18, 52, 45, 447);
final otherEnd = DateTime.utc(2026, 12, 2, 18, 40, 0, 120);

/// A row as the list read serves it; [closedBy] is the End that closed it (the server keeps microseconds).
ServerConversation row(String id, {DateTime? closedBy, String tile = 'writing'}) => ServerConversation.fromJson({
      'id': id,
      'created_at': '2026-12-02T18:52:26.850000Z',
      'started_at': '2026-12-02T18:52:26.850000Z',
      'finished_at': '2026-12-02T18:52:40.340000Z',
      'source': 'omi',
      'status': tile == 'live' ? 'in_progress' : (tile == 'done' ? 'completed' : 'processing'),
      'kind': 'conversation',
      'tile_state': tile,
      'manual_end': true,
      if (closedBy != null) 'v3_manual_cut_at': '${closedBy.toIso8601String().replaceFirst('Z', '')}000Z',
      'structured': {'title': '', 'overview': '', 'emoji': '💬'},
    });

class Fixture {
  Fixture({bool waits = true}) {
    v3 = ConversationsV3Provider(
      uid: () => 'owner',
      cached: 'owner:1',
      fetchLive: () async =>
          ApiSuccess(ConversationsLiveRead.fromGeneratedWireJson({'v3': true, 'conversation': null})),
      summaryWaitEnabled: () => waits,
      summaryWait: (id, {untilOutline = false}) {
        asked.add((id, untilOutline));
        // Held open: the test only counts what was asked.
        return Future<({ConversationByIdResult result, bool settled})>.delayed(const Duration(hours: 1), () {
          return (result: (item: null, ok: false, inaccessible: false), settled: false);
        });
      },
    );
  }

  late final ConversationsV3Provider v3;
  final rows = <ServerConversation>[];
  final asked = <(String, bool)>[];
  int reads = 0;

  /// What each list re-read brings, in order; the last entry repeats.
  List<List<ServerConversation>> arriving = const [[]];

  Future<void> readRecent() async {
    final index = reads < arriving.length ? reads : arriving.length - 1;
    reads++;
    rows.addAll(arriving[index]);
  }

  /// The End as the phone-file route settles it: accepted, stored, no conversation named.
  ServerConversation storedEnd() {
    final placeholder = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'listening-recording');
    v3.startManualFinish(placeholder, 'listening-recording', captureId: 'capture-1');
    expect(v3.settleManualFinish(placeholder, null, alreadyClosed: true, endStoredAt: endAt), isTrue);
    return placeholder;
  }

  bool seek() => v3.seekConversationOfStoredEnd(endAt, rows: () => rows, readRecent: readRecent);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  tearDown(() => ReliabilityExperiments.overrideForTesting(null));

  test('off: no seek, no read, no waiting request', () {
    fakeAsync((async) {
      ReliabilityExperiments.overrideForTesting(const {});
      final f = Fixture()..storedEnd();
      f.arriving = [
        [row('mine', closedBy: endAt)]
      ];
      expect(f.seek(), isFalse);
      async.elapse(const Duration(minutes: 3));
      expect(f.reads, 0);
      expect(f.asked, isEmpty);
      expect(f.v3.seekingStoredEnd, isFalse);
      f.v3.dispose();
    });
  });

  test('without the waiting requests there is nothing to start, so nothing is read', () {
    fakeAsync((async) {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final f = Fixture(waits: false)..storedEnd();
      expect(f.seek(), isFalse);
      async.elapse(const Duration(seconds: 10));
      expect(f.reads, 0);
      f.v3.dispose();
    });
  });

  test('overlapping Ends keep separate waits and a cached match starts immediately', () {
    fakeAsync((async) {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final f = Fixture()..storedEnd();
      expect(f.seek(), isTrue);
      f.rows.add(row('other', closedBy: otherEnd));
      expect(f.v3.seekConversationOfStoredEnd(otherEnd, rows: () => f.rows, readRecent: f.readRecent), isTrue);
      async.flushMicrotasks();
      expect(f.asked, [('other', true)]);
      f.rows.add(row('mine', closedBy: endAt));
      async.elapse(const Duration(milliseconds: 1500));
      expect(f.asked, [('other', true), ('mine', true)]);
      expect(f.reads, 0);
      f.v3.dispose();
    });
  });

  test('one bounded re-read 1.5 s after the answer finds the conversation and starts its waits', () {
    fakeAsync((async) {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final f = Fixture()..storedEnd();
      f.arriving = [
        [row('earlier', closedBy: otherEnd, tile: 'done'), row('mine', closedBy: endAt)]
      ];
      expect(f.seek(), isTrue);
      async.elapse(const Duration(milliseconds: 1400));
      expect(f.reads, 0);
      expect(f.asked, isEmpty);
      async.elapse(const Duration(milliseconds: 200));
      expect(f.reads, 1);
      expect(f.asked, [('mine', true)], reason: 'the outline wait, as for an End that named its conversation');
      async.elapse(const Duration(minutes: 3));
      expect(f.reads, 1, reason: 'found: no further read');
      expect(f.asked.where((ask) => ask.$2), hasLength(1));
      f.v3.dispose();
    });
  });

  test('a row the End\'s own list read already brought costs no read at all', () {
    fakeAsync((async) {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final f = Fixture()..storedEnd();
      expect(f.seek(), isTrue);
      f.rows.add(row('mine', closedBy: endAt));
      async.elapse(const Duration(seconds: 2));
      expect(f.reads, 0);
      expect(f.asked, [('mine', true)]);
      f.v3.dispose();
    });
  });

  test('at most two re-reads; another End\'s conversation and a still-open one are not taken', () {
    fakeAsync((async) {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final f = Fixture()..storedEnd();
      f.arriving = [
        [row('earlier', closedBy: otherEnd), row('silent')],
        [row('mine', closedBy: endAt, tile: 'live')],
      ];
      expect(f.seek(), isTrue);
      async.elapse(const Duration(milliseconds: 1600));
      expect(f.reads, 1);
      async.elapse(const Duration(milliseconds: 2500));
      expect(f.reads, 2);
      async.elapse(const Duration(seconds: 100));
      expect(f.reads, 2);
      expect(f.asked, isEmpty);
      expect(f.v3.seekingStoredEnd, isTrue, reason: 'Home\'s own re-reads can still complete it');
      f.v3.dispose();
    });
  });

  test('Home\'s own row re-read completes the seek without another request', () {
    fakeAsync((async) {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final f = Fixture()..storedEnd();
      expect(f.seek(), isTrue);
      async.elapse(const Duration(seconds: 5));
      expect(f.reads, 2);
      expect(f.asked, isEmpty);
      var homeReads = 0;
      f.v3.watch(
          when: () => true,
          rowsPending: () => true,
          refreshRows: () async {
            homeReads++;
            f.rows.add(row('mine', closedBy: endAt));
          });
      f.v3.tick();
      async.flushMicrotasks();
      expect(homeReads, 1);
      expect(f.reads, 2);
      expect(f.asked, [('mine', true)]);
      f.v3.unwatch();
      f.v3.dispose();
    });
  });

  test('the seek outlives the Processing row: Home may list the conversation first', () {
    fakeAsync((async) {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final f = Fixture();
      final placeholder = f.storedEnd();
      expect(f.seek(), isTrue);
      f.rows.add(row('mine', closedBy: endAt));
      expect(f.v3.finishHasSuccessor(f.rows), isTrue);
      expect(f.v3.acknowledgeManualFinish(placeholder), isTrue);
      async.elapse(const Duration(seconds: 2));
      expect(f.reads, 0);
      expect(f.asked, [('mine', true)]);
      f.v3.dispose();
    });
  });

  test('gives up after two minutes; a later match starts nothing', () {
    fakeAsync((async) {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final f = Fixture()..storedEnd();
      expect(f.seek(), isTrue);
      async.elapse(const Duration(minutes: 2, seconds: 1));
      f.rows.add(row('mine', closedBy: endAt));
      expect(f.v3.seekingStoredEnd, isFalse);
      expect(f.asked, isEmpty);
      f.v3.dispose();
    });
  });

  test('a failed re-read is one lost chance, not the end of the seek', () {
    fakeAsync((async) {
      final found = <String>[];
      final held = <ServerConversation>[];
      var reads = 0;
      final seek = StoredEndSummarySeek(found: found.add);
      seek.start(endAt,
          rows: () => held,
          readRecent: () async {
            reads++;
            if (reads == 1) throw StateError('offline');
            held.add(row('mine', closedBy: endAt));
          });
      async.elapse(const Duration(seconds: 5));
      expect((reads, seek.reads), (2, 2));
      expect(found, ['mine']);
      expect(seek.seeking, isFalse);
    });
  });

  test('the End path starts the seek: its bounded list read brings the row and the waits start', () {
    fakeAsync((async) {
      ReliabilityExperiments.overrideForTesting({'summary_as_written'});
      final f = Fixture();
      var listReads = 0;
      final list = ConversationProvider(
        conversationListFetcher: () async {
          listReads++;
          // The End's own immediate read is too early; the conversation is there a second later.
          return (items: listReads == 1 ? <ServerConversation>[] : [row('mine', closedBy: endAt)], ok: true);
        },
        isSignedIn: () => true,
      );
      final actions = ProviderCaptureExternalActions(
        conversationProvider: list,
        messageProvider: MessageProvider(),
        peopleProvider: PeopleProvider(loadPeople: () async => null),
        usageProvider: UsageProvider(),
        conversationsV3: f.v3,
      );
      final placeholder = OptimisticProcessingPlaceholder.conversation(targetConversationId: 'listening-recording');
      actions.onManualFinishStarted(placeholder, 'listening-recording', captureId: 'capture-1');
      actions.onManualFinishSettled(
          placeholder, InProgressProcessOutcome(absence: ProcessAbsence.notFound, endStoredAt: endAt),
          showFailure: false);
      async.flushMicrotasks();
      expect(listReads, 1, reason: 'the list read every End already makes');
      expect(f.asked, isEmpty);
      async.elapse(const Duration(milliseconds: 1600));
      expect(listReads, 2, reason: 'one more, bounded to the recent rows');
      expect(f.asked, [('mine', true)]);
      async.elapse(const Duration(seconds: 10));
      expect(listReads, 2);
      f.v3.dispose();
      list.dispose();
    });
  });

  test('the End time is matched within 2 ms, as Home matches it', () {
    expect(StoredEndSummarySeek.closedAt(row('c', closedBy: endAt), endAt), isTrue);
    expect(
        StoredEndSummarySeek.closedAt(row('c', closedBy: endAt.add(const Duration(milliseconds: 1))), endAt), isTrue);
    expect(
        StoredEndSummarySeek.closedAt(row('c', closedBy: endAt.add(const Duration(milliseconds: 5))), endAt), isFalse);
    expect(StoredEndSummarySeek.closedAt(row('c'), endAt), isFalse);
  });
}
