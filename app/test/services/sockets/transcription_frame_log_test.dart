import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:path_provider_platform_interface/path_provider_platform_interface.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

class _FakeSocket implements IPureSocket {
  @override
  void setListener(IPureSocketListener listener) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Documents extends PathProviderPlatform {
  _Documents(this.path);

  final String path;

  @override
  Future<String> getApplicationDocumentsPath() async => path;
}

Future<String> _allLogs() async {
  await DebugLogManager.logInfo('flush');
  final file = (await DebugLogManager.getLogFile())!;
  return [
    ...Logger.instance.talker.history.map((entry) => entry.generateTextMessage()),
    await file.readAsString(),
  ].join('\n');
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory directory;
  late PathProviderPlatform previousProvider;
  late TranscriptSegmentSocketService service;

  setUpAll(() async {
    directory = await Directory.systemTemp.createTemp('frame-logs-');
    previousProvider = PathProviderPlatform.instance;
    PathProviderPlatform.instance = _Documents(directory.path);
  });

  tearDownAll(() async {
    PathProviderPlatform.instance = previousProvider;
    await directory.delete(recursive: true);
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'devLogsToFileEnabled': true});
    await SharedPreferencesUtil.init();
    Logger.instance.talker.cleanHistory();
    await DebugLogManager.clear();
    service = TranscriptSegmentSocketService.withSocket(16000, BleAudioCodec.pcm16, 'en', _FakeSocket());
  });

  test('a malformed frame logs its length, not its text', () async {
    service.onMessage('[{"text":"synthetic transcript leak"');

    final logs = await _allLogs();
    expect(logs, contains('transcription_socket_parse_error'));
    expect(logs, isNot(contains('synthetic transcript leak')));
  });

  test('an unhandled object logs its type and keys, not its values', () async {
    service.onMessage('{"text":"synthetic transcript leak"}');

    final logs = await _allLogs();
    expect(logs, contains('transcription_socket_unhandled_message'));
    expect(logs, contains('"keys":["text"]'));
    expect(logs, isNot(contains('synthetic transcript leak')));
  });
}
