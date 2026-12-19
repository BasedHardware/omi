import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/task_projects.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/action_items_provider.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    SharedPreferences.setMockInitialValues({});
    Env.overrideApiBaseUrl('http://127.0.0.1:18965/');
  });
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

  test('a malformed project payload fails retryably instead of latching the picker spinner', () async {
    // Regression: a decode TypeError escaped getProjectEntities, so _projectLoad kept the
    // failed future, projectsFailed stayed false and every reopen spun forever.
    var calls = 0;
    var valid = false;
    final provider = ActionItemsProvider(
      getActionItems: ({
        int limit = 100,
        int offset = 0,
        bool? completed,
        String? conversationId,
        DateTime? startDate,
        DateTime? endDate,
        DateTime? dueStartDate,
        DateTime? dueEndDate,
      }) async =>
          const ActionItemsResponse(actionItems: []),
      projectsApi: TaskProjectsApi(
        send: (request) async {
          calls++;
          if (!valid) return http.Response('[]', 200);
          return http.Response(
            jsonEncode({
              'entities': [
                {'entity_id': 'p1', 'type': 'project', 'name': 'Spring launch'},
              ],
            }),
            200,
          );
        },
      ),
    );
    addTearDown(provider.dispose);

    await provider.loadProjects();
    expect(provider.projectsFailed, isTrue);
    expect(calls, 1);

    valid = true;
    await provider.loadProjects();
    expect(calls, 2, reason: 'a failed load must release the single-flight slot');
    expect(provider.projectsFailed, isFalse);
    expect(provider.projects['p1']?.name, 'Spring launch');
  });
}
