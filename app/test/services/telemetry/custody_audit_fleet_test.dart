import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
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

  setUp(() async {
    bodies.clear();
    accept = true;
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    await setRefactorFlags({});
    CustodyAuditFleet.resetForTests();
    CustodyAuditFleet.send = (body) async {
      bodies.add(body);
      return accept;
    };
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
