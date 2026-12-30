import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/sherpa_on_device_model.dart';
import 'package:omi/services/on_device/tiny_asr_batch_engine.dart';

void main() {
  test('8 kHz PCM interpolates across boundaries, 16 kHz is exact', () {
    final pcm = ByteData(6)
      ..setInt16(0, -32768, Endian.little)
      ..setInt16(2, 0, Endian.little)
      ..setInt16(4, 16384, Endian.little);
    final samples = Float32List(3);
    fillTinyAsrSamples(pcm, 8000, 0, samples, 3);
    expect(samples, [-1, -0.5, 0]);
    fillTinyAsrSamples(pcm, 8000, 3, samples, 3);
    expect(samples, [0.25, 0.5, 0.5]);
    fillTinyAsrSamples(pcm, 16000, 0, samples, 3);
    expect(samples, [-1, 0, 0.5]);
  });

  test('timed CJK characters and punctuation keep native spacing', () {
    const words = [
      OnDeviceWord('你', 0, 1),
      OnDeviceWord('好', 1, 2, join: true),
      OnDeviceWord('world', 2, 3),
      OnDeviceWord('!', 3, 4, join: true)
    ];
    expect(joinOnDeviceWords(words), '你好 world!');
    expect(joinOnDeviceWords(words.skip(1)), '好 world!');
  });

  group('TinyASR installation', () {
    late Directory root;
    final bytes = List.generate(1024, (i) => i % 251);
    final archive = gzip.encode(bytes);
    final requests = <http.Request>[];
    var language = 'ja';
    AsrModelSpec pack(String code, {bool badRaw = false}) => AsrModelSpec(
          id: AsrModelId.tinyAsr,
          engine: 'tinyasr',
          displayName: 'TinyASR',
          repo: 'TelegramMessenger/TinyASR',
          revision: 'pinned',
          needsLargeRam: false,
          languages: {code},
          files: [
            AsrModelFile('$code.tzf.gz', archive.length, sha256.convert(archive).toString(),
                unpacked: AsrModelFile('$code.tzf', bytes.length, badRaw ? 'wrong' : sha256.convert(bytes).toString()))
          ],
        );

    SherpaOnDeviceModel create({bool badRaw = false, bool corrupt = false}) => SherpaOnDeviceModel(
          root: () async => root,
          readDevice: () async => const AsrDevice(androidSdk: 37, arm64: true, ramMiB: 3000, onnxCompatible: false),
          readLanguage: () => language,
          readSettings: () => const OnDeviceSettings(chargingOnlyDownload: false),
          choose: ({required device, required picked, required language}) =>
              AsrChoice(pack(language, badRaw: badRaw), AsrChoiceReason.auto, language: language),
          newClient: () => MockClient((request) async {
            requests.add(request);
            final range = request.headers['Range'];
            final start = range == null ? 0 : int.parse(range.substring(6, range.length - 1));
            final body = archive.sublist(start);
            if (corrupt) body[0] ^= 1;
            return http.Response.bytes(body, start == 0 ? 200 : 206);
          }),
          backoff: const [],
        );

    setUp(() async {
      root = await Directory.systemTemp.createTemp('tiny-install');
      requests.clear();
      language = 'ja';
    });
    tearDown(() async => root.delete(recursive: true));

    test('legacy preferences and caches migrate without touching live preview', () async {
      SharedPreferences.setMockInitialValues({OnDeviceSettingsStore.asrModelKey: 'whisperSmall'});
      await SharedPreferencesUtil.init();
      expect(OnDeviceSettingsStore().load().asrModel, 'tinyAsr');
      for (final id in retiredAsrModels) {
        await Directory('${root.path}/$id').create();
      }
      final live = File('${root.path}/ggml-tiny.bin')..writeAsStringSync('live');
      await create().refresh();
      await create().refresh();
      expect(root.listSync().whereType<Directory>(), isEmpty);
      expect(live.readAsStringSync(), 'live');
    });

    test('resumes gzip, verifies unpacked bytes, reopens after restart and evicts by pack', () async {
      final dir = await Directory('${root.path}/${pack("ja").directoryName}').create();
      await File('${dir.path}/ja.tzf.gz.part').writeAsBytes(archive.take(8).toList());
      final a = create();
      final b = create();
      await Future.wait([a.download(wifiOnly: false), b.download(wifiOnly: false)]);
      expect(requests.single.headers['Range'], 'bytes=8-');
      expect(a.status.isInstalled, isTrue);
      expect(b.status.isInstalled, isTrue);
      expect(await create().installedDirectory(), dir.path);
      final raw = File('${dir.path}/ja.tzf');
      expect(await raw.readAsBytes(), bytes);
      expect(File('${dir.path}/ja.tzf.gz').existsSync(), isFalse);
      await raw.writeAsBytes(bytes.reversed.toList());
      expect(await a.openEngine(language: 'ja'), isNull);
      expect(a.status.isInstalled, isFalse);
      language = 'vi';
      await a.refresh();
      expect(a.status.phase, OnDeviceModelPhase.notDownloaded);
      await a.download(wifiOnly: false);
      expect(await dir.exists(), isFalse);
      expect(await a.installedDirectory(), endsWith('vi.tzf'));
    });

    test('unsupported held audio leaves the extra slot available to another language', () async {
      final model = SherpaOnDeviceModel(
        root: () async => root,
        readDevice: () async => const AsrDevice(androidSdk: 37, arm64: true, ramMiB: 3000),
        readLanguage: () => 'en',
        readSettings: () => const OnDeviceSettings(),
      );
      await model.refresh();
      expect(model.forHeldReplay('xx'), isNull);
      final replay = model.forHeldReplay('ja')!;
      await replay.refresh();
      expect(replay.choice!.spec!.languages, contains('ja'));
      expect(model.choice!.language, 'en');
      replay.dispose();
      model.dispose();
    });

    test('a temporary held pack preserves the current language and its installation', () async {
      final model = create();
      await model.download(wifiOnly: false);
      final primary = await model.installedDirectory();
      final replay = model.forHeldReplay('de')!;
      await replay.download(wifiOnly: false);
      expect(replay.choice!.language, 'de');
      expect(await replay.installedDirectory(), isNot(primary));
      expect(model.choice!.language, 'ja');
      await replay.remove();
      replay.dispose();
      expect(await model.installedDirectory(), primary);
      expect(requests.map((r) => r.url.pathSegments.last), ['ja.tzf.gz', 'de.tzf.gz']);
    });

    test('neither a corrupt archive nor an unexpected raw hash can publish a marker', () async {
      for (final model in [create(corrupt: true), create(badRaw: true)]) {
        await model.download(wifiOnly: false);
        expect(model.status.phase, OnDeviceModelPhase.failed);
        expect(await model.installedDirectory(), isNull);
        expect(root.listSync(recursive: true).where((e) => e.path.endsWith('.part')), isEmpty);
      }
    });
  });
}
