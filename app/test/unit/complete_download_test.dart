import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/on_device/complete_download.dart';

void main() {
  late Directory dir;
  late File model;

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('complete-download-');
    model = File('${dir.path}/ggml-base.bin');
  });
  tearDown(() => dir.delete(recursive: true));

  Stream<List<int>> interrupted() async* {
    yield [1, 2, 3];
    throw const HttpException('closed');
  }

  test('the model appears only when it is whole', () async {
    final body = StreamController<List<int>>();
    var received = 0;
    final saved = saveCompleteDownload(body.stream, model, onChunk: (length) => received += length);
    body.add([1, 2, 3]);
    await pumpEventQueue();
    expect(received, 3);
    expect(model.existsSync(), isFalse);

    body.add([4]);
    unawaited(body.close());
    await saved;
    expect(model.readAsBytesSync(), [1, 2, 3, 4]);
    expect(dir.listSync(), hasLength(1));
  });

  test('a cancelled download leaves nothing that reads as a model', () async {
    await expectLater(saveCompleteDownload(interrupted(), model), throwsA(isA<HttpException>()));
    expect(dir.listSync(), isEmpty);
  });

  test('a cancelled second download keeps the model that works', () async {
    model.writeAsBytesSync([9, 9]);
    await expectLater(saveCompleteDownload(interrupted(), model), throwsA(isA<HttpException>()));
    expect(model.readAsBytesSync(), [9, 9]);
    expect(dir.listSync(), hasLength(1));
  });
}
