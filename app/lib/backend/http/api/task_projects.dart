// Read and mutate workstream projects for the Tasks screen.
// Bind writes to the active account generation and retain API errors for callers.
import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:uuid/uuid.dart';

import 'package:omi/backend/http/api/task_suggestions.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth_service.dart';

typedef ProjectDetail = ({EntityRef ref, String status, String? goalId});

/// The index has names only. Resolve status and goal on demand, never fan out
/// a workstream detail read for every project on a list refresh.
class TaskProjectsApi {
  TaskProjectsApi({String? baseUrl, this.send, this.auth}) : base = baseUrl ?? Env.apiBaseUrl ?? '';
  final String base;
  final ApiSend? send;
  final AuthService? auth;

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
    const expired = ApiFailure<String>(ApiProblem(ApiProblemKind.authTerminal));
    if (!current()) return expired;
    final service = auth ?? AuthService.instance;
    final session = service.captureSessionSnapshot(expectedUid: SharedPreferencesUtil().uid);
    if (session == null || session.ownerUid.trim().isEmpty) return expired;
    bool active() =>
        current() && service.isSessionSnapshotCurrent(session) && SharedPreferencesUtil().uid == session.ownerUid;
    if (!RegExp(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$').hasMatch(taskId)) {
      return const ApiFailure(ApiProblem(ApiProblemKind.unprocessable));
    }
    final headers = await _headers(active);
    if (headers case ApiFailure(:final problem)) return ApiFailure(problem);
    final writeHeaders = (headers as ApiSuccess<Map<String, String>>).data;
    // backend/database/workstreams.py _stable_id('workstream', uid, generation, 'task', task_id).
    // A new idempotency key still reattaches a previously detached project.
    final parts = [session.ownerUid, writeHeaders['X-Account-Generation']!, 'task', taskId];
    final digest = sha256.convert(utf8.encode(parts.join('\x1f'))).toString();
    final id = 'workstream_${digest.substring(0, 32)}';
    final existing = await executeApi<bool>(
      send: send,
      canSend: active,
      request: ApiRequest(url: '${base}v1/workstreams/$id', method: 'GET'),
      decode: (body) {
        // A lost POST response can be recovered without writing only if the
        // exact open project still contains this task.
        final data = jsonDecode(body);
        if (data
            case {
              'workstream': {'workstream_id': final projectId, 'title': final name, 'status': 'open'},
              'tasks': final List tasks
            }) {
          return projectId == id &&
              name == title &&
              tasks.any((t) => t is Map && t['id'] == taskId && t['workstream_id'] == id);
        }
        return false;
      },
    );
    if (!active()) return expired;
    if (existing case ApiSuccess(:final data)) {
      return data ? ApiSuccess(id) : const ApiFailure(ApiProblem(ApiProblemKind.rejected));
    }
    final problem = (existing as ApiFailure<bool>).problem;
    if (problem.kind != ApiProblemKind.notFound || problem.detail != 'workflow_resource_not_found') {
      return ApiFailure(problem);
    }
    final result = await executeApi<String>(
        send: send,
        canSend: active,
        request: ApiRequest(
            url: '${base}v1/work-intents',
            method: 'POST',
            headers: writeHeaders,
            body: jsonEncode({'origin': 'task', 'task_id': taskId, 'title': title})),
        decode: (body) {
          final row = jsonDecode(body);
          if (row is! Map || row['task_id'] != taskId || row['workstream_id'] != id) {
            throw const FormatException('Unexpected project receipt');
          }
          return id;
        });
    return active() ? result : expired;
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
