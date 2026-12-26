import 'dart:convert';
import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/http/api/imports.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _Env implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  late HttpServer server;
  HttpOverrides? previousOverrides;
  late int status;
  late String reply;
  final requests = <String>[];
  setUpAll(() {
    Env.init(_Env());
    PlatformManager.initializeForLocalHarness();
    previousOverrides = HttpOverrides.current;
    HttpOverrides.global = null;
  });
  tearDownAll(() {
    HttpOverrides.global = previousOverrides;
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    status = 200;
    reply = jsonEncode({'job_id': 'j1', 'status': 'cancelled', 'conversations_created': 3});
    requests.clear();
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      requests.add('${request.method} ${request.uri.path}');
      await request.drain<void>();
      request.response
        ..statusCode = status
        ..headers.contentType = ContentType.json
        ..write(reply);
      await request.response.close();
    });
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
  });
  tearDown(() async {
    Env.clearApiBaseUrlOverrideForTesting();
    await server.close(force: true);
  });
  test('POST preserves the confirmed cancellation receipt and existing conversation count', () async {
    final result = await cancelImportJob('j1');
    expect(result?.status, ImportJobStatus.cancelled);
    expect(result?.conversationsCreated, 3);
    expect(requests, ['POST /v1/import/jobs/j1/cancel']);
  });
  test('a completed-job conflict is not reported as successful cancellation', () async {
    status = 409;
    reply = jsonEncode({'detail': 'Only a pending or processing import can be cancelled'});
    expect(await cancelImportJob('j1'), isNull);
  });
  test('a malformed or wrong-job success is not a cancellation receipt', () async {
    for (final body in [
      '{}',
      '{broken',
      '[]',
      jsonEncode({'job_id': 'j1', 'status': 'cancelled', 'cancellation_pending': 'false'}),
      jsonEncode({'job_id': 'j1', 'status': 'cancelled', 'conversations_created': 'not-a-count'}),
      jsonEncode({'job_id': 'j2', 'status': 'cancelled'}),
      jsonEncode({'job_id': 'j1', 'status': 'processing'})
    ]) {
      reply = body;
      expect(await cancelImportJob('j1'), isNull);
    }
  });
  test('cancel wire receipts preserve settlement counts and missing legacy flags', () async {
    for (final pending in [true, false, null]) {
      reply = jsonEncode({
        'job_id': 'j1',
        'status': 'cancelled',
        if (pending != null) 'cancellation_pending': pending,
        'processed_files': 6,
        'conversations_created': 4,
        'conversations_skipped': 2,
      });
      final result = await cancelImportJob('j1');
      expect(result, isNotNull);
      expect(result!.cancellationPending, pending ?? false);
      expect(result.isCancelling, pending ?? false);
      expect(result.processedFiles, 6);
      expect(result.conversationsCreated, 4);
      expect(result.conversationsSkipped, 2);
    }
  });
  test('history failure is not an empty list; valid empty history still is', () async {
    status = 503;
    await expectLater(getImportJobs(), throwsA(isA<HttpException>()));
    status = 200;
    reply = '{invalid';
    await expectLater(getImportJobs(), throwsFormatException);
    reply = '[]';
    expect(await getImportJobs(), isEmpty);
  });
  test('cancellation settlement is decoded and legacy receipts remain compatible', () async {
    reply = jsonEncode({'job_id': 'j1', 'status': 'cancelled', 'cancellation_pending': true});
    expect((await cancelImportJob('j1'))!.isCancelling, isTrue);
    reply = jsonEncode([
      {'job_id': 'j1', 'status': 'cancelled', 'cancellation_pending': false, 'conversations_created': 7}
    ]);
    final settled = (await getImportJobs()).single;
    expect(settled.isCancelling, isFalse);
    expect(settled.conversationsCreated, 7);
    expect(ImportJobResponse.fromJson({'job_id': 'old', 'status': 'cancelled'}).cancellationPending, isFalse);
  });
}
