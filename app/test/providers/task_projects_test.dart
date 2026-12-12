import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api/task_projects.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/pages/action_items/task_categorization.dart';
import '../../integration_test/support/task_delivery_fixture.dart';

void main() {
  const ref = EntityRef(entityId: 'p', type: EntityType.project, name: 'Orchid');
  test('only unique explicit project prefixes match', () {
    expect(matchingProject('ORCHID: prepare notes', [ref]), ref);
    expect(matchingProject('[Orchid] prepare notes', [ref]), ref);
    expect(matchingProject('Order an orchid', [ref]), isNull);
    expect(matchingProject('Orchid: prepare notes', [ref, ref]), isNull);
    expect(matchingProject('Orchids: prepare notes', [ref]), isNull);
  });
  test('a natural project target must be exact and unambiguous', () {
    const launch = EntityRef(entityId: 'p2', type: EntityType.project, name: 'Orchid Launch');
    const text = 'Prepare notes for Orchid Launch';
    expect(hasProjectHint(text), isTrue);
    expect(matchingProject(text, [ref, launch]), launch);
    expect(matchingProject('Buy flowers for Orchid', [ref]), isNull);
    expect(matchingProject('Agenda for Orchid Launch next year', [launch]), isNull);
    expect(matchingProject(text, [launch, launch]), isNull);
    expect(matchingProject('[Orchid] Prepare notes for Orchid Launch', [ref, launch]), isNull);
  });
  test('actual due filters ignore undated aging and completion', () {
    final now = DateTime(2026, 12, 11);
    final task =
        ActionItemWithMetadata(id: 'a', description: 'Fixture', completed: true, createdAt: DateTime(2026, 11));
    expect(matchesDueFilter(task, TaskCategory.noDeadline, now: now), isTrue);
    expect(matchesDueFilter(task, TaskCategory.overdue, now: now), isFalse);
    expect(matchesDueFilter(task.copyWith(dueAt: DateTime(2026, 12, 10)), TaskCategory.overdue, now: now), isTrue);
    expect(matchesDueFilter(task.copyWith(dueAt: DateTime(2026, 12, 12)), TaskCategory.tomorrow, now: now), isTrue);
  });
  test('workstream writes use live generation, distinct keys and task anchor', () async {
    final f = TaskDeliveryFixture();
    final keys = <String>{};
    var active = true;
    final api = TaskProjectsApi(
        baseUrl: 'http://fixture.invalid/',
        send: (request) async {
          if (request.url.endsWith('/control')) return f.send(request);
          expect(request.headers['X-Account-Generation'], '7');
          expect(keys.add(request.headers['Idempotency-Key']!), isTrue);
          final body = jsonDecode(request.body);
          if (request.method == 'POST') {
            expect(body, {'origin': 'task', 'task_id': 'a', 'title': 'Orchid'});
            return f.response({'task_id': 'a', 'workstream_id': 'p'});
          }
          expect(request.method, 'PATCH');
          return f
              .response({'workstream_id': 'p', 'title': body['title'] ?? 'Orchid', 'status': body['status'] ?? 'open'});
        });
    expect((await api.create('a', 'Orchid', () => active) as ApiSuccess<String>).data, 'p');
    expect((await api.update('p', {'title': 'New'}, () => active) as ApiSuccess<ProjectDetail>).data.ref.name, 'New');
    for (final status in ['archived', 'open']) {
      expect(
          (await api.update('p', {'status': status}, () => active) as ApiSuccess<ProjectDetail>).data.status, status);
    }
    active = false;
    expect(await api.update('p', {'title': 'Late'}, () => active), isA<ApiFailure<ProjectDetail>>());
    expect(keys, hasLength(4));
  });
}
