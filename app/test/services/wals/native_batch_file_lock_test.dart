import 'dart:async';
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

  test(
    'Dart recovery/upload lock serializes contenders on the shared lock file',
    () async {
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
import 'dart:io';
import 'dart:async';
Future<void> main(List<String> args) async {
  final lock = await File(args[0]).open(mode: FileMode.append);
  await lock.lock(FileLock.exclusive);
  await File(args[1]).create();
  await Future<void>.delayed(const Duration(milliseconds: 250));
  await lock.unlock();
  await lock.close();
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
      await holder.exitCode;
      expect(entered, isTrue);
      expect(File('${audio.path}.lock').existsSync(), isTrue);
    },
  );
}
