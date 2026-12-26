import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/services/wals/live_wal_receipt.dart';

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('syncs an offline recording directory through the Android receipt channel', (_) async {
    final documents = await getApplicationDocumentsDirectory();
    final directory = await documents.createTemp('receipt-sync-');
    addTearDown(() => directory.delete(recursive: true));
    final audio = File('${directory.path}/audio.bin');
    await audio.writeAsBytes([1, 2, 3], flush: true);
    await LiveWalReceipt.syncAudioParentDirectory(audio);

    await expectLater(
      LiveWalReceipt.syncAudioParentDirectory(File('${audio.path}/child')),
      throwsA(isA<LiveWalDirectorySyncException>().having(
        (error) => (error.cause as PlatformException).code,
        'channel error',
        'invalid_path',
      )),
    );
  }, skip: !Platform.isAndroid);
}
