import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/schema/schema.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/task_batch_saver.dart';

void main() {
  late List<List<Map<String, dynamic>>> sent;
  late List<bool> answers;
  late int lost;
  late TaskBatchSaver saver;

  setUp(() {
    sent = [];
    answers = [];
    lost = 0;
    saver = TaskBatchSaver(
      field: 'sort_order',
      send: (items) async {
        sent.add(items);
        return answers.isEmpty || answers.removeAt(0);
      },
      onSaved: () {},
      onNotSaved: () => lost++,
    );
  });

  test('a refused save is sent again and nothing is reported', () {
    fakeAsync((time) {
      answers = [false, true];
      saver.add({'a': 1000, 'b': 2000});
      time.elapse(const Duration(minutes: 1));
      expect(sent, hasLength(2));
      expect(sent.last, [
        {'id': 'a', 'sort_order': 1000},
        {'id': 'b', 'sort_order': 2000},
      ]);
      expect(lost, 0);
    });
  });

  test('the retry carries the newer value', () {
    fakeAsync((time) {
      answers = [false, true];
      saver.add({'a': 1000});
      time.elapse(const Duration(seconds: 1));
      saver.add({'a': 3000});
      time.elapse(const Duration(minutes: 1));
      expect(sent.last, [
        {'id': 'a', 'sort_order': 3000},
      ]);
    });
  });

  test('after three refusals it says so once, and keeps the change for the next list read', () {
    fakeAsync((time) {
      answers = [false, false, false, false];
      saver.add({'a': 1000});
      time.elapse(const Duration(hours: 1));
      expect(sent, hasLength(3));
      expect(lost, 1);
      expect(saver.unsaved, {'a': 1000});

      saver.retry();
      time.elapse(const Duration(hours: 1));
      expect(sent, hasLength(4));
      expect(lost, 1);

      saver.retry();
      time.elapse(const Duration(hours: 1));
      expect(sent, hasLength(5));
      expect(saver.unsaved, isEmpty);
    });
  });

  test('an older save that fails late does not replace a newer place', () {
    fakeAsync((time) {
      final first = Completer<bool>();
      saver = TaskBatchSaver(
        field: 'sort_order',
        send: (items) {
          sent.add(items);
          return sent.length == 1 ? first.future : Future.value(true);
        },
        onSaved: () {},
        onNotSaved: () => lost++,
      );
      saver.add({'a': 1000});
      time.elapse(const Duration(seconds: 1));
      saver.add({'a': 3000});
      time.elapse(const Duration(seconds: 1));
      expect(sent, hasLength(1), reason: 'one request at a time');
      expect(saver.unsaved, {'a': 3000});
      first.complete(false);
      time.elapse(const Duration(minutes: 1));
      expect(sent.skip(1), [
        [
          {'id': 'a', 'sort_order': 3000}
        ],
      ]);
    });
  });

  test('more tasks than the server takes at once go in several batches', () {
    fakeAsync((time) {
      saver.add({for (var i = 0; i < 1100; i++) 'task-$i': i});
      time.elapse(const Duration(minutes: 1));
      expect(sent.map((batch) => batch.length), [500, 500, 100]);
    });
  });

  test('signing out drops what was waiting', () {
    fakeAsync((time) {
      answers = [false];
      saver.add({'a': 1000});
      time.elapse(const Duration(seconds: 1));
      saver.clear();
      time.elapse(const Duration(hours: 1));
      expect(sent, hasLength(1));
      expect(lost, 0);
    });
  });

  test('a drag whose save fails once still reaches the server', () {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    fakeAsync((time) {
      answers = [false, true];
      final provider = ActionItemsProvider(
        getActionItems: (
                {limit = 0,
                offset = 0,
                completed,
                conversationId,
                startDate,
                endDate,
                dueStartDate,
                dueEndDate}) async =>
            const ActionItemsResponse(actionItems: [], hasMore: false),
        batchUpdateRequest: (items) async {
          sent.add(items);
          return answers.removeAt(0);
        },
      );
      provider.batchUpdateSortOrders({'a': 1000});
      time.elapse(const Duration(minutes: 1));
      expect(sent, hasLength(2));
      provider.dispose();
    });
  });
}
