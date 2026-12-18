// SCA-9455: the foreground work budget (Neon lag review, 2026-12-16). See
// foreground_budget/foreground_world.dart for the scenarios and
// test/perf/foreground_budget.json for the budgets.
//
// To see the current counts:
//   flutter test test/perf/foreground_budget_test.dart --dart-define=OMI_FOREGROUND_REPORT=/tmp/foreground.json

import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/render_shells.dart';
import 'foreground_budget/foreground_world.dart';

const _budgetPath = 'test/perf/foreground_budget.json';

class _EnvFields implements EnvFields {
  const _EnvFields();
  @override
  String? get intercomAppId => 'synthetic-support';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

final _runs = <ForegroundRun>[];

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final budget = jsonDecode(File(_budgetPath).readAsStringSync()) as Map<String, dynamic>;
  final scenarios = (budget['scenarios'] as Map).cast<String, dynamic>();
  List<int> sizes(String scenario) => ((scenarios[scenario] as Map)['sizes'] as List).cast<int>();

  setUpAll(() async {
    Env.init(const _EnvFields());
    await loadFonts();
  });
  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    VisibilityDetectorController.instance.updateInterval = Duration.zero;
  });
  tearDown(() {
    AnalyticsManager.resetForTesting();
    VisibilityDetectorController.instance.updateInterval = const Duration(milliseconds: 500);
  });
  tearDownAll(() {
    const report = String.fromEnvironment('OMI_FOREGROUND_REPORT');
    if (report.isEmpty) return;
    File(report).writeAsStringSync(const JsonEncoder.withIndent('  ').convert({
      for (final run in _runs) '${run.scenario}/${run.size}': {'counters': run.counters, 'facts': run.facts},
    }));
  });

  void expectWithin(String scenario, List<ForegroundRun> runs) {
    _runs.addAll(runs);
    final failures = foregroundFailures((scenarios[scenario] as Map).cast<String, dynamic>(), runs);
    expect(failures, isEmpty, reason: '\n${failures.join('\n')}\n\n${budget['how_to_update']}');
  }

  testWidgets('Home scroll builds each row at most twice per row seen, with no UI-isolate file or SQLite work',
      (tester) async {
    expectWithin(
        'home_scroll', [for (final size in sizes('home_scroll')) await runHomeScroll(tester, conversations: size)]);
  });

  testWidgets('opening a conversation repairs its note citations once; an unrelated provider tick repairs nothing',
      (tester) async {
    expectWithin('conversation_open',
        [for (final size in sizes('conversation_open')) await runConversationOpen(tester, segments: size)]);
  });

  testWidgets('Offline Sync groups its recordings once per list revision and builds only rows it shows',
      (tester) async {
    expectWithin(
        'offline_sync', [for (final size in sizes('offline_sync')) await runOfflineSync(tester, recordings: size)]);
  });

  test('a foreground retention sweep checks file references in O(rows + doomed), off the UI isolate\'s disk', () async {
    final doomed = ((scenarios['retention_sweep'] as Map)['doomed'] as List).cast<int>();
    final runs = <ForegroundRun>[];
    final rows = sizes('retention_sweep');
    for (var i = 0; i < rows.length; i++) {
      runs.add(await runRetentionSweep(recordings: rows[i], doomed: doomed[i]));
    }
    expectWithin('retention_sweep', runs);
  }, timeout: const Timeout(Duration(minutes: 10)));
}

/// Every way [runs] break [scenario]'s budget, one line each. A line's budget is `budget` (absolute)
/// or `per` (the sum of factor × the run's fact, e.g. `{"visible_rows": 2}` = twice the rows seen), plus an
/// optional constant `plus` for known debt pinned at today's count.
List<String> foregroundFailures(Map<String, dynamic> scenario, List<ForegroundRun> runs) {
  final failures = <String>[];
  final lines = (scenario['counters'] as Map).cast<String, dynamic>();
  for (final run in runs) {
    final where = '${run.scenario} at ${run.size} ${scenario['size_unit']}';
    for (final name in {...run.counters.keys, ...lines.keys}) {
      final line = lines[name] as Map<String, dynamic>?;
      if (line == null) {
        failures.add('$where: counters.$name = ${run.counters[name]} has no budget line. Add one.');
        continue;
      }
      if (line['report_only'] == true) continue;
      final actual = run.counters[name];
      if (actual == null) {
        failures.add('$where: counters.$name has a budget line but the scenario no longer reports it.');
        continue;
      }
      final per = (line['per'] as Map?)?.cast<String, dynamic>();
      final plus = (line['plus'] as int?) ?? 0;
      final limit = per == null
          ? line['budget'] as int
          : per.entries.fold<num>(plus, (sum, e) => sum + (e.value as num) * (run.facts[e.key] ?? 0)).floor();
      if (actual > limit) {
        final basis = per == null
            ? ''
            : ' (${[
                for (final e in per.entries) '${e.value} × ${e.key} ${run.facts[e.key]}',
                if (plus > 0) '$plus'
              ].join(' + ')})';
        failures.add('$where: counters.$name = $actual, budget $limit$basis. ${line['comment']}');
      }
    }
  }
  return failures;
}
