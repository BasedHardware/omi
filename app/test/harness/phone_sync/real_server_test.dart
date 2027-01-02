// Runs the app's upload code against the real API. Started by backend/testing/phone_upload_stack/run.sh;
// a plain `flutter test` has no server, so everything here skips.

import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/wal.dart';

import 'invariants.dart';
import 'real_server.dart';

void main() {
  final server = RealServer.fromEnvironment();
  final skip = server == null ? 'run backend/testing/phone_upload_stack/run.sh' : false;
  late Directory dir;
  late Phone phone;
  var owner = 0;

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    dir = await Directory.systemTemp.createTemp('phone_real_server_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => call.method == 'getApplicationDocumentsDirectory' ? dir.path : null,
    );
    server!.audit = CustodyAudit();
    phone = Phone(server, dir, 'phone-harness-${owner++}');
    await phone.install();
  });

  tearDown(() async {
    await server!.edge(null);
    expect(await phone.lostAudio(), isEmpty);
    await phone.sync.stop();
    if (dir.existsSync()) dir.deleteSync(recursive: true);
  });

  test('a new recording reaches the server', () async {
    final wal = await phone.record();
    final seen = await phone.pass();
    printOnFailure('$seen');
    expect(seen.where((s) => s.isUpload).map((s) => s.status), [202]);
    expect(phone.row(wal).status, WalStatus.uploaded);
  }, skip: skip);

  test('refusals 72 hours apart do not stop a recording for good', () async {
    // The owner is moved to Go and intake is paused: the real answer is a retryable 503.
    await server!.control('owner_pin', {
      'uid': phone.uid,
      'fields': {'batch_engine': 'go', 'batch_engine_epoch': 1}
    });
    final wal = await phone.record();
    final first = await phone.pass();
    printOnFailure('first $first');
    expect(first.where((s) => s.isUpload).map((s) => s.status), [503]);
    server.advance(const Duration(hours: 73));
    await phone.boot();
    final second = await phone.pass();
    printOnFailure('second $second');
    expect(second.where((s) => s.isUpload).map((s) => s.status), [503]);

    // The server recovers.
    await server.control('owner_pin', {
      'uid': phone.uid,
      'fields': {'batch_engine': 'python', 'batch_engine_epoch': 2}
    });
    var uploads = 0;
    for (var day = 0; day < 14 && uploads == 0; day++) {
      server.advance(const Duration(hours: 25));
      if (day.isOdd) await phone.boot();
      uploads += (await phone.pass()).where((s) => s.isUpload).length;
    }
    expect(phone.hasAudio(wal), isTrue);
    expect(uploads, greaterThan(0), reason: 'parked for good: no request in 14 days after the server recovered');
  }, skip: skip);

  test('refused recordings do not keep an unsent one waiting', () async {
    // Each old recording names a server recording that has no record of its session: a real 409 every time.
    final now = nowSeconds;
    for (var i = 0; i < 12; i++) {
      final id = 'refused-$i';
      final start = now - 6 * 86400 + i * 600;
      await server!.conversation(phone.uid, id, start, start + 4, {
        'record_lane_owner': 'batch_live_v1',
        'recording_session_id': 'live-$i',
        'client_device_id': 'macos_01234567',
      });
      await phone.record(endedAgo: Duration(seconds: now - start - 4), conversationId: id, session: 'live-$i');
    }
    final unsent = await phone.record(endedAgo: const Duration(days: 4));
    // iOS gives the app a short window each day: six uploads.
    var reached = false;
    for (var day = 0; day < 7 && !reached; day++) {
      final seen = await phone.pass(maxRequests: 6);
      printOnFailure('day $day $seen');
      reached = phone.row(unsent).status != WalStatus.miss;
      server!.advance(const Duration(hours: 25));
      await phone.boot();
    }
    expect(phone.hasAudio(unsent), isTrue);
    expect(reached, isTrue, reason: 'refused recordings used every upload for seven days');
  }, skip: skip);
}
