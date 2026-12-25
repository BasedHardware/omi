import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Reads the firmware and the phone and Mac apps and compares every value one
/// side writes and another reads. Fails when a side renames, renumbers or stops
/// sending one.
String _read(String path) => File('../$path').readAsStringSync();

/// All sources under [dir], comments removed.
String _tree(String dir, String extension) => Directory('../$dir')
    .listSync(recursive: true)
    .whereType<File>()
    .where((file) => file.path.endsWith(extension))
    .map((file) => file.readAsStringSync().replaceAll(RegExp(r'//.*|/\*[\s\S]*?\*/'), ''))
    .join('\n');

int _number(String source, String pattern) {
  final match = RegExp(pattern).firstMatch(source);
  if (match == null) fail('not found: $pattern');
  return int.parse(match[1]!);
}

int _cDefine(String source, String name) => _number(source, '#define $name\\s+(0x[0-9A-Fa-f]+|[0-9]+)U?\\b');
int _dart(String source, String name) => _number(source, 'int $name\\s*=\\s*(0x[0-9A-Fa-f]+|[0-9]+);');

/// Every full UUID in [source], lower case.
Set<String> _uuids(String source) => {
      for (final m in RegExp(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', caseSensitive: false).allMatches(source))
        m[0]!.toLowerCase(),
      for (final m in RegExp(
              r'UUID_128_ENCODE\(\s*0x([0-9a-f]+),\s*0x([0-9a-f]+),\s*0x([0-9a-f]+),\s*0x([0-9a-f]+),\s*0x([0-9a-f]+)\)',
              caseSensitive: false)
          .allMatches(source))
        [
          for (final (i, width) in const [8, 4, 4, 4, 12].indexed) m[i + 1]!.padLeft(width, '0')
        ].join('-').toLowerCase(),
    };

void main() {
  final firmware = _tree('omi/firmware/omi/src', '.c');
  final storage = _read('omi/firmware/omi/src/lib/core/storage.c');
  final custody = _read('omi/firmware/omi/src/lib/core/custody.h');
  final ring = _read('app/lib/services/devices/ring_protocol.dart');
  final connection = _read('app/lib/services/devices/connectors/omi_connection.dart');
  final models = _read('app/lib/services/devices/models.dart');

  test('storage commands, replies and statuses have the same numbers on both sides', () {
    const pairs = {
      'CMD_STOP_SYNC': 'cmdStop',
      'CMD_RING_INFO': 'cmdInfo',
      'CMD_RING_READ': 'cmdRead',
      'CMD_RING_ADVANCE': 'cmdAdvance',
      'CMD_RING_CLEAR': 'cmdClear',
      'CMD_CUSTODY_ENABLE': 'cmdCustodyEnable',
      'CMD_RING_ADVANCE_ID': 'cmdAdvanceId',
      'NOTIFY_ACK': 'notifyAck',
      'NOTIFY_INFO': 'notifyInfo',
      'NOTIFY_DATA': 'notifyData',
      'NOTIFY_DONE': 'notifyDone',
      'NOTIFY_READ_BEGIN': 'notifyReadBegin',
      'NOTIFY_LIVE_MARK': 'notifyLiveMark',
      'INVALID_COMMAND': 'ackInvalidCommand',
      'SEQ_OUT_OF_RANGE': 'ackSeqOutOfRange',
      'RING_ID_MISMATCH': 'ackRingIdMismatch',
    };
    pairs.forEach((c, dart) => expect(_cDefine(storage, c), _dart(ring, dart), reason: '$c / $dart'));

    // A command or reply the firmware gains must be added to the app and above.
    final wire = RegExp(r'#define ((?:CMD|NOTIFY)_\w+) 0x').allMatches(storage).map((m) => m[1]).toSet();
    expect(wire.difference(pairs.keys.toSet()), isEmpty);
  });

  test('capability bits, record flags and sizes agree', () {
    expect(_cDefine(custody, 'OMI_CAP_APP_ACK_RECLAIM'), _dart(ring, 'capAppAckReclaim'));
    expect(_cDefine(custody, 'OMI_CAP_LIVE_PERSIST'), _dart(ring, 'capLivePersist'));
    expect(_cDefine(custody, 'OMI_CAP_ADVANCE_IDEMPOTENT'), _dart(ring, 'capAdvanceIdempotent'));
    expect(_cDefine(custody, 'OMI_CAP_RING_ID'), _dart(ring, 'capRingId'));
    expect(_cDefine(custody, 'OMI_CUSTODY_VERSION'), _dart(ring, 'custodyContractVersion'));
    expect(_cDefine(custody, 'OMI_TS_FLAG_UPTIME'), _dart(ring, 'recordTimestampUptimeFlag'));
    expect(_cDefine(custody, 'OMI_TS_MIN_UTC'), _dart(ring, 'minRecordTimestamp'));
    final sd = _read('omi/firmware/omi/src/lib/core/sd_card.h');
    expect(_cDefine(sd, 'RAW_AUDIO_TIMESTAMP_BYTES'), _dart(ring, 'timestampBytes'));
    expect(_cDefine(sd, 'RAW_AUDIO_TIMESTAMP_BYTES') + _cDefine(sd, 'MAX_WRITE_SIZE'), _dart(ring, 'recordSize'));
  });

  test('a feature bit means the same thing to the firmware and the apps', () {
    String words(String name) => name.replaceAll('_', '').toLowerCase();
    Map<int, String> bits(String source, String pattern) =>
        {for (final m in RegExp(pattern).allMatches(source)) int.parse(m[2]!): words(m[1]!)};
    final written = bits(_read('omi/firmware/omi/src/lib/core/features.h'), r'OMI_FEATURE_(\w+) = \(1 << (\d+)\)');
    final phone = bits(_read('app/lib/services/devices.dart'), r'int (\w+) = 1 << (\d+);');
    final mac = bits(_read('desktop/macos/Desktop/Sources/Bluetooth/DeviceType.swift'),
        r'let (\w+) = OmiFeatures\(rawValue: 1 << (\d+)\)');
    // Bit 9 was Wi-Fi sync, removed from the firmware and since given to the
    // device name. Only a Mac preview reads it.
    expect(mac.remove(9), 'wifi');
    expect(phone, isNotEmpty);
    expect(mac, isNotEmpty);
    for (final read in [phone, mac]) {
      read.forEach((bit, name) => expect(written[bit], name, reason: 'bit $bit'));
    }
  });

  test('every pendant characteristic an app uses exists in the firmware', () {
    final served = _uuids(firmware);
    final phone = _uuids(connection).union(_uuids(models));
    final mac = _uuids(_read('desktop/macos/Desktop/Sources/Bluetooth/DeviceUUIDs.swift'));
    // Omi Glass camera, and Wi-Fi sync, which no current firmware serves.
    const elsewhere = {
      '19b10005-e8f2-537e-4f6c-d104768a1214',
      '19b10006-e8f2-537e-4f6c-d104768a1214',
      '30295783-4301-eabd-2904-2849adfeae43',
    };
    final used = {...phone, ...mac}.where((uuid) => RegExp('^(19b100|302957)').hasMatch(uuid)).toSet();
    expect(used.length, greaterThan(12));
    expect(used.difference(served).difference(elsewhere), isEmpty);
  });

  test('the phone sets the pendant clock on every way a link comes up', () {
    String body(String start) {
      final from = connection.indexOf(start);
      expect(from, isNonNegative, reason: start);
      return connection.substring(from, connection.indexOf('\n  }\n', from));
    }

    // Without it the pendant stores audio with a wrong date, or with none.
    expect(body('Future<void> connect('), contains('performSyncTime()'));
    expect(body('void onPhysicalConnectionEstablished()'), contains('_setClockAfterProbe()'));
    // Four little-endian bytes, copied as they are on a little-endian chip.
    expect(connection, matches(RegExp(r'setUint32\(0,[^;]*Endian\.little\)')));
    expect(_read('omi/firmware/omi/src/lib/core/transport.c'), contains('memcpy(&epoch_s, buf, sizeof(epoch_s));'));
  });

  test('every pendant setting survives a firmware update and is read back at boot', () {
    final saved = RegExp(r'settings_save_one\(\s*"omi/(\w+)"').allMatches(firmware).map((m) => m[1]!).toSet();
    expect(saved, containsAll(['muted', 'device_name', 'ever_synced_time']));
    final restored = {
      for (final m in RegExp(r'settings_name_steq\(name, "(\w+)"').allMatches(firmware)) m[1]!,
      for (final m in RegExp(r'strcmp\(name, "(\w+)"\)').allMatches(firmware)) m[1]!,
      if (firmware.contains('settings_load_subtree_direct("omi/boot_telemetry"')) 'boot_telemetry',
    };
    expect(saved.difference(restored), isEmpty);
    expect(_read('app/lib/pages/home/firmware_mixin.dart'), contains('eraseAppSettings: false'));
  });
}
