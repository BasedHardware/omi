import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/wals/native_recording_clock.dart';

void main() {
  late Directory directory;

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('native-recording-clock-');
  });

  tearDown(() => directory.delete(recursive: true));

  test('creation follows the original file through edits and a rename', () async {
    final before = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final folder = await Directory('${directory.path}/inbox').create();
    final folderCreated = await nativeDirectoryCreatedAt(folder);
    final file = await File('${folder.path}/audio_é.part').writeAsString('one');
    final created = await nativeFileCreatedAt(file);
    final after = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    if (Platform.isLinux) {
      final birth = await Process.run('stat', ['-c', '%W', file.path]);
      expect(birth.exitCode, 0);
      final seconds = int.parse((birth.stdout as String).trim());
      expect(created, seconds == 0 ? isNull : equals(seconds));
      if (seconds == 0) {
        expect(folderCreated, isNull);
        return; // This filesystem does not report a birth time.
      }
    }
    expect(created, inInclusiveRange(before - 1, after + 1));
    expect(folderCreated, inInclusiveRange(before - 1, after + 1));

    // Cross a second boundary so returning the inode change time would fail, too.
    await Future<void>.delayed(const Duration(milliseconds: 1100));
    await file.writeAsString('two', mode: FileMode.append);
    await file.setLastModified(DateTime.now().add(const Duration(days: 1)));
    final renamed = await file.rename('${directory.path}/audio_é.bin');
    expect(await nativeFileCreatedAt(renamed), created);
    expect(await nativeDirectoryCreatedAt(folder), folderCreated);
    expect(await nativeFileCreatedAt(file), isNull);
  }, skip: !(Platform.isLinux || Platform.isMacOS || Platform.isAndroid || Platform.isIOS));

  test('missing files, directories and symlinks supply no creation time', () async {
    final file = File('${directory.path}/audio');
    expect(await nativeFileCreatedAt(file), isNull);
    expect(await nativeFileCreatedAt(File(directory.path)), isNull);
    await file.create();
    expect(await nativeDirectoryCreatedAt(Directory(file.path)), isNull);
    expect(await nativeFileCreatedAt(File('${file.path}\x00ignored')), isNull);
    final folderLink = await Link('${directory.path}/folder-link').create(directory.path);
    expect(await nativeDirectoryCreatedAt(Directory(folderLink.path)), isNull);
    final link = await Link('${directory.path}/link').create(file.path);
    expect(await nativeFileCreatedAt(File(link.path)), isNull);
    await file.delete();
    expect(await nativeFileCreatedAt(File(link.path)), isNull);
  }, skip: Platform.isWindows);
}
