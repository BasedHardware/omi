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
