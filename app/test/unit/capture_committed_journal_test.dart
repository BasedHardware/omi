import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/capture_committed_event.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/services/wals/capture_committed_journal.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';

const _owner = 'private-owner';
const _root = '11111111-2222-4333-8444-555555555555';
const _filename = 'audio_phone_pcm16_16000_1_100.bin';
const _sample = [3, 9];

AudioCustodyEvent _manifest(List<(int, List<int>)> frames,
    {String? session = 'recording', int epoch = 2, String owner = _owner}) {
  final wire = jsonDecode(File('test/fixtures/listen_audio_custody.json').readAsStringSync()) as Map<String, dynamic>;
  wire.remove('client_session_id');
  wire['recording_session_id'] = session;
  final receipt = wire['receipt'] as Map<String, dynamic>;
  for (final key in ['path', 'manifest_path']) {
    final parts = (receipt[key] as String).split('/');
    parts[1] = owner;
    receipt[key] = parts.join('/');
  }
  wire['frames'] = [
    for (final (index, (ordinal, payload)) in frames.indexed)
      <String, dynamic>{
        'sequence': index,
        'byte_offset': index * _sample.length,
        'bytes': payload.length,
        'samples': 1,
        'start': 100.0,
        'gap_before': false,
        'sha256': sha256.convert(payload).toString(),
        'source': <String, dynamic>{'capture_root': _root, 'clock_epoch': epoch, 'source_frame': ordinal},
      },
  ];
  return AudioCustodyEvent.parse(wire)!;
}

CaptureCommittedEvent _range({AudioCustodyEvent? audio, int start = 7, int end = 8}) => CaptureCommittedEvent.parse({
      'type': 'capture_committed',
      'conversation_id': 'conversation',
      'capture_root': _root,
      'channel': 'mono',
      'clock_epoch': '2',
      'recording_session_id': 'recording',
      'source_start': start,
      'source_end': end,
      if (audio != null) 'audio_custody': audio.toJson(),
    }) as CaptureCommittedEvent;

Wal _wal({int start = 7, int count = 1}) => Wal(
      timerStart: 100,
      codec: BleAudioCodec.pcm16,
      storage: WalStorage.disk,
      status: WalStatus.miss,
      sampleRate: 16000,
      seconds: 1,
      totalFrames: count,
      ownerUid: _owner,
      captureRoot: _root,
      sourceFrameStart: start,
      sourceClockEpoch: 2,
      recordingSessionId: 'recording',
      device: 'phone',
      filePath: _filename,
    );

class _SpyFile implements File {
  _SpyFile(
    this._real, {
    void Function(String path)? onStat,
    void Function(String path)? onExists,
    void Function(String path)? onReadAsString,
    void Function(String path)? onOpenRead,
  })  : _onStat = onStat,
        _onExists = onExists,
        _onReadAsString = onReadAsString,
        _onOpenRead = onOpenRead;

  final File _real;
  final void Function(String path)? _onStat;
  final void Function(String path)? _onExists;
  final void Function(String path)? _onReadAsString;
  final void Function(String path)? _onOpenRead;

  @override
  String get path => _real.path;

  @override
  Directory get parent => _real.parent;

  @override
  Future<FileStat> stat() {
    _onStat?.call(_real.path);
    return _real.stat();
  }

  @override
  Future<bool> exists() {
    _onExists?.call(_real.path);
    return _real.exists();
  }

  @override
  Future<String> readAsString({Encoding encoding = utf8}) {
    _onReadAsString?.call(_real.path);
    return _real.readAsString(encoding: encoding);
  }

  @override
  Stream<List<int>> openRead([int? start, int? end]) {
    _onOpenRead?.call(_real.path);
    return _real.openRead(start, end);
  }

  @override
  Future<RandomAccessFile> open({FileMode mode = FileMode.read}) => _real.open(mode: mode);

  @override
  Future<File> writeAsString(
    String contents, {
    FileMode mode = FileMode.write,
    Encoding encoding = utf8,
    bool flush = false,
  }) =>
      _real.writeAsString(contents, mode: mode, encoding: encoding, flush: flush);

