import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/on_device/sherpa_decode_guard.dart';

void main() {
  late Directory directory;
  late File journal;
  SherpaDecodeGuard guard([String scope = 'build-1/model-1']) => SherpaDecodeGuard(journal, scope);

  setUp(() {
    directory = Directory.systemTemp.createTempSync('sherpa-decode-');
    journal = File('${directory.path}/journal.json');
  });
  tearDown(() => directory.deleteSync(recursive: true));

  // Restore the flushed state observed at native entry, as if the process had died there.
  Future<void> interruptedDecode(String chunk) async {
    final pending = await guard().decode(chunk, journal.readAsStringSync);
    expect((jsonDecode(pending) as Map)['pending'], chunk);
    journal.writeAsStringSync(pending, flush: true);
  }

  Matcher quarantined(SherpaQuarantineScope scope) =>
      isA<SherpaDecodeQuarantined>().having((error) => error.scope, 'scope', scope);

  test('quarantines the same chunk twice across restarts and intervening healthy audio', () async {
    await interruptedDecode('poison');
    await guard().checkModel();
    await guard().checkModel(); // Recovery is idempotent when no further attempt was made.
    expect(await guard().decode('healthy', () => 1), 1);
    await interruptedDecode('poison');
    await expectLater(
      guard().decode('poison', () => fail('Entered native code with quarantined audio')),
      throwsA(quarantined(SherpaQuarantineScope.chunk)),
    );
    expect(await guard().decode('another', () => 2), 2);
  });

  test('disables this build and model after three consecutive interrupted decodes', () async {
    for (final chunk in ['first', 'second', 'third']) {
      await interruptedDecode(chunk);
    }
    await expectLater(guard().checkModel(), throwsA(quarantined(SherpaQuarantineScope.model)));
    await expectLater(
      guard().decode('fourth', () => fail('Entered native code with a disabled model')),
      throwsA(quarantined(SherpaQuarantineScope.model)),
    );
    expect(await guard('build-2/model-1').decode('third', () => 1), 1);
  });

  test('a Dart exception clears the marker and resets consecutive interruptions', () async {
    await interruptedDecode('first');
    await interruptedDecode('second');
    await expectLater(guard().decode('dart-error', () => throw StateError('returned to Dart')), throwsStateError);
    expect((jsonDecode(journal.readAsStringSync()) as Map)['pending'], isNull);
    await interruptedDecode('third');
    expect(await guard().decode('healthy', () => 1), 1);
  });

  test('concurrent decode calls share the lock and finish with a clean journal', () async {
    final results = await Future.wait([guard().decode('a', () => 1), guard().decode('b', () => 2)]);
    expect(results, [1, 2]);
    expect(jsonDecode(journal.readAsStringSync()), {
      'scope': 'build-1/model-1',
      'consecutive': 0,
      'failures': <String, int>{},
      'pending': null,
    });
  });
}
