// Read and mutate workstream projects for the Tasks screen.
// Bind writes to the active account generation and retain API errors for callers.
import 'dart:convert';

import 'package:uuid/uuid.dart';

import 'package:omi/backend/http/api/task_suggestions.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/env/env.dart';

typedef ProjectDetail = ({EntityRef ref, String status, String? goalId});

/// The index has names only. Resolve status and goal on demand, never fan out
/// a workstream detail read for every project on a list refresh.
class TaskProjectsApi {
  TaskProjectsApi({String? baseUrl, this.send}) : base = baseUrl ?? Env.apiBaseUrl ?? '';
  final String base;
  final ApiSend? send;

  Future<ApiResult<ProjectDetail>> detail(String id, bool Function() current) => _request(id, null, current);

  Future<ApiResult<ProjectDetail>> update(String id, Map<String, String> changes, bool Function() current) =>
      _request(id, changes, current);

  Future<ApiResult<Map<String, String>>> _headers(bool Function() current) async {
    if (!current()) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    final result = await TaskSuggestionsApi(baseUrl: base, send: send).generation();
    if (result case ApiFailure(:final problem)) return ApiFailure(problem);
    if (!current()) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    final generation = (result as ApiSuccess<int>).data;
    return ApiSuccess({'X-Account-Generation': '$generation', 'Idempotency-Key': const Uuid().v4()});
  }

  Future<ApiResult<ProjectDetail>> _request(String id, Map<String, String>? changes, bool Function() current) async {
    final headers = changes == null ? const ApiSuccess(<String, String>{}) : await _headers(current);
    if (headers case ApiFailure(:final problem)) return ApiFailure(problem);
    final result = await executeApi<ProjectDetail>(
        send: send,
        canSend: current,
        request: ApiRequest(
            url: '${base}v1/workstreams/${Uri.encodeComponent(id)}',
            method: changes == null ? 'GET' : 'PATCH',
            headers: (headers as ApiSuccess<Map<String, String>>).data,
            body: changes == null ? '' : jsonEncode(changes)),
        decode: (body) {
          final data = jsonDecode(body) as Map<String, dynamic>;
          final row = changes == null ? data['workstream'] as Map<String, dynamic> : data;
          if (row['workstream_id'] != id) throw const FormatException('Unexpected project');
          return (
            ref: EntityRef(entityId: id, type: EntityType.project, name: row['title'] as String),
            status: row['status'] as String,
            goalId: row['goal_id'] as String?
          );
        });
    return current() ? result : const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
  }

  Future<ApiResult<String>> create(String taskId, String title, bool Function() current) async {
    final headers = await _headers(current);
    if (headers case ApiFailure(:final problem)) return ApiFailure(problem);
    final result = await executeApi<String>(
        send: send,
        canSend: current,
        request: ApiRequest(
            url: '${base}v1/work-intents',
            method: 'POST',
            headers: (headers as ApiSuccess<Map<String, String>>).data,
            body: jsonEncode({'origin': 'task', 'task_id': taskId, 'title': title})),
        decode: (body) {
          final row = jsonDecode(body) as Map<String, dynamic>;
          if (row['task_id'] != taskId) throw const FormatException('Unexpected task');
          return row['workstream_id'] as String;
        });
    return current() ? result : const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
  }
}

// Avoid fetching the project list for routine task creation. Natural references
// need a multi-word name at the end, where a project is the stated target.
final _projectTarget = RegExp(r'\bfor\s+\S+\s+\S+', caseSensitive: false);
bool hasProjectHint(String text) => text.startsWith('[') || text.contains(': ') || _projectTarget.hasMatch(text);

/// Require a unique explicit prefix or exact, multi-word project target.
/// Runs only on create. Existing tasks, including manual clears, are never reclassified.
EntityRef? matchingProject(String description, Iterable<EntityRef> projects) {
  final text = description.trim().toLowerCase();
  final matches = projects.where((project) {
    final name = project.name.trim().toLowerCase();
    if (name.isEmpty) return false;
    if (text.startsWith('[$name] ') || text.startsWith('$name: ')) return true;
    return name.contains(' ') && text.endsWith(' for $name');
  });
  return matches.length == 1 ? matches.single : null;
}
