// Entry point for the phone-sync harness (SCA-5807). Synthetic smoke scenarios
// always run; PHONE_SYNC_SCENARIO=<json> replays a private scenario and writes
// numbers-only reports for each server arm to PHONE_SYNC_REPORT (default stdout).

import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/wal_file_manager.dart';

import 'harness.dart';

void main() {
  late Directory dir;

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'local-dev-user';
    dir = await Directory.systemTemp.createTemp('phone_sync_harness_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => call.method == 'getApplicationDocumentsDirectory' ? dir.path : null,
    );
    await WalFileManager.init();
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    if (dir.existsSync()) dir.deleteSync(recursive: true);
  });

  // Two hours: pendant connected and app alive throughout, one speech segment
  // every ten minutes, alternating live copies and sync-only audio.
  Scenario synthetic(String arm) {
    const t0 = 1795000000.0;
    return Scenario(
      start: t0,
      end: t0 + 7200,
      speech: [
        for (var i = 0; i < 10; i++) Speech(t0 + 600.0 * i + 60, t0 + 600.0 * i + 240, copy: i.isEven),
      ],
      pendantConnected: const [(t0, t0 + 7200)],
      appAlive: const [(t0, t0 + 7200)],
      server: ServerModel(arm: arm, strictCoverProbability: 0),
    );
  }

  test('strict server: copies of record audio never arrive; sync-only audio does', () async {
    final report = await runScenario(synthetic('strict'), dir);
    final lags = report.lagSeconds;
    for (var i = 0; i < lags.length; i++) {
      expect(lags[i] == null, i.isEven, reason: 'speech $i');
    }
    expect(report.refused, greaterThan(0));
  });

  test('settle server: covered copies arrive within minutes of the record closing', () async {
    final report = await runScenario(synthetic('settle'), dir);
    final copies = [for (var i = 0; i < report.lagSeconds.length; i += 2) report.lagSeconds[i]];
    final arrived = copies.whereType<double>().toList();
    expect(arrived.length, greaterThanOrEqualTo(4));
    for (final lag in arrived) {
      expect(lag, lessThan(600));
    }
  });

  final scenarioPath = Platform.environment['PHONE_SYNC_SCENARIO'];
  test('replay PHONE_SYNC_SCENARIO', () async {
    final raw = jsonDecode(await File(scenarioPath!).readAsString()) as Map<String, dynamic>;
    final arms = (raw['arms'] as List?)?.cast<Map<String, dynamic>>() ?? [raw['server'] as Map<String, dynamic>? ?? {}];
    final out = <String, Object?>{};
    for (final arm in arms) {
      final name = arm['name'] as String? ?? arm['arm'] as String? ?? 'strict';
      // An arm may override scenario keys (for example seed_backlog_wals) as well as server ones.
      final merged = {...raw, ...arm};
      final report = await runScenario(Scenario.fromJson(merged, server: ServerModel.fromJson(arm)), dir);
      out[name] = report.toJson();
    }
    final text = const JsonEncoder.withIndent('  ').convert(out);
    final target = Platform.environment['PHONE_SYNC_REPORT'];
    if (target == null) {
      // ignore: avoid_print
      print(text);
    } else {
      await File(target).writeAsString(text);
    }
  }, skip: scenarioPath == null ? 'set PHONE_SYNC_SCENARIO to replay a scenario' : false, timeout: Timeout.none);
}
