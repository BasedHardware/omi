import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/startup/boot_journal.dart';
import 'package:omi/startup_failure_app.dart';

/// Persisted failure streak. A recovery boot does not clear it; only a full boot does.
class BootRecovery {
  BootRecovery(this.prefs, {DateTime Function()? now}) : _now = now ?? DateTime.now;

  static const schemaVersion = 1;
  static const _countKey = 'boot.failure_count';
  static const _stageKey = 'boot.failure_stage';
  static const _timeKey = 'boot.failure_at_ms';
  static const _enteredKey = 'boot.recovery_entered';
  static const schemaKey = 'boot.schema_version';
  static const window = Duration(minutes: 10);

  static bool safeModeActive = false;
  final SharedPreferences prefs;
  final DateTime Function() _now;

  int get count => prefs.get(_countKey) is int ? prefs.getInt(_countKey)! : 0;
  String get failingStage => prefs.get(_stageKey) is String ? prefs.getString(_stageKey)! : '';
  int get previousSchema => prefs.get(schemaKey) is int ? prefs.getInt(schemaKey)! : 0;
  bool get needsMigration => previousSchema < schemaVersion;

  /// The stamp is diagnostic; persisted-state loaders are tolerant on every boot.
  Future<void> recordSchemaUpgradeIfNeeded(BootJournal journal) async {
    if (needsMigration) await journal.record('schema_upgrade', 'needed');
  }

  bool get shouldRecover {
    final lastFailure = prefs.get(_timeKey);
    final age = lastFailure is int ? _now().millisecondsSinceEpoch - lastFailure : -1;
    return count >= 3 && age >= 0 && age <= window.inMilliseconds;
  }

  static bool countsFailure(Object error) => error is! StartupConfigurationError;

  Future<int> failed(String stage) async {
    final now = _now().millisecondsSinceEpoch;
    final prior = prefs.get(_timeKey);
    final sameWindow = prior is int && now >= prior && now - prior <= window.inMilliseconds;
    final next = sameWindow && failingStage == stage ? count + 1 : 1;
    await prefs.setInt(_countKey, next);
    await prefs.setString(_stageKey, stage);
    await prefs.setInt(_timeKey, now);
    return next;
  }

  Future<void> fullBootSucceeded() async {
    await prefs.setInt(schemaKey, schemaVersion);
    await prefs.setInt(_countKey, 0);
    await prefs.remove(_stageKey);
    await prefs.remove(_timeKey);
    safeModeActive = false;
  }

  /// Analytics does not run in recovery mode, so the next full start reports it with [reportRecovery].
  /// Neither may fail: a lost report must not keep the recovery screen or the app away.
  Future<void> recoveryEntered(String stage) async {
    try {
      await prefs.setString(_enteredKey, stage);
    } catch (_) {}
  }

  Future<void> reportRecovery(void Function(String stage) report) async {
    try {
      final stage = prefs.get(_enteredKey);
      if (stage is! String) return;
      report(stage);
      await prefs.remove(_enteredKey);
    } catch (_) {}
  }

  /// A process killed after any stage has no Dart catch. Count an unclosed boot once.
  Future<void> countInterruptedBoot(BootJournal journal) async {
    final entries = await journal.read();
    final begin = entries.lastIndexWhere((entry) => entry['stage'] == 'boot' && entry['state'] == 'begin');
    if (begin < 0) return;
    final pending = entries.skip(begin + 1).toList();
    if (pending.any((entry) => entry['stage'] == 'boot' && ['completed', 'interrupted'].contains(entry['state']))) {
      return;
    }
    final failedStage = pending.lastWhere(
      (entry) => entry['state'] == 'failed' && entry['stage'] is String,
      orElse: () => <String, dynamic>{},
    )['stage'];
    await failed(failedStage is String ? failedStage : 'boot');
    await journal.record('boot', 'interrupted');
  }
}
