import 'dart:async';
import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api/task_projects.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/pages/action_items/task_categorization.dart';
import '../../integration_test/support/task_delivery_fixture.dart';
import '../helpers/private_cloud_sync_auth_fixture.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late PrivateCloudSyncAuthFixture auth;
  setUp(() async {
    auth = PrivateCloudSyncAuthFixture();
    SharedPreferences.setMockInitialValues({'uid': 'account-a'});
    await SharedPreferencesUtil.init();
  });

  // Python backend/database/workstreams.py _stable_id('workstream', 'account-a', 7, 'task', 'a').
  const projectId = 'workstream_f2546c69a996548bf3aa5a6bf742b48f';
  const missing = {'detail': 'Workflow resource not found'};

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
        auth: auth.service,
        baseUrl: 'http://fixture.invalid/',
        send: (request) async {
          if (request.url.endsWith('/control')) return f.send(request);
          if (request.method == 'GET') {
            expect(request.url, 'http://fixture.invalid/v1/workstreams/$projectId');
            return f.response(missing, 404);
          }
          expect(request.headers['X-Account-Generation'], '7');
          expect(keys.add(request.headers['Idempotency-Key']!), isTrue);
          final body = jsonDecode(request.body);
          if (request.method == 'POST') {
            expect(body, {'origin': 'task', 'task_id': 'a', 'title': 'Orchid'});
            return f.response({'task_id': 'a', 'workstream_id': projectId});
          }
          expect(request.method, 'PATCH');
          return f
              .response({'workstream_id': 'p', 'title': body['title'] ?? 'Orchid', 'status': body['status'] ?? 'open'});
        });
    expect((await api.create('a', 'Orchid', () => active) as ApiSuccess<String>).data, projectId);
    expect((await api.update('p', {'title': 'New'}, () => active) as ApiSuccess<ProjectDetail>).data.ref.name, 'New');
    for (final status in ['archived', 'open']) {
      expect(
          (await api.update('p', {'status': status}, () => active) as ApiSuccess<ProjectDetail>).data.status, status);
    }
    active = false;
    expect(await api.update('p', {'title': 'Late'}, () => active), isA<ApiFailure<ProjectDetail>>());
    expect(keys, hasLength(4));
  });

  test('Python UTF-8 vector at generation zero and an unexpected receipt', () async {
    const owner = '用户-é';
    const task = 't.A_b:123-9';
    // _stable_id('workstream', '用户-é', 0, 'task', 't.A_b:123-9')
    const id = 'workstream_14ef941fa9576f9045f187aaf7a8debe';
    auth.switchTo(owner);
    SharedPreferencesUtil().uid = owner;
    final f = TaskDeliveryFixture()..generation = 0;
    final calls = <String>[];
    final api = TaskProjectsApi(
        baseUrl: 'http://fixture.invalid/',
        auth: auth.service,
        send: (request) async {
          calls.add(Uri.parse(request.url).path);
          if (request.url.endsWith('/control')) return f.send(request);
          if (request.method == 'GET') return f.response(missing, 404);
          expect(request.headers['X-Account-Generation'], '0');
          return f.response({'task_id': task, 'workstream_id': 'unexpected'});
        });
    expect(await api.create(task, 'Orchid', () => true), isA<ApiFailure<String>>());
    expect(calls, ['/v1/candidates/control', '/v1/workstreams/$id', '/v1/work-intents']);
  });

  test('fresh client refuses detached, renamed or archived anchors and ambiguous reads without writes', () async {
    final f = TaskDeliveryFixture();
    const row = {'workstream_id': projectId, 'title': 'Orchid', 'status': 'open'};
    for (final response in [
      f.response({'workstream': row, 'tasks': []}),
      f.response({
        'workstream': {...row, 'title': 'Renamed'},
        'tasks': []
      }),
      f.response({
        'workstream': {...row, 'status': 'archived'},
        'tasks': [
          {'id': 'a', 'workstream_id': projectId}
        ]
      }),
      f.response({
        'workstream': row,
        'tasks': [
          {'id': 'another', 'workstream_id': projectId}
        ]
      }),
      f.response({}),
      f.response({'detail': 'Not Found'}, 404),
      f.response(missing, 403),
      f.response({}, 503),
    ]) {
      final calls = <String>[];
      final api = TaskProjectsApi(
          baseUrl: 'http://fixture.invalid/',
          auth: auth.service,
          send: (request) async {
            calls.add('${request.method} ${Uri.parse(request.url).path}');
            if (request.url.endsWith('/control')) return f.send(request);
            return response;
          });
      expect(await api.create('a', 'Orchid', () => true), isA<ApiFailure<String>>());
      expect(calls, ['GET /v1/candidates/control', 'GET /v1/workstreams/$projectId']);
    }
  });

  test('lost create response recovers the attached, matching open project without reposting', () async {
    final f = TaskDeliveryFixture();
    var writes = 0;
    final api = TaskProjectsApi(
        baseUrl: 'http://fixture.invalid/',
        auth: auth.service,
        send: (request) async {
          if (request.url.endsWith('/control')) return f.send(request);
          if (request.method == 'POST') {
            writes++;
            throw TimeoutException('response lost');
          }
          if (writes == 0) return f.response(missing, 404);
          return f.response({
            'workstream': {'workstream_id': projectId, 'title': 'Orchid', 'status': 'open'},
            'tasks': [
              {'id': 'a', 'workstream_id': projectId}
            ]
          });
        });
    expect(await api.create('a', 'Orchid', () => true), isA<ApiFailure<String>>());
    expect((await api.create('a', 'Orchid', () => true) as ApiSuccess<String>).data, projectId);
    expect(writes, 1);
  });

  test('invalid task, missing or mismatched owner, and invalid generation never reach the intent', () async {
    final f = TaskDeliveryFixture()..generation = -1;
    final api = TaskProjectsApi(baseUrl: 'http://fixture.invalid/', auth: auth.service, send: f.send);
    expect(await api.create('a', 'Orchid', () => false), isA<ApiFailure<String>>());
    expect(await api.create(' a', 'Orchid', () => true), isA<ApiFailure<String>>());
    auth.switchTo('different');
    expect(await api.create('a', 'Orchid', () => true), isA<ApiFailure<String>>());
    await auth.signOut();
    expect(await api.create('a', 'Orchid', () => true), isA<ApiFailure<String>>());
    expect(f.requests, isEmpty);
    auth.switchTo('account-a');
    expect(await api.create('a', 'Orchid', () => true), isA<ApiFailure<String>>());
    expect(f.requests.single.url, endsWith('/control'));
  });

  test('session change during control or detail invalidates even a same-owner return', () async {
    for (final atControl in [true, false]) {
      final f = TaskDeliveryFixture();
      final calls = <String>[];
      final api = TaskProjectsApi(
          baseUrl: 'http://fixture.invalid/',
          auth: auth.service,
          send: (request) async {
            calls.add(request.method);
            final control = request.url.endsWith('/control');
            if (control == atControl) {
              auth.switchTo('different');
              auth.switchTo('account-a');
            }
            return control ? await f.send(request) : f.response(missing, 404);
          });
      expect(await api.create('a', 'Orchid', () => true), isA<ApiFailure<String>>());
      expect(calls, ['GET', if (!atControl) 'GET']);
    }
  });
}
