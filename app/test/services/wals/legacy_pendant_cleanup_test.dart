import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/legacy_pendant_cleanup.dart';
import 'package:sqlite3/sqlite3.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late File file;
  const channel = MethodChannel('plugins.flutter.io/path_provider');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('legacy-pendant-');
    file = File('${dir.path}/omi-pendant-v1.sqlite');
    messenger.setMockMethodCallHandler(channel, (_) async => dir.path);
  });
  tearDown(() async {
    messenger.setMockMethodCallHandler(channel, null);
    await dir.delete(recursive: true);
  });

  test('a missing journal creates nothing', () async {
    await eraseLegacyPendantRecordings('ownerA');
    expect(dir.listSync(), isEmpty);
  });

  test('only the last owner removes the journal and held replay stays intact', () async {
    final held = File('${dir.path}/held-account.sqlite')..writeAsStringSync('keep');
    final db = sqlite3.open(file.path);
    try {
      db.execute('''
        CREATE TABLE sources(id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL);
        CREATE TABLE frames(source INTEGER REFERENCES sources(id) ON DELETE CASCADE, packet BLOB);
        CREATE TABLE erased(owner TEXT PRIMARY KEY, generation INTEGER);
        INSERT INTO sources(owner) VALUES ('ownerA'), ('ownerB');
        INSERT INTO frames VALUES (1, X'01'), (2, X'02');
        INSERT INTO erased VALUES ('ownerA', 1), ('ownerB', 2);
      ''');
    } finally {
      db.dispose();
    }

    await eraseLegacyPendantRecordings('ownerA');
    final remaining = sqlite3.open(file.path, mode: OpenMode.readOnly);
    try {
      expect(remaining.select('SELECT owner FROM sources').single['owner'], 'ownerB');
      expect(remaining.select('SELECT source, packet FROM frames').single, {
        'source': 2,
        'packet': [2]
      });
      expect(remaining.select('SELECT * FROM erased').single, {'owner': 'ownerB', 'generation': 2});
    } finally {
      remaining.dispose();
    }
    await eraseLegacyPendantRecordings('ownerB');
    expect(dir.listSync().map((entry) => entry.path), [held.path]);
    expect(held.readAsStringSync(), 'keep');
  });

  test('a partial schema keeps unowned frames', () async {
    final db = sqlite3.open(file.path);
    db.execute('CREATE TABLE frames(source INTEGER); INSERT INTO frames VALUES (1);');
    db.dispose();
    await eraseLegacyPendantRecordings('ownerA');
    expect(file.existsSync(), isTrue);
  });
}
