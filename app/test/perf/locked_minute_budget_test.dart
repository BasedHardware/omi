// SCA-9455: the locked-minute battery budget. See locked_minute/locked_minute_world.dart
// for the scenario and test/perf/locked_minute_budget.json for the budgets.
//
// To see the current counts:
//   flutter test test/perf/locked_minute_budget_test.dart --dart-define=OMI_LOCKED_MINUTE_REPORT=/tmp/counts.json

import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'locked_minute/locked_minute_world.dart';

const _budgetPath = 'test/perf/locked_minute_budget.json';
const _smallHistory = 10;
const _phoneHistory = 6800;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('a locked phone streaming the pendant stays within its 10-minute work budget at 10 and 6,800 recordings',
      () async {
    final budget = jsonDecode(File(_budgetPath).readAsStringSync()) as Map<String, dynamic>;
    final small = await runLockedMinutes(syncedHistory: _smallHistory);
    final phone = await runLockedMinutes(syncedHistory: _phoneHistory);
    const report = String.fromEnvironment('OMI_LOCKED_MINUTE_REPORT');
    if (report.isNotEmpty) {
      File(report).writeAsStringSync(const JsonEncoder.withIndent('  ').convert({
        for (final run in [small, phone])
          '${run.historyRows}': {'counters': run.counters, 'timer_sites': run.timerSites, 'scenario': run.scenario},
      }));
    }
    final failures = lockedMinuteFailures(budget, small, phone);
    expect(failures, isEmpty, reason: '\n${failures.join('\n')}\n\n${budget['how_to_update']}');
  }, timeout: const Timeout(Duration(minutes: 15)));
}

/// Every way [small] and [phone] break [budget], one line each, naming the budget line.
List<String> lockedMinuteFailures(Map<String, dynamic> budget, LockedMinuteRun small, LockedMinuteRun phone) {
  final failures = <String>[];
  final counters = (budget['counters'] as Map).cast<String, dynamic>();
  final sites = (budget['timer_sites'] as Map).cast<String, dynamic>();
  for (final run in [small, phone]) {
    final frames = run.scenario['wal_frames_written'];
    if (frames != 50 * run.lockedSeconds) {
      failures.add('scenario: $frames pendant frames reached the WAL in ${run.lockedSeconds} locked seconds at '
          '${run.historyRows} recordings, expected ${50 * run.lockedSeconds}. The harness no longer exercises '
          'capture; fix the scenario before trusting any budget.');
    }
    final rows = run.scenario['index_rows'] ?? 0;
    if (rows < run.historyRows + 250) {
      failures.add('scenario: wal_index.sqlite holds $rows rows, expected at least ${run.historyRows} synced + 250 '
          'pending. The two-size comparison is meaningless without the history.');
    }
  }
  for (final name in {...small.counters.keys, ...phone.counters.keys, ...counters.keys}) {
    final line = counters[name] as Map<String, dynamic>?;
    if (line == null) {
      failures.add('counters.$name: no budget line (measured ${phone.counters[name]} at $_phoneHistory recordings). '
          'Add one.');
      continue;
    }
    final limit = line['budget'] as int;
    // Both sizes must fit the budget; a history-dependent path can also cost more on the small phone.
    for (final run in [small, phone]) {
      final actual = run.counters[name] ?? 0;
      if (name == 'park_entry_seconds') {
        if (actual < 0 || actual > limit) {
          failures.add('counters.park_entry_seconds: the uplink parked ${actual < 0 ? 'never' : 'after $actual s'} '
              'while locked at ${run.historyRows} recordings, budget $limit s (${line['comment']}).');
        }
      } else if (actual > limit) {
        failures.add('counters.$name: $actual per 10 locked minutes at ${run.historyRows} recordings, budget $limit '
            '(measured ${line['measured']}). ${line['comment']}');
      }
    }
    if (name == 'park_entry_seconds') continue;
    final growth = (phone.counters[name] ?? 0) - (small.counters[name] ?? 0);
    final allowed = (line['max_growth'] as int?) ?? 0;
    if (growth > allowed) {
      failures.add('counters.$name: grew by $growth from $_smallHistory to $_phoneHistory recordings '
          '(${small.counters[name]} -> ${phone.counters[name]}), allowed $allowed. Work that scales with history '
          'runs per row while locked.');
    }
  }
  for (final run in [small, phone]) {
    for (final MapEntry(key: site, value: fires) in run.timerSites.entries) {
      final line = sites[site] as Map<String, dynamic>?;
      if (line == null) {
        failures.add('timer_sites["$site"]: $fires fires in 10 locked minutes at ${run.historyRows} recordings, '
            'no budget line. A timer that keeps running while locked wakes the phone; stop it on '
            'AppLifecycleState.paused, or add a budget line with a reason.');
      } else if (fires > (line['budget'] as int)) {
        failures.add('timer_sites["$site"]: $fires fires at ${run.historyRows} recordings, budget '
            '${line['budget']} (measured ${line['measured']}). ${line['comment']}');
      }
    }
  }
  return failures;
}
