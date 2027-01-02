import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/providers/action_items_provider.dart';

import '../helpers/fake_time.dart';

/// What the person does to a task while a list read is in flight, or while the server is away, stays.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  final due = DateTime(2030, 1, 2);
  late Map<String, ActionItemWithMetadata> server;
  late List<Completer<void>> gates;
  late bool hold;
  late bool batchSucceeds;
  late List<List<Map<String, dynamic>>> batches;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    server = {
      for (final id in ['a', 'b']) id: ActionItemWithMetadata(id: id, description: id, completed: false)
    };
    gates = [];
    hold = false;
    batchSucceeds = true;
    batches = [];
  });

  ActionItemsProvider provider() {
    final p = ActionItemsProvider(
      getActionItems: ({
        int limit = 100,
        int offset = 0,
        bool? completed,
        String? conversationId,
        DateTime? startDate,
        DateTime? endDate,
        DateTime? dueStartDate,
        DateTime? dueEndDate,
      }) async {
        final rows = server.values.toList();
        if (hold) {
          final gate = Completer<void>();
          gates.add(gate);
          await gate.future;
        }
        return ActionItemsResponse(actionItems: rows, hasMore: false);
      },
      updateActionItemRequest: (id, {description, completed, dueAt}) async =>
          server[id] = server[id]!.copyWith(description: description, completed: completed),
      updateDueDateRequest: (id, {dueAt, clearDueAt = false}) async => server[id] = server[id]!.copyWith(dueAt: dueAt),
      batchUpdateRequest: (items) async {
        batches.add(items);
        return batchSucceeds;
      },
    );
    addTearDown(p.dispose);
    return p;
  }

  ActionItemWithMetadata row(ActionItemsProvider p, String id) => p.actionItems.firstWhere((i) => i.id == id);

  final edits = <String, (Future<bool> Function(ActionItemsProvider), bool Function(ActionItemWithMetadata))>{
    'tick': ((p) => p.updateActionItemState(row(p, 'a'), true), (i) => i.completed),
    'text': ((p) => p.updateActionItemDescription(row(p, 'a'), 'new'), (i) => i.description == 'new'),
    'date': ((p) => p.updateActionItemDueDate(row(p, 'a'), due), (i) => i.dueAt == due),
  };
  edits.forEach((name, edit) {
    test('a $name made during a list read is not undone by it, and the refresh still lands', () async {
      final p = provider();
      await p.ensureLoaded();

      hold = true;
      final refresh = p.fetchActionItems();
      await pumpEventQueue();
      expect(await edit.$1(p), isTrue);
      server['c'] = const ActionItemWithMetadata(id: 'c', description: 'c', completed: false);
      hold = false;
      gates.single.complete();
      await refresh;

      expect(edit.$2(row(p, 'a')), isTrue);
      expect(p.actionItems.map((i) => i.id), contains('c'));
    });
  });

  testFakeTime('an order the server did not take survives a refresh and is sent again', () async {
    final p = provider();
    await p.ensureLoaded();
    batchSucceeds = false;
    p.updateItemSortOrder('a', 2000);
    p.updateItemIndentLevel('b', 1);
    await Future<void>.delayed(const Duration(milliseconds: 600));
    expect(batches, hasLength(2));

    batchSucceeds = true;
    await p.fetchActionItems();
    expect(row(p, 'a').sortOrder, 2000);
    expect(row(p, 'b').indentLevel, 1);
    await Future<void>.delayed(const Duration(milliseconds: 10));
    expect(batches.skip(2), [
      [
        {'id': 'a', 'sort_order': 2000}
      ],
      [
        {'id': 'b', 'indent_level': 1}
      ],
    ]);
  });

  testFakeTime('an order saved during a list read is not undone by it', () async {
    final p = provider();
    await p.ensureLoaded();
    hold = true;
    final refresh = p.fetchActionItems();
    await pumpEventQueue();
    p.updateItemSortOrder('a', 2000);
    await Future<void>.delayed(const Duration(milliseconds: 600));
    server['a'] = server['a']!.copyWith(sortOrder: 2000);
    hold = false;
    gates.single.complete();
    await refresh;
    expect(row(p, 'a').sortOrder, 2000);
  });

  testFakeTime('more than 500 moved tasks go in batches the server accepts', () async {
    final p = provider();
    await p.ensureLoaded();
    p.batchUpdateSortOrders({for (var i = 0; i < 501; i++) 'task-$i': i});
    await Future<void>.delayed(const Duration(milliseconds: 600));
    expect(batches.map((b) => b.length), [500, 1]);
  });

  testFakeTime('the order saved by an old version is dropped only once the server has it', () async {
    batchSucceeds = false;
    SharedPreferencesUtil().taskCategoryOrder = {
      'today': ['b', 'a']
    };
    final p = provider();
    await p.ensureLoaded();
    await Future<void>.delayed(const Duration(milliseconds: 600));
    expect(batches, hasLength(1));
    expect(SharedPreferencesUtil().taskCategoryOrder, isNotEmpty);

    batchSucceeds = true;
    await p.fetchActionItems();
    await Future<void>.delayed(const Duration(milliseconds: 10));
    expect(SharedPreferencesUtil().taskCategoryOrder, isEmpty);
  });
}
