import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/native_batch_file_lock.dart';
import 'package:omi/services/wals/wal.dart';

void main() {
  test('native journal job handle is recovered as an uploaded WAL', () async {
    final directory = await Directory.systemTemp.createTemp(
      'native-batch-recover-',
    );
    addTearDown(() => directory.delete(recursive: true));
    const fileName = 'audio_omimobilebatch0123456789abcdef0123456789abcdef_opus_16000_1_fs320_1700000000.bin';
    final audio = File('${directory.path}/$fileName');
    final bytes = Uint8List.fromList([3, 0, 0, 0, 9, 8, 7]);
    await audio.writeAsBytes(bytes);
    await File('${audio.path}.batch-journal').writeAsString(
      jsonEncode({
        'timer_start': 1700000000,
        'codec': BleAudioCodec.opus.toString(),
        'channel': 1,
        'sample_rate': 16000,
        'status': 'uploaded',
        'storage': 'disk',
        'file_path': fileName,
        'seconds': 1,
        'device': 'omimobilebatch0123456789abcdef0123456789abcdef',
        'storage_total_bytes': bytes.length,
        'total_frames': 1,
        'frame_size': 320,
        'recording_session_id': 'session-a',
        'owner_uid': 'owner-a',
        'file_sha256': sha256.convert(bytes).toString(),
        'syncJobId': 'bp_native_job',
      }),
    );

    final recovered = await MobileBatchBuffer.recover(directory, []);
    expect(recovered, hasLength(1));
    expect(recovered.single.jobId, 'bp_native_job');
    expect(recovered.single.status, WalStatus.uploaded);
    expect(recovered.single.filePath, fileName);
  });

  test('same-process flock serializes two handles inside the same Dart process', () async {
    final directory = await Directory.systemTemp.createTemp(
      'native-batch-same-proc-lock-',
    );
    addTearDown(() => directory.delete(recursive: true));
    final audio = File(
      '${directory.path}/audio_omimobilebatch0123456789abcdef0123456789abcdef_opus_16000_1_fs160_1700000000.bin',
    );
    final first = await acquireNativeBatchFileLock(audio);
    var secondEntered = false;
    final contender = withNativeBatchFileLocks([audio], () async {
      secondEntered = true;
    });
    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(
      secondEntered,
      isFalse,
      reason: 'open-file-description flock(2) must serialize handles in the same process',
    );
    await first.release();
    await contender;
    expect(secondEntered, isTrue);

    // Budget lock also serializes against a held flock on .budget.lock.
    final budgetLockPath = '${directory.path}/.budget.lock';
    final heldBudget = NativeBatchFileLock.tryAcquireSync(budgetLockPath);
    expect(heldBudget, isNotNull);
    expect(NativeBatchFileLock.tryAcquireSync(budgetLockPath), isNull);
    heldBudget!.releaseSync();
    var budgetRan = false;
    withNativeBatchBudgetLockSync(directory, () {
      budgetRan = true;
      expect(NativeBatchFileLock.tryAcquireSync(budgetLockPath), isNull);
    }, forceForTesting: true);
    expect(budgetRan, isTrue);
    final reacquired = NativeBatchFileLock.tryAcquireSync(budgetLockPath);
    expect(reacquired, isNotNull);
    reacquired!.releaseSync();
  });

  test('MobileBatchBuffer.append holds .budget.lock across both writer open and subsequent frame writes', () async {
    final directory = await Directory.systemTemp.createTemp(
      'native-batch-append-budget-lock-',
    );
    addTearDown(() => directory.delete(recursive: true));
    final budgetLockPath = '${directory.path}/.budget.lock';
    final observedLockedDuringWrite = <bool>[];
    var openCount = 0;

    forceNativeBatchBudgetLockForTesting = true;
    addTearDown(() => forceNativeBatchBudgetLockForTesting = false);

    final buffer = MobileBatchBuffer(
      directory: directory,
      publish: (_) async {},
      openWriter: (file) {
        openCount++;
        // .budget.lock must already be held when creating/opening the writer.
        expect(NativeBatchFileLock.tryAcquireSync(budgetLockPath), isNull);
        return _InspectingRandomAccessFile(
          file.openSync(mode: FileMode.append),
          onWrite: () {
            observedLockedDuringWrite.add(
              NativeBatchFileLock.tryAcquireSync(budgetLockPath) == null,
            );
          },
        );
      },
    );

    final now = DateTime.utc(2026, 12, 27, 20, 0, 0);
    // Frame 1 opens a new writer and writes under .budget.lock.
    expect(
      buffer.append(
        [1, 2, 3, 4],
        uid: 'owner-a',
        codec: BleAudioCodec.opus,
        now: now,
        recordingSessionId: 'rec-1',
      ),
      isTrue,
    );
    // Frame 2 reuses the existing writer and must STILL hold .budget.lock across writeFromSync.
    expect(
      buffer.append(
        [5, 6, 7, 8],
        uid: 'owner-a',
        codec: BleAudioCodec.opus,
        now: now.add(const Duration(milliseconds: 20)),
        recordingSessionId: 'rec-1',
      ),
      isTrue,
    );
    expect(openCount, 1);
    expect(observedLockedDuringWrite, [true, true]);
    // Lock must be released once append() returns.
    final afterAppend = NativeBatchFileLock.tryAcquireSync(budgetLockPath);
    expect(afterAppend, isNotNull);
    afterAppend!.releaseSync();
    buffer.seal();
  });

  test('Dart recovery/upload flock serializes contenders across processes on the shared lock file', () async {
    final directory = await Directory.systemTemp.createTemp(
      'native-batch-lock-',
    );
    addTearDown(() => directory.delete(recursive: true));
    final audio = File(
      '${directory.path}/audio_omimobilebatch0123456789abcdef0123456789abcdef_opus_16000_1_fs320_1700000000.bin',
    );
    final lockFile = File('${audio.path}.lock');
    final readyFile = File('${directory.path}/locked');
    final helper = File('${directory.path}/holder.dart')..writeAsStringSync('''
import 'dart:async';
import 'dart:convert';
import 'dart:ffi';
import 'dart:io';

Pointer<Uint8> toCString(Pointer<Void> Function(int) malloc, String s) {
  final bytes = utf8.encode(s);
  final ptr = malloc(bytes.length + 1).cast<Uint8>();
  for (var i = 0; i < bytes.length; i++) {
    ptr[i] = bytes[i];
  }
  ptr[bytes.length] = 0;
  return ptr;
}

Future<void> main(List<String> args) async {
  final lib = DynamicLibrary.process();
  final malloc = lib.lookupFunction<Pointer<Void> Function(IntPtr), Pointer<Void> Function(int)>('malloc');
  final free = lib.lookupFunction<Void Function(Pointer<Void>), void Function(Pointer<Void>)>('free');
  final fopen = lib.lookupFunction<Pointer<Void> Function(Pointer<Uint8>, Pointer<Uint8>),
      Pointer<Void> Function(Pointer<Uint8>, Pointer<Uint8>)>('fopen');
  final fileno = lib.lookupFunction<Int32 Function(Pointer<Void>), int Function(Pointer<Void>)>('fileno');
  final flock = lib.lookupFunction<Int32 Function(Int32, Int32), int Function(int, int)>('flock');
  final fclose = lib.lookupFunction<Int32 Function(Pointer<Void>), int Function(Pointer<Void>)>('fclose');

  final pathPtr = toCString(malloc, args[0]);
  final modePtr = toCString(malloc, 'a+');
  final stream = fopen(pathPtr, modePtr);
  free(pathPtr.cast());
  free(modePtr.cast());
  if (stream == nullptr) exit(2);
  final fd = fileno(stream);
  if (flock(fd, 2) != 0) exit(3);
  await File(args[1]).create();
  await Future<void>.delayed(const Duration(milliseconds: 250));
  flock(fd, 8);
  fclose(stream);
}
''');
    var flutterRoot = File(Platform.resolvedExecutable).parent;
    while (flutterRoot.path != flutterRoot.parent.path &&
        !File('${flutterRoot.path}/bin/cache/dart-sdk/bin/dart').existsSync()) {
      flutterRoot = flutterRoot.parent;
    }
    final dart = File('${flutterRoot.path}/bin/cache/dart-sdk/bin/dart');
    final holder = await Process.start(dart.path, [
      helper.path,
      lockFile.path,
      readyFile.path,
    ]);
    addTearDown(() async => await holder.exitCode);
    while (!readyFile.existsSync()) {
      await Future<void>.delayed(const Duration(milliseconds: 5));
    }
    var entered = false;
    final contender = withNativeBatchFileLocks([audio], () async {
      entered = true;
    });
    await Future<void>.delayed(const Duration(milliseconds: 30));
    expect(entered, isFalse);
    await contender;
    expect(await holder.exitCode, 0);
    expect(entered, isTrue);
    expect(File('${audio.path}.lock').existsSync(), isTrue);
  });
}

class _InspectingRandomAccessFile implements RandomAccessFile {
  _InspectingRandomAccessFile(this._delegate, {required this.onWrite});

  final RandomAccessFile _delegate;
  final void Function() onWrite;

  @override
  void writeFromSync(List<int> buffer, [int start = 0, int? end]) {
    onWrite();
    _delegate.writeFromSync(buffer, start, end);
  }

  @override
  void flushSync() => _delegate.flushSync();

  @override
  void closeSync() => _delegate.closeSync();

  @override
  String get path => _delegate.path;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
