import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:uuid/uuid.dart';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/logger.dart';

enum ExportDownloadFailure { authentication, connection, interrupted, incomplete, storage, other }

final List<int> _exportCompletionSuffix = utf8.encode(',\n  "export_complete": true\n}\n');

// The explicit false footer is one byte longer. Keep only enough bytes to check either footer.
final List<int> _exportIncompleteSuffix = utf8.encode(',\n  "export_complete": false\n}\n');

Future<void> _drainBounded(http.StreamedResponse response) async {
  try {
    await response.stream.drain<void>().timeout(const Duration(seconds: 5));
  } catch (_) {}
}

Future<String?> exportUserDataToFile(
  String filePath, {
  void Function(int bytesReceived)? onProgress,
  void Function(ExportDownloadFailure)? onFailure,
  Future<void>? abortTrigger,
  Future<http.StreamedResponse> Function()? request,
  Duration idleTimeout = const Duration(minutes: 2),
  AuthSessionSnapshot? authorizationSnapshot,
  AuthService? authService,
}) async {
  String? fail(ExportDownloadFailure reason) {
    Logger.warning('Export download failed: ${reason.name}');
    onFailure?.call(reason);
    return null;
  }

  final service = authService ?? AuthService.instance;
  var snapshot = authorizationSnapshot;
  if (snapshot == null && request == null) {
    snapshot = service.captureSessionSnapshot();
    if (snapshot == null) {
      return fail(ExportDownloadFailure.authentication);
    }
  }
  final tempPath = '$filePath.${const Uuid().v4()}.part';
  final tempFile = File(tempPath);
  final abort = Completer<void>();
  if (abortTrigger != null) {
    unawaited(
      abortTrigger.then((_) {
        if (!abort.isCompleted) abort.complete();
      }),
    );
  }
  StreamSubscription<int>? generationWatch;
  if (snapshot != null) {
    generationWatch = service.sessionGenerationEvents.listen((_) {
      if (!service.isSessionSnapshotCurrent(snapshot!) && !abort.isCompleted) {
        abort.complete();
      }
    });
  }
  RandomAccessFile? output;
  var finished = false;
  try {
    final response = await (request ??
        () => makeRawApiCall(
              url: '${Env.apiBaseUrl}v1/users/export?stream=true',
              method: 'GET',
              abortTrigger: abort.future,
              sessionSnapshot: snapshot,
              authService: service,
            ))();
    if (response.statusCode != 200) {
      Logger.debug('exportUserDataToFile failed: HTTP ${response.statusCode}');
      await _drainBounded(response);
      return fail(response.statusCode == 401 ? ExportDownloadFailure.authentication : ExportDownloadFailure.other);
    }
    final contentType = response.headers['content-type'] ?? '';
    if (contentType.split(';').first.trim().toLowerCase() != 'application/json') {
      Logger.debug('exportUserDataToFile failed: unexpected content-type');
      await _drainBounded(response);
      return fail(ExportDownloadFailure.other);
    }

    output = await tempFile.open(mode: FileMode.writeOnly);
    var received = 0;
    final tail = <int>[];
    final iterator = StreamIterator(response.stream.timeout(idleTimeout));
    unawaited(abort.future.then((_) => iterator.cancel()).then((_) {}, onError: (_) {}));
    try {
      while (true) {
        final hasNext = await iterator.moveNext();
        if (hasNext != true || abort.isCompleted) break;
        final chunk = iterator.current;
        await output.writeFrom(chunk);
        received += chunk.length;
        if (chunk.length >= _exportIncompleteSuffix.length) {
          tail
            ..clear()
            ..addAll(chunk.sublist(chunk.length - _exportIncompleteSuffix.length));
        } else {
          tail.addAll(chunk);
          if (tail.length > _exportIncompleteSuffix.length) {
            tail.removeRange(0, tail.length - _exportIncompleteSuffix.length);
          }
        }
        onProgress?.call(received);
      }
    } finally {
      unawaited(iterator.cancel().then((_) {}, onError: (_) {}));
    }
    if (abort.isCompleted) {
      Logger.debug('exportUserDataToFile aborted');
      return null;
    }

    final declaredLength = response.contentLength;
    if (declaredLength != null && declaredLength >= 0 && declaredLength != received) {
      return fail(ExportDownloadFailure.interrupted);
    }
    if (_endsWith(tail, _exportIncompleteSuffix)) {
      return fail(ExportDownloadFailure.incomplete);
    }
    if (!_endsWith(tail, _exportCompletionSuffix)) {
      return fail(ExportDownloadFailure.interrupted);
    }

    await output.close();
    output = null;
    if (abort.isCompleted) {
      Logger.debug('exportUserDataToFile aborted');
      return null;
    }
    if (snapshot != null && !service.isSessionSnapshotCurrent(snapshot)) {
      Logger.debug('exportUserDataToFile aborted: session changed before promotion');
      return null;
    }
    await tempFile.rename(filePath);
    finished = true;
    return filePath;
  } catch (e) {
    if (abort.isCompleted) return null;
    if (e is FileSystemException) return fail(ExportDownloadFailure.storage);
    if (isTransientNetworkError(e) || e is http.ClientException) return fail(ExportDownloadFailure.connection);
    return fail(ExportDownloadFailure.other);
  } finally {
    await generationWatch?.cancel();
    if (!abort.isCompleted) abort.complete();
    final openOutput = output;
    if (openOutput != null) {
      try {
        await openOutput.close();
      } catch (_) {}
    }
    if (!finished) {
      try {
        if (await tempFile.exists()) await tempFile.delete();
      } catch (_) {}
    }
  }
}

bool _endsWith(List<int> tail, List<int> suffix) {
  final offset = tail.length - suffix.length;
  if (offset < 0) return false;
  for (var i = 0; i < suffix.length; i++) {
    if (tail[offset + i] != suffix[i]) return false;
  }
  return true;
}
