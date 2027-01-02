import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/telemetry/custody_audit_fleet.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../support/refactor_flag_adapter.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final start = DateTime.utc(2027, 1, 2, 3);
  final bodies = <Map<String, Object>>[];
  var accept = true;

  void restart() {
    CustodyAuditFleet.resetForTests();
    CustodyAuditFleet.send = (body) async {
      bodies.add(body);
      return accept ? const ApiSuccess<void>(null) : const ApiFailure<void>(ApiProblem(ApiProblemKind.transport));
    };
  }

  setUp(() async {
    bodies.clear();
    accept = true;
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    await setRefactorFlags({'custody_durable_audio_release': true});
    restart();
  });
  tearDown(() {
    CustodyAuditFleet.resetForTests();
    AnalyticsManager.resetForTesting();
  });

  Map<Object?, Object?> counts(Map<String, Object> body) =>
      {for (final counter in body['counters'] as List) (counter as Map)['outcome']: counter['count']};
  Future<void> flushAt(int minutes) => CustodyAuditFleet.flush(now: start.add(Duration(minutes: minutes)));

  test('a row judged on every pass counts once per outcome', () async {
    final row = Object();
    for (var i = 0; i < 3; i++) {
      CustodyAuditFleet.note(row, CustodyAuditOutcome.unknown, now: start);
    }
    CustodyAuditFleet.note(row, CustodyAuditOutcome.agree, now: start);
    await flushAt(1);
    expect(counts(bodies.single), {'unknown': 1, 'agree': 1});
  });

  test('routine counts wait 15 minutes, a disagreement 6', () async {
    void note(CustodyAuditOutcome outcome) => CustodyAuditFleet.note(Object(), outcome, now: start);
    note(CustodyAuditOutcome.agree);
    await flushAt(0);
    note(CustodyAuditOutcome.agree);
    await flushAt(14);
    expect(bodies, hasLength(1));
    await flushAt(15);
    expect(bodies, hasLength(2));
    note(CustodyAuditOutcome.disagree);
    await flushAt(20);
    expect(bodies, hasLength(2));
    await flushAt(21);
    expect(bodies, hasLength(3));
    await flushAt(60);
    expect(bodies, hasLength(3), reason: 'nothing to send');
  });

  test('a disagreement held back by the interval goes out without another pass', () {
    fakeAsync((async) {
      CustodyAuditFleet.note(Object(), CustodyAuditOutcome.agree);
      CustodyAuditFleet.flush();
      async.elapse(const Duration(minutes: 1));
      CustodyAuditFleet.note(Object(), CustodyAuditOutcome.agree);
      CustodyAuditFleet.flush();
      CustodyAuditFleet.note(Object(), CustodyAuditOutcome.disagree);
      CustodyAuditFleet.flush();
      async.elapse(const Duration(minutes: 4));
      expect(bodies, hasLength(1));
      async.elapse(const Duration(minutes: 1));
      expect(counts(bodies.last), {'agree': 1, 'disagree': 1});
      async.elapse(const Duration(hours: 1));
      expect(bodies, hasLength(2));
      expect(async.pendingTimers, isEmpty);
    });
  });

  test('a count made while a request is open goes out after the interval', () {
    fakeAsync((async) {
      CustodyAuditFleet.send = (body) async {
        bodies.add(body);
        await Future<void>.delayed(const Duration(seconds: 5));
        return const ApiSuccess<void>(null);
      };
      CustodyAuditFleet.note(Object(), CustodyAuditOutcome.agree);
      CustodyAuditFleet.flush();
      CustodyAuditFleet.note(Object(), CustodyAuditOutcome.disagree);
      CustodyAuditFleet.flush();
      async.elapse(const Duration(minutes: 7));
      expect(bodies, hasLength(2));
      expect(counts(bodies.last), {'disagree': 1});
    });
  });

  test('a restart restores unsent counts and the cooldown without another WAL', () async {
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.agree, now: start);
    await flushAt(0);
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.digestMismatch, now: start);
    await flushAt(1);
    restart();
    await flushAt(5);
    expect(bodies, hasLength(1));
    await flushAt(6);
    expect(counts(bodies.last), {'digest_mismatch': 1});
    restart();
    await flushAt(30);
    expect(bodies, hasLength(2));
  });

  for (final status in [429, 503]) {
    test('Retry-After on $status survives restart and delays an urgent retry', () async {
      CustodyAuditFleet.send = (body) async {
        bodies.add(body);
        return ApiFailure<void>(ApiProblem(status == 429 ? ApiProblemKind.rateLimited : ApiProblemKind.server,
            statusCode: status, retryAfter: const Duration(minutes: 30)));
      };
      CustodyAuditFleet.note(Object(), CustodyAuditOutcome.disagree, now: start);
      await flushAt(0);
      restart();
      await flushAt(29);
      expect(bodies, hasLength(1));
      await flushAt(30);
      expect(bodies, hasLength(2));
      expect(counts(bodies.last), {'disagree': 1});
    });
  }

  test('a different account cannot flush saved counts', () async {
    accept = false;
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.disagree, now: start);
    await flushAt(0);
    AnalyticsManager().bindIdentity('another-owner');
    restart();
    await flushAt(30);
    expect(bodies, hasLength(1));
  });

  test('opting out before the first pass erases saved counts', () async {
    accept = false;
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.disagree, now: start);
    await flushAt(0);
    restart();
    await AnalyticsManager().optOutTracking();
    expect(SharedPreferencesUtil().getString('custodyAuditFleetV1'), isEmpty);
    AnalyticsManager().optInTracking();
    await flushAt(30);
    expect(bodies, hasLength(1));
  });

  test('an old response cannot subtract counts recorded after re-enabling', () async {
    final reply = Completer<ApiResult<void>>();
    CustodyAuditFleet.send = (_) => reply.future;
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.disagree, now: start);
    final pending = flushAt(0);
    await AnalyticsManager().optOutTracking();
    AnalyticsManager().optInTracking();
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.disagree, now: start);
    reply.complete(const ApiSuccess<void>(null));
    await pending;
    restart();
    await flushAt(30);
    expect(counts(bodies.single), {'disagree': 1});
  });

  test('counts the server did not accept go with the next request', () async {
    accept = false;
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.disagree, now: start);
    await flushAt(1);
    accept = true;
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.disagree, now: start);
    await flushAt(200);
    expect(counts(bodies.last), {'disagree': 2});
    final window = DateTime.parse(bodies.last['window_end'] as String)
        .difference(DateTime.parse(bodies.last['window_start'] as String));
    expect(window, const Duration(hours: 1), reason: 'the server refuses a longer window');
  });

  test('analytics off counts and sends nothing, and drops what was waiting', () async {
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.agree, now: start);
    await AnalyticsManager().optOutTracking();
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.agree, now: start);
    await flushAt(1);
    AnalyticsManager().optInTracking();
    await flushAt(30);
    expect(bodies, isEmpty);
  });

  test('opting out and back in between passes drops what was waiting', () async {
    CustodyAuditFleet.note(Object(), CustodyAuditOutcome.disagree, now: start);
    await AnalyticsManager().optOutTracking();
    AnalyticsManager().optInTracking();
    await flushAt(30);
    expect(bodies, isEmpty);
  });

  test('every outcome is registered with the server, and nothing else is sent', () async {
    for (final outcome in CustodyAuditOutcome.values) {
      CustodyAuditFleet.note(Object(), outcome, now: start);
    }
    await flushAt(1);
    final registry = jsonDecode(File('../backend/telemetry/fleet_registry.json').readAsStringSync()) as Map;
    expect(counts(bodies.single).keys, unorderedEquals((registry['events'] as Map)['WAL Custody Audit'] as List));
    expect(bodies.single.keys, {
      'schema_version',
      'platform',
      'build_channel',
      'app_version',
      'window_start',
      'window_end',
      'counters',
      'histograms',
    });
  });
}