  @override
  Future<File> rename(String newPath) => _real.rename(newPath);

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<T> _runWithFileSpy<T>(
  Future<T> Function() action, {
  required File Function(String path, File real) wrap,
}) {
  final outer = Zone.current;
  return IOOverrides.runZoned(
    action,
    createDirectory: (path) => outer.run(() => Directory(path)),
    createFile: (path) {
      final real = outer.run(() => File(path));
      return wrap(path, real);
    },
    stat: (path) => outer.run(() => FileStat.stat(path)),
    statSync: (path) => outer.run(() => FileStat.statSync(path)),
    fseGetType: (path, followLinks) => outer.run(() => FileSystemEntity.type(path, followLinks: followLinks)),
    fseGetTypeSync: (path, followLinks) => outer.run(() => FileSystemEntity.typeSync(path, followLinks: followLinks)),
  );
}

void main() {
  late Directory directory;
  late File localFile;
  late String journalStem;
  late CaptureCommittedJournal journal;
  CaptureCommittedJournal restart({int? budget}) => budget == null
      ? CaptureCommittedJournal(() async => directory)
      : CaptureCommittedJournal(() async => directory, maxEvidenceBytes: budget);

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('capture-committed-journal');
    journalStem = '${directory.path}/capture_committed_${sha256.convert(utf8.encode(_owner))}';
    localFile = File('${directory.path}/$_filename');
    await localFile.writeAsBytes(encodeWalFrames([_sample]));
    journal = restart();
  });
  tearDown(() => directory.delete(recursive: true));

  test('disk audit compares exact payload bytes, including order and file identity', () async {
    const second = [2, 4, 6];
    final wal = _wal(count: 2)..filePath = '/previous-container/$_filename';
    await journal.record(_owner, _manifest([(7, _sample), (8, second)]));
    final bytes = encodeWalFrames([_sample, second]);
    await localFile.writeAsBytes(bytes);
    expect(await journal.evaluate(_owner, wal), (covered: true, audited: true));
    expect(await restart().covers(_owner, wal), isTrue);
    await localFile.writeAsBytes(encodeWalFrames([second, _sample]));
    expect(await journal.evaluate(_owner, wal), (covered: true, audited: false));
    expect(await journal.covers(_owner, wal), isFalse);
    wal.fileSha256 = sha256.convert(bytes).toString();
    expect(await journal.evaluate(_owner, wal), (covered: true, audited: null));
    await localFile.writeAsBytes(bytes);
    expect(await journal.covers(_owner, wal), isTrue);
  });

  test('a valid prefix with malformed framing cannot pass the audit', () async {
    final wal = _wal();
    await journal.record(_owner, _manifest([(7, _sample)]));
    final bytes = encodeWalFrames([_sample]);
    for (final invalid in [
      bytes.sublist(0, bytes.length - 1),
      [...bytes, 1],
      [...bytes, 4, 0, 0, 0, 9],
      [...bytes, ...bytes],
      [...bytes, 0, 0, 0, 0],
      [255, 255, 255, 255, ..._sample],
    ]) {
      await localFile.writeAsBytes(invalid);
      expect(await journal.evaluate(_owner, wal), (covered: true, audited: null));
      expect(await journal.covers(_owner, wal), isFalse);
    }
    await localFile.delete();
    expect(await journal.covers(_owner, wal), isFalse);
  });

  test('legacy range journal stays readable and only the explicit intersection proves custody', () async {
    final legacy = File('$journalStem.json');
    final bytes = jsonEncode([_range(end: 9).toJson()]);
    await legacy.writeAsString(bytes);
    await journal.record(_owner, _range(end: 9));
    final wal = _wal();
    expect(await journal.covers(_owner, wal), isFalse);
    await journal.record(_owner, _range(end: 9, audio: _manifest([(7, _sample)])));
    expect(await restart().covers(_owner, wal), isTrue);
    for (final start in [8, 9]) {
      expect(await journal.covers(_owner, _wal(start: start)), isFalse);
    }
    expect(await legacy.readAsString(), bytes);
    final inventory = await captureRecordingInventory(
        documents: directory.path, phoneSeconds: 100, currentOwner: _owner, memoryBuckets: {});
    final bucket = (inventory['buckets'] as Map)['capture_committed'] as Map;
    expect(bucket['readable_source_files'], 2);
    expect(bucket['by_owner_class'], {'current': 2});
    expect(jsonEncode(inventory), isNot(contains(_owner)));
  });

  test('ranges union within identity, with gaps and foreign or ineligible rows fenced', () async {
    final wal = _wal(count: 3);
    await localFile.writeAsBytes(encodeWalFrames(List.filled(3, _sample)));
    await Future.wait([
      journal.record(_owner, _manifest([(7, _sample)])),
      restart().record(_owner, _manifest([(9, _sample)])),
    ]);
    await journal.record(_owner, _manifest([(8, _sample)], session: 'other'));
    await journal.record(_owner, _manifest([(8, _sample)], epoch: 3));
    await journal.record(_owner, _manifest([(8, _sample)], owner: 'other'));
    expect(await journal.evaluate(_owner, wal), (covered: false, audited: null));
    await journal.record(_owner, _manifest([(8, _sample), (9, _sample)]));
    expect(await journal.evaluate(_owner, wal), (covered: true, audited: true));
    expect(await journal.covers('other', wal), isFalse);
    for (final ineligible in [
      _wal(count: 3)..holdForUser = true,
      _wal(count: 3)..onDeviceOnly = true,
      _wal(count: 3)..isSyncing = true,
      _wal(count: 3)..channel = 2,
      _wal(count: 3)..status = WalStatus.uploaded,
      _wal(count: 3)..storage = WalStorage.sdcard,
      _wal(count: 3)..recordingSessionId = 'different',
    ]) {
      expect(await journal.covers(_owner, ineligible), isFalse);
    }
  });

  test('server rollover binds both kinds of receipt to the original phone session after restart', () async {
    final wire = _manifest([(7, _sample)]).toJson()..['client_session_id'] = 'phone-session';
    final rolled = AudioCustodyEvent.parse(wire)!;
    final wal = _wal()..recordingSessionId = 'phone-session';
    await journal.record(_owner, _range(audio: rolled), recordingSessionId: 'different-socket');
    expect(await restart().covers(_owner, wal), isFalse);
    await journal.record(_owner, _range(audio: rolled), recordingSessionId: 'phone-session');
    expect(await restart().covers(_owner, wal), isTrue);
    expect(await restart().covers(_owner, _wal()), isFalse);
  });

  test('shadow file or journal changes invalidate a previously matching disk audit', () async {
    final wal = _wal();
    await journal.record(_owner, _manifest([(7, _sample)]));
    expect((await journal.evaluate(_owner, wal, shadow: true)).audited, isTrue);
    expect((await journal.evaluate(_owner, wal, shadow: true)).audited, isTrue);
    await localFile.writeAsBytes(encodeWalFrames([
      [9, 9, 9]
    ]));
    expect((await journal.evaluate(_owner, wal, shadow: true)).audited, isFalse);
    await localFile.writeAsBytes(encodeWalFrames([_sample]));
    expect((await journal.evaluate(_owner, wal, shadow: true)).audited, isTrue);
    await journal.record(
        _owner,
        _manifest([
          (7, [8, 8])
        ]));
    expect(await journal.evaluate(_owner, wal, shadow: true), (covered: false, audited: false));
  });

  test('socket recording session scopes an unbound receipt across restart', () async {
    final unbound = _manifest([(7, _sample)], session: null);
    await journal.record(_owner, unbound);
    expect(await restart().covers(_owner, _wal()), isFalse);
    expect(await restart().covers(_owner, _wal()..recordingSessionId = null), isTrue);
    await journal.record(_owner, unbound, recordingSessionId: 'other');
    expect(await restart().covers(_owner, _wal()), isFalse);
    await journal.record(_owner, _manifest([(7, _sample)]), recordingSessionId: 'other');
    expect(await restart().covers(_owner, _wal()), isFalse);
    await journal.record(_owner, unbound, recordingSessionId: 'recording');
    expect(await restart().covers(_owner, _wal()), isTrue);
  });

  test('contradictory packets within a single manifest fence that ordinal across replay', () async {
    await journal.record(_owner, _manifest([(7, _sample)]));
    await journal.record(
        _owner,
        _manifest([
          (7, _sample),
          (7, [2, 5])
        ]));
    expect(await restart().covers(_owner, _wal()), isFalse);
  });
  test('a conflict survives duplicate replay, eviction and restart', () async {
    // Fit the first two wire receipts, then force rotation with the third.
    final budget = 2 *
        (utf8
                .encode(jsonEncode([
                  null,
                  _manifest([(7, _sample)]).toJson()
                ]))
                .length +
            1);
    journal = restart(budget: budget);
    final original = _manifest([(7, _sample)]);
    await journal.record(_owner, original);
    expect(await journal.covers(_owner, _wal()), isTrue);
    final copy = restart(budget: budget);
    expect(await copy.covers(_owner, _wal()), isTrue);
    await journal.record(
        _owner,
        _manifest([
          (7, [2, 5])
        ]));
    expect(await copy.evaluate(_owner, _wal()), (covered: false, audited: false));
    await journal.record(_owner, original);
    expect(await restart(budget: budget).covers(_owner, _wal()), isFalse);

    await journal.record(_owner, _manifest([(8, _sample), (9, _sample)])); // Rotates and fences ordinal 7.
    final reopened = restart(budget: budget);
    expect(await reopened.covers(_owner, _wal(start: 8)), isTrue);
    await reopened.record(_owner, original);
    expect(await reopened.covers(_owner, _wal()), isFalse);
    expect(await reopened.covers(_owner, _wal(start: 9)), isTrue);
  });

  test('a torn journal or mismatched on-disk owner invalidates cached proof', () async {
    await journal.record(_owner, _manifest([(7, _sample)]));
    final log = File('$journalStem.jsonl');
    final complete = await log.readAsString();
    await log.writeAsString('$complete[', flush: true);
    expect(await journal.evaluate(_owner, _wal()), (covered: false, audited: null));
    expect(await restart().covers(_owner, _wal()), isFalse);
    await expectLater(restart().record(_owner, _manifest([(7, _sample)])), throwsFormatException);
    expect(await log.readAsString(), '$complete[');
    await log.writeAsString(complete.replaceFirst(sha256.convert(utf8.encode(_owner)).toString(), 'foreign-owner'));
    expect(await restart().covers(_owner, _wal()), isFalse);
  });

  test('in-memory audit validates count and bytes before coverage can release', () async {
    final wal = _wal()
      ..storage = WalStorage.mem
      ..filePath = null
      ..data = [_sample];
    await journal.record(_owner, _manifest([(7, _sample)]));
    expect(await journal.evaluate(_owner, wal), (covered: true, audited: true));
    wal.data = [
      [3, 8]
    ];
    expect(await journal.evaluate(_owner, wal), (covered: true, audited: false));
    wal.data = [
      [3, 265]
    ];
    expect(await journal.evaluate(_owner, wal), (covered: true, audited: null));
    wal.data = [_sample, _sample];
    expect(await journal.evaluate(_owner, wal), (covered: true, audited: null));
  });

  test('evaluateBatch performs O(1) journal stats/reads across 600 WALs when journal is absent or empty', () async {
    final wals = List<Wal>.generate(
      600,
      (i) => _wal(start: 100 + i)
        ..captureRoot = '11111111-2222-4333-8444-${i.toString().padLeft(12, '0')}'
        ..filePath = 'audio_phone_pcm16_16000_1_${100 + i}.bin',
    );
    final journalPath = '$journalStem.jsonl';
    final tmpPath = '$journalStem.jsonl.tmp';

    var statCalls = 0;
    var tmpExistsCalls = 0;
    var readCalls = 0;

    Future<T> traceJournalIo<T>(Future<T> Function() action) => _runWithFileSpy(
          action,
          wrap: (path, real) {
            if (path != journalPath && path != tmpPath) return real;
            return _SpyFile(
              real,
              onStat: (p) {
                if (p == journalPath) statCalls++;
              },
              onExists: (p) {
                if (p == tmpPath) tmpExistsCalls++;
              },
              onReadAsString: (p) {
                if (p == journalPath) readCalls++;
              },
            );
          },
        );

    // Absent journal: single stat + single .tmp exists for all 600 candidates.
    final absentDecisions = await traceJournalIo(() => journal.evaluateBatch(_owner, wals));
    expect(absentDecisions, hasLength(600));
    expect(absentDecisions.every((d) => d == (covered: false, audited: null)), isTrue);
    expect(statCalls, 1);
    expect(tmpExistsCalls, 1);
    expect(readCalls, 0);

    // Existing journal with empty proof streams (transcript-only receipt): still O(1).
    await journal.record(_owner, _range(end: 9));
    statCalls = 0;
    tmpExistsCalls = 0;
    readCalls = 0;
    final warmEmptyDecisions = await traceJournalIo(() => journal.evaluateBatch(_owner, wals));
    expect(warmEmptyDecisions, hasLength(600));
    expect(warmEmptyDecisions.every((d) => d == (covered: false, audited: null)), isTrue);
    expect(statCalls, 1);
    expect(tmpExistsCalls, 1);
    expect(readCalls, 0);

    // Cold read of empty-streams journal on a fresh instance: single read + 2 stats (before/after read).
    statCalls = 0;
    tmpExistsCalls = 0;
    readCalls = 0;
    final coldJournal = restart();
    final coldEmptyDecisions = await traceJournalIo(() => coldJournal.evaluateBatch(_owner, wals));
    expect(coldEmptyDecisions, hasLength(600));
    expect(coldEmptyDecisions.every((d) => d == (covered: false, audited: null)), isTrue);
    expect(statCalls, 2);
    expect(tmpExistsCalls, 1);
    expect(readCalls, 1);
  });

  test('evaluateBatch matches evaluate() across 600 mixed WALs with O(1) journal I/O', () async {
    const mismatchPayload = [9, 9, 9];
    await journal.record(_owner, _manifest([(7, _sample), (8, _sample), (9, _sample), (10, _sample)]));

    final matchingFile = File('${directory.path}/wal_match.bin');
    await matchingFile.writeAsBytes(encodeWalFrames([_sample]));
    final mismatchFile = File('${directory.path}/wal_mismatch.bin');
    await mismatchFile.writeAsBytes(encodeWalFrames([mismatchPayload]));
    final memWal = _wal(start: 10)
      ..storage = WalStorage.mem
      ..filePath = null
      ..data = [_sample];

    final wals = <Wal>[
      _wal(start: 7)..filePath = 'wal_match.bin', // covered + audited true
      _wal(start: 8)..filePath = 'wal_mismatch.bin', // covered + audited false
      _wal(start: 9)..filePath = 'wal_missing.bin', // covered + audited null (missing file)
      memWal, // in-memory covered + audited true
      _wal(start: 7)..holdForUser = true, // ineligible
      _wal(start: 7)..recordingSessionId = 'different', // uncovered session, audited null
      _wal(start: 100)..filePath = 'wal_match.bin', // same stream, uncovered ordinal
      for (var i = 0; i < 593; i++)
        _wal(start: 200 + i)
          ..captureRoot = '22222222-2222-4333-8444-${i.toString().padLeft(12, '0')}'
          ..filePath = 'backlog_$i.bin',
    ];
    expect(wals, hasLength(600));

    final journalPath = '$journalStem.jsonl';
    final tmpPath = '$journalStem.jsonl.tmp';

    for (final shadow in [false, true]) {
      final expected = [
        for (final wal in wals) await journal.evaluate(_owner, wal, shadow: shadow),
      ];
      var statCalls = 0;
      var tmpExistsCalls = 0;
      var readCalls = 0;
      final batchJournal = restart();
      final actual = await _runWithFileSpy(
        () async {
          expect(await FileSystemEntity.type(matchingFile.path, followLinks: false), FileSystemEntityType.file);
          return batchJournal.evaluateBatch(_owner, wals, shadow: shadow);
        },
        wrap: (path, real) {
          if (path != journalPath && path != tmpPath) return real;
          return _SpyFile(
            real,
            onStat: (p) {
              if (p == journalPath) statCalls++;
            },
            onExists: (p) {
              if (p == tmpPath) tmpExistsCalls++;
            },
            onReadAsString: (p) {
              if (p == journalPath) readCalls++;
            },
          );
        },
      );
      expect(actual, expected, reason: 'shadow=$shadow batch decisions must match per-WAL evaluate()');
      expect(actual[0], (covered: true, audited: true));
      expect(actual[1], (covered: true, audited: false));
      expect(actual[2], (covered: true, audited: null));
      expect(actual[3], (covered: true, audited: true));
      expect(actual[4], (covered: false, audited: null));
      expect(actual[5], (covered: false, audited: null));
      expect(actual[6], (covered: false, audited: null));
      expect(statCalls, 2, reason: 'cold batch read should stat journal only for read verification');
      expect(tmpExistsCalls, 1, reason: 'batch should check .tmp only once');
      expect(readCalls, 1, reason: 'batch should read journal only once');
    }
  });

  test('evaluateBatch enforces interrupted .tmp and foreign journal edits on every pass', () async {
    await journal.record(_owner, _manifest([(7, _sample), (8, _sample)]));
    final wals = [_wal(start: 7), _wal(start: 8)];
    expect(
      await journal.evaluateBatch(_owner, wals),
      [(covered: true, audited: true), (covered: true, audited: true)],
    );

    // Interrupted .tmp replacement fails closed on the next pass (no stale cross-pass cache).
    final tmp = File('$journalStem.jsonl.tmp');
    await tmp.writeAsString('partial', flush: true);
    expect(
      await journal.evaluateBatch(_owner, wals),
      [(covered: false, audited: null), (covered: false, audited: null)],
    );
    await tmp.delete();
    expect(
      await journal.evaluateBatch(_owner, wals),
      [(covered: true, audited: true), (covered: true, audited: true)],
    );

    // Foreign modification to the journal on disk invalidates the cached proof on the next pass.
    final log = File('$journalStem.jsonl');
    final complete = await log.readAsString();
    await log.writeAsString('$complete[', flush: true);
    expect(
      await journal.evaluateBatch(_owner, wals),
      [(covered: false, audited: null), (covered: false, audited: null)],
    );

    // Foreign owner hash header also fails closed.
    await log.writeAsString(
      complete.replaceFirst(sha256.convert(utf8.encode(_owner)).toString(), 'foreign-owner'),
      flush: true,
    );
    expect(
      await journal.evaluateBatch(_owner, wals),
      [(covered: false, audited: null), (covered: false, audited: null)],
    );
  });

  test('evaluateBatch honors shouldContinue cancellation mid-batch without auditing remaining WALs', () async {
    await journal.record(_owner, _manifest([for (var i = 0; i < 5; i++) (7 + i, _sample)]));
    final wals = <Wal>[];
    for (var i = 0; i < 5; i++) {
      final name = 'cancel_$i.bin';
      await File('${directory.path}/$name').writeAsBytes(encodeWalFrames([_sample]));
      wals.add(_wal(start: 7 + i)..filePath = name);
    }

    // Immediate cancellation performs zero journal stats.
    var statCalls = 0;
    final cancelledBeforeStart = await _runWithFileSpy(
      () => journal.evaluateBatch(_owner, wals, shouldContinue: () => false),
      wrap: (path, real) {
        if (path != '$journalStem.jsonl') return real;
        return _SpyFile(real, onStat: (_) => statCalls++);
      },
    );
    expect(cancelledBeforeStart, isEmpty);
    expect(statCalls, 0);

    // Mid-batch cancellation after auditing 2 WALs stops before touching WALs 2..4.
    var active = true;
    final opened = <String>[];
    final partial = await _runWithFileSpy(
      () => journal.evaluateBatch(_owner, wals, shouldContinue: () => active),
      wrap: (path, real) {
        if (!path.endsWith('.bin')) return real;
        return _SpyFile(
          real,
          onOpenRead: (p) {
            opened.add(p.split('/').last);
            if (opened.length == 2) active = false;
          },
        );
      },
    );
    expect(partial, [(covered: true, audited: true), (covered: true, audited: true)]);
    expect(opened, ['cancel_0.bin', 'cancel_1.bin']);
  });

  test('evaluateBatch fails closed on WAL mutation during audit and serializes concurrent record()', () async {
    await journal.record(_owner, _manifest([(7, _sample), (8, _sample), (9, _sample)]));
    final wals = <Wal>[];
    for (var i = 0; i < 3; i++) {
      final name = 'mutate_$i.bin';
      await File('${directory.path}/$name').writeAsBytes(encodeWalFrames([_sample]));
      wals.add(_wal(start: 7 + i)..filePath = name);
    }

    final opened = <String>[];
    final decisions = await _runWithFileSpy(
      () => journal.evaluateBatch(_owner, wals),
      wrap: (path, real) {
        if (!path.endsWith('.bin')) return real;
        return _SpyFile(
          real,
          onOpenRead: (p) {
            final name = p.split('/').last;
            opened.add(name);
            if (name == 'mutate_0.bin') {
              // Mutate the currently audited WAL AND the next WAL before it is audited.
              wals[0].isSyncing = true;
              wals[1].holdForUser = true;
            }
          },
        );
      },
    );
    expect(decisions, [
      (covered: false, audited: null), // post-audit identity revalidation failed closed
      (covered: false, audited: null), // pre-audit identity revalidation skipped audit
      (covered: true, audited: true), // untouched sibling succeeded
    ]);
    expect(opened, ['mutate_0.bin', 'mutate_2.bin']);

    // Concurrent record() waits cleanly behind evaluateBatch() without dropping receipts.
    const wal10Name = 'mutate_10.bin';
    await File('${directory.path}/$wal10Name').writeAsBytes(encodeWalFrames([_sample]));
    final wal10 = _wal(start: 10)..filePath = wal10Name;
    final batchFuture = journal.evaluateBatch(_owner, [wals[2], wal10]);
    final recordFuture = journal.record(_owner, _manifest([(10, _sample)]));
    final (batchResult, recordedIntervals) = await (batchFuture, recordFuture).wait;
    expect(batchResult[0], (covered: true, audited: true));
    expect(recordedIntervals, hasLength(1));
    expect(await journal.evaluateBatch(_owner, [wal10]), [(covered: true, audited: true)]);
  });
}
