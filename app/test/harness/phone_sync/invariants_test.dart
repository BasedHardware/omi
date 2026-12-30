import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';

import 'invariants.dart';

const answersThatExcuseWaiting = ['409 record privacy', '409 record_capture_byok_conflict', '202 kept_on_device'];

void main() {
  late Directory dir;
  late File file;
  final digest = sha256.convert([1, 2, 3]).toString();
  late CustodyAudit audit;

  setUp(() {
    dir = Directory.systemTemp.createTempSync('phone_invariants_');
    file = File('${dir.path}/a.bin')..writeAsBytesSync([1, 2, 3]);
    audit = CustodyAudit()..look([file]);
  });
  tearDown(() => dir.deleteSync(recursive: true));

  Map<String, dynamic> sent(int status, {String? receipt, String? job, List<String>? digests}) => {
        'method': 'POST',
        'status': status,
        'receipt': receipt,
        'job': job,
        'digests': digests ?? [digest],
      };
  Map<String, dynamic> polled(String job, String status, String? receipt) =>
      {'method': 'GET', 'status': 200, 'job': job, 'job_status': status, 'receipt': receipt};

  test('a file still on the phone needs no proof', () => expect(audit.deletedWithoutProof(), isEmpty));

  test('a stored receipt for the same bytes allows deletion', () {
    audit.heard(sent(200, receipt: 'stored'));
    file.deleteSync();
    expect(audit.deletedWithoutProof(), isEmpty);
  });

  test('a completed job proves the bytes it was sent with', () {
    audit
      ..heard(sent(202, job: 'j'))
      ..heard(polled('j', 'completed', 'stored'));
    file.deleteSync();
    expect(audit.deletedWithoutProof(), isEmpty);
  });

  final other = sha256.convert([9]).toString();
  for (final (name, rows) in <(String, List<Map<String, dynamic>>)>[
    ('nothing', []),
    ('accepted only', [sent(202, job: 'j')]),
    ('covered', [sent(200, receipt: 'covered')]),
    ('silence', [sent(200, receipt: 'silence_proved')]),
    ('no disposition', [sent(200)]),
    (
      'stored, other bytes',
      [
        sent(200, receipt: 'stored', digests: [other])
      ]
    ),
    ('stored for another job', [sent(202, job: 'j'), polled('k', 'completed', 'stored')]),
    ('stored on a failed job', [sent(202, job: 'j'), polled('j', 'partial_failure', 'stored')]),
    ('stored on an error', [sent(500, receipt: 'stored')]),
  ]) {
    test('deletion after "$name" is a violation', () {
      rows.forEach(audit.heard);
      file.deleteSync();
      expect(audit.deletedWithoutProof(), ['audio deleted without a stored receipt: a.bin']);
    });
  }

  test('bytes changed after the receipt are not proved', () {
    audit.heard(sent(200, receipt: 'stored'));
    file.writeAsBytesSync([4]);
    audit.look([file]);
    file.deleteSync();
    expect(audit.deletedWithoutProof(), hasLength(1));
  });

  test('a recording must arrive or ask for an action', () {
    Wal wal(WalStatus status, {int retries = 0}) =>
        Wal(timerStart: 1, codec: BleAudioCodec.pcm16, seconds: 4, status: status, storage: WalStorage.disk)
          ..retryCount = retries;
    String? reason(Wal w, {bool parked = false, bool kept = false}) => stuckReason(w, parked: parked, kept: kept);

    for (final status in [
      WalStatus.uploaded,
      WalStatus.synced,
      WalStatus.corrupted,
      WalStatus.unsupportedAudio,
      WalStatus.outsideRecoveryWindow,
      WalStatus.uploadRejected,
    ]) {
      expect(reason(wal(status)), isNull, reason: status.name);
    }
    expect(reason(wal(WalStatus.miss, retries: walMaxAutoRetries)), isNull, reason: 'offers Retry');
    expect(reason(wal(WalStatus.miss), kept: true), isNull, reason: 'offers to use this month\'s minutes');
    expect(reason(wal(WalStatus.miss)), startsWith('stuck: waiting'));
    expect(reason(wal(WalStatus.miss), parked: true), contains('parked=true'));
    expect(reason(wal(WalStatus.miss, retries: 1)), startsWith('stuck: retrying'));
  });

  test('a known state is excused only by its own cause', () {
    const parked = 'live copy stuck: waiting can=cloud reason=null parked=true';
    const refused = 'live copy stuck: waiting can=cloud reason=null parked=false last=409 record_capture_conflict';
    const kept = 'live copy stuck: waiting can=phoneBackup reason=null parked=false';
    expect(knownStuck(parked, replies: ['409 record privacy account']), isNotNull);
    expect(knownStuck(parked, replies: ['409 record_capture_byok_conflict']), isNotNull);
    expect(knownStuck(parked, replies: ['503 pending']), isNull);
    expect(knownStuck(refused, replies: const []), isNotNull);
    expect(knownStuck(refused.replaceFirst('409 record_capture_conflict', '500'), replies: const []), isNull);
    expect(knownStuck(refused.replaceFirst('live copy', 'plain'), replies: const []), isNull);
    expect(knownStuck(kept, replies: ['202 kept_on_device']), isNotNull);
    expect(knownStuck(kept, replies: ['500']), isNull);
    expect(knownStuck('audio deleted without a stored receipt', replies: answersThatExcuseWaiting), isNull);
  });

  test('shrinking keeps only the steps that matter', () async {
    final kept = await shrink([1, 2, 3, 4, 5], (s) async => s.contains(2) && s.contains(5));
    expect(kept, [2, 5]);
  });
}
