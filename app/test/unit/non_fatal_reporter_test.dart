import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/utils/debugging/non_fatal_reporter.dart';
import 'package:omi/backend/http/api/memories.dart';

void main() {
  final uri = Uri.parse('https://example.org/v2/sync-local-files?recording_session_id=private-session');

  test('explicit HTTP cancellation records neither an exception nor sticky keys', () async {
    final writes = <Object>[];
    await recordNonFatalFailure(
      http.RequestAbortedException(uri),
      StackTrace.current,
      attributes: {'method': 'POST'},
      setAttribute: (key, value) async => writes.add(key),
      record: (error, stack, {required fatal}) async => writes.add(error),
    );
    expect(writes, isEmpty);
  });

  test('a real HTTP client failure keeps its stack but cannot leak a URI via the message or uri field', () async {
    final stack = StackTrace.current;
    final original = http.ClientException('Failed for $uri', uri);
    final writes = <Object>[];
    final keys = <String, String>{};
    await recordNonFatalFailure(
      original,
      stack,
      attributes: {'method': 'POST', 'url': 'https://example.org/v2/sync-local-files'},
      setAttribute: (key, value) async => keys[key] = value,
      record: (error, trace, {required fatal}) async => writes.addAll([error, trace, fatal]),
    );
    expect(writes, hasLength(3));
    expect(writes.first, isA<http.ClientException>());
    expect(writes.first.toString(), isNot(contains('private-session')));
    expect((writes.first as http.ClientException).uri, isNull);
    expect(writes[1], same(stack));
    expect(writes[2], isFalse);
    expect(keys, {'method': 'POST'});
    expect(original.uri, uri);
  });

  test('provider failures keep only short codes, never messages or details', () async {
    final writes = <Object>[];
    for (final error in [
      PlatformException(code: 'channel_error', message: 'private phrase', details: 'private detail'),
      FirebaseAuthException(code: 'invalid-credential', message: 'private phrase'),
      PlatformException(code: 'private phrase'),
      FirebaseAuthException(code: 'user@example.com'),
      PlatformException(code: 'x' * 65),
    ]) {
      await recordNonFatalFailure(
        error,
        StackTrace.current,
        setAttribute: (_, __) async {},
        record: (error, stack, {required fatal}) async => writes.add(error),
      );
    }
    expect(writes, [
      'PlatformException: channel_error',
      'FirebaseAuthException: invalid-credential',
      'PlatformException',
      'FirebaseAuthException',
      'PlatformException',
    ]);
  });

  test('unknown failures cannot quote user content in a report', () async {
    for (final error in [StateError('private phrase'), 'private phrase', const FormatException('private phrase')]) {
      final writes = <Object>[];
      await recordNonFatalFailure(
        error,
        StackTrace.current,
        setAttribute: (_, __) async {},
        record: (error, stack, {required fatal}) async => writes.add(error),
      );
      expect(writes.single.toString(), isNot(contains('private phrase')));
    }
  });

  test('only the capture operation and type survive a detached failure', () async {
    final writes = <Object>[];
    for (final message in ['capture_process_now: StateError', 'capture_process_now: StateError: private phrase']) {
      await recordNonFatalFailure(
        message,
        StackTrace.current,
        setAttribute: (_, __) async {},
        record: (error, stack, {required fatal}) async => writes.add(error),
      );
    }
    expect(writes, ['capture_process_now: StateError', 'String']);
  });

  test('a generic exception containing the abort text remains reportable', () async {
    final writes = <Object>[];
    await recordNonFatalFailure(
      http.ClientException(http.RequestAbortedException().message, uri),
      StackTrace.current,
      setAttribute: (_, __) async {},
      record: (error, stack, {required fatal}) async => writes.add(error),
    );
    expect(writes, hasLength(1));
    expect(writes.single.toString(), isNot(contains('private-session')));
  });

  test('recoverable failure is explicitly non-fatal and preserves backend health properties', () async {
    final attributes = <String, String>{};
    final error = Exception('Failed to fetch memories: 503 httpError');
    final stack = StackTrace.current;
    final records = <Object>[];
    await recordNonFatalFailure(
      error,
      stack,
      attributes: {'response_status_code': '503', 'failure_reason': 'httpError'},
      setAttribute: (key, value) async => attributes[key] = value,
      record: (recordedError, recordedStack, {required fatal}) async {
        records.addAll([recordedError, recordedStack, fatal]);
      },
    );
    expect(records, [error.runtimeType.toString(), stack, false]);
    expect(attributes, {'response_status_code': '503', 'failure_reason': 'httpError'});
  });

  test('failed attribute writes do not suppress the non-fatal event', () async {
    var records = 0;
    await recordNonFatalFailure(
      Exception('fetch'),
      StackTrace.current,
      attributes: {'response_status_code': '429', 'failure_reason': 'httpError'},
      setAttribute: (_, __) async => throw StateError('reporting unavailable'),
      record: (_, __, {required fatal}) async {
        expect(fatal, isFalse);
        records++;
      },
    );
    expect(records, 1);
  });

  test('failed diagnostics recording cannot become an uncaught asynchronous error', () async {
    await recordNonFatalFailure(
      Exception('fetch'),
      StackTrace.current,
      setAttribute: (_, __) async {},
      record: (_, __, {required fatal}) async => throw StateError('reporting unavailable'),
    );
  });

  test('memories failure writes one support line, one Product Error and one non-fatal record', () async {
    final logs = <String>[];
    final events = <Map<String, dynamic>>[];
    final records = <Map<String, String>>[];
    await reportMemoriesFetchFailure(
      const GetMemoriesResult([], true, statusCode: 503, failureReason: MemoriesFetchFailureReason.httpError),
      supportLog: (line) async => logs.add(line),
      productError: events.add,
      nonFatal: (_, __, {required userAttributes}) async => records.add(userAttributes),
    );
    expect(logs, ['Failed to fetch memories: status=503 reason=httpError']);
    expect(events, [
      {
        'error': logs.single,
        'error_kind': 'memories_fetch',
        'diagnostic_source': 'memories_fetch',
        'response_status_code': '503',
        'failure_reason': 'httpError'
      },
    ]);
    expect(records, [
      {'response_status_code': '503', 'failure_reason': 'httpError'}
    ]);
  });

  test('failed support logging and analytics do not suppress the non-fatal record', () async {
    var records = 0;
    await reportMemoriesFetchFailure(
      const GetMemoriesResult([], true, statusCode: 429, failureReason: MemoriesFetchFailureReason.httpError),
      supportLog: (_) async => throw StateError('support log unavailable'),
      productError: (_) => throw StateError('analytics unavailable'),
      nonFatal: (_, __, {required userAttributes}) async {
        records++;
      },
    );
    expect(records, 1);
  });
}
