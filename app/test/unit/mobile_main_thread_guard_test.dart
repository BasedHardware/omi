import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

// Match nested Swift closures, so a write after the async block cannot hide behind it.
String _block(String source, Pattern signature) {
  final match = signature.allMatches(source).first;
  final start = source.indexOf('{', match.end);
  var depth = 0;
  for (var i = start; i < source.length; i++) {
    if (source[i] == '{') depth++;
    if (source[i] == '}' && --depth == 0) return source.substring(start, i + 1);
  }
  throw StateError('Unclosed block for $signature');
}

void main() {
  test('disk_space_2 imports cannot spread beyond existing callers', () {
    const allowed = {
      'lib/pages/settings/transcription_settings_page.dart',
      'lib/utils/audio_player_utils.dart',
      'lib/services/capture/capture_composition.dart',
      'lib/services/wals/ring_custody_export.dart',
      'lib/services/wals/local_wal_sync.dart',
    };
    final imports = RegExp(r'''\bimport\s+['"]package:disk_space_2/''');
    final added = Directory('lib')
        .listSync(recursive: true, followLinks: false)
        .whereType<File>()
        .where((f) => f.path.endsWith('.dart') && !allowed.contains(f.path) && imports.hasMatch(f.readAsStringSync()))
        .map((f) => f.path);
    expect(added, isEmpty);
    final policy = File('lib/services/wals/wal_policy.dart').readAsStringSync();
    final probe = _block(policy, 'extension _FreeDiskBytes');
    expect(probe, contains('freeDiskBytesForPath('));
    expect(probe, isNot(contains('DiskSpace.')));
  });

  test('BLE notifications and battery samples keep persistence on batteryHistoryQueue', () {
    final swift = File('ios/Runner/Ble/OmiBleManager.swift').readAsStringSync().replaceAll(RegExp(r'//[^\n]*'), '');
    final callback = _block(swift, RegExp(r'func\s+peripheral\s*\([^)]*didUpdateValueFor[^)]*\)'));
    final battery = _block(swift, RegExp(r'func\s+persistBatteryReading\s*\([^)]*\)'));
    final firmware = _block(swift, 'func recordFirmwareDiagnostics(');
    final report = _block(swift, 'func getExtendedDeviceDiagnostics(');
    final queue = RegExp(r'batteryHistoryQueue\s*\.\s*async\s*');
    expect(battery, contains(queue));
    final serialization = _block(report, queue);
    expect(serialization, contains('SafeJSON.data('));
    expect(serialization, contains('DispatchQueue.main.async'));
    expect(serialization, contains('self.diagnosticsGeneration == generation'));
    expect(report, isNot(contains('batteryHistoryQueue.sync')));
    expect(firmware, contains('persistPropertyListRecords('));
    for (var body in [callback, battery, firmware, report]) {
      final diagnostics = body == firmware || body == report;
      while (queue.hasMatch(body)) {
        final start = body.indexOf(queue);
        final block = _block(body, queue);
        body = body.replaceRange(start, body.indexOf(block, start) + block.length, '');
      }
      if (diagnostics) {
        expect(body, isNot(contains(RegExp(r'\.array\(forKey:|SafeJSON\.data\('))));
      }
      expect(
          body,
          isNot(contains(
              RegExp(r'(?:UserDefaults\s*\.\s*standard|defaults)\s*\.\s*set\s*\(|persistPropertyListRecords\s*\('))));
    }
  });

  test('Settings totals do not request ordered WAL lists', () {
    final provider = File('lib/providers/sync_provider.dart').readAsStringSync();
    final getter = _block(provider, 'int get missingWalsInSeconds');
    expect(getter, contains('missingNonConversationSeconds'));
    expect(getter, isNot(contains(RegExp(r'\bmissingWals\b|\.sort\(|\.fold\('))));
    final settings = File('lib/pages/settings/device_settings.dart').readAsStringSync();
    expect(settings, contains('derivedWals.pendingMembers'));
  });
}
