import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/phone_power_source.dart';
import 'package:omi/services/on_device/sherpa_on_device_model.dart';

import '../support/on_device_fakes.dart';

/// Two small files standing in for a real model; real checksums so the verifier runs for real.
final _bodies = {'encoder.int8.onnx': utf8.encode('encoder-bytes-0123456789'), 'tokens.txt': utf8.encode('a 0\nb 1\n')};

AsrModelSpec _spec(AsrModelId id, {String revision = '1111111111111111111111111111111111111111'}) => AsrModelSpec(
      id: id,
      engine: 'test_${id.name}',
      displayName: id.name,
      repo: 'repo-${id.name}',
      revision: revision,
      files: [
        for (final entry in _bodies.entries)
          AsrModelFile(entry.key, entry.value.length, sha256.convert(entry.value).toString()),
      ],
      languages: const {},
      needsLargeRam: false,
    );

/// Like a real client, closing it aborts a response still streaming.
class _AbortOnClose extends http.BaseClient {
  _AbortOnClose(this.inner, this.streaming);
  final http.Client inner;
  final List<StreamController<List<int>>> streaming;
  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) => inner.send(request);
  @override
  void close() {
    for (final stream in streaming.where((s) => !s.isClosed)) {
      stream.addError(http.ClientException('Connection closed'));
      unawaited(stream.close());
    }
    inner.close();
  }
}

Future<void> _until(bool Function() done) async {
  for (var i = 0; i < 500 && !done(); i++) {
    await Future<void>.delayed(const Duration(milliseconds: 10));
  }
  expect(done(), isTrue);
}

void main() {
  late Directory root;
  late String language;
  late List<StreamController<List<int>>> streaming;
  late List<http.BaseRequest> requests;
  late FakePhonePowerSource power;
  late List<ConnectivityResult> network;
  late OnDeviceSettings settings;
  late AsrModelId current;
  late Future<http.StreamedResponse> Function(http.BaseRequest request) respond;

  Future<http.StreamedResponse> serve(http.BaseRequest request, {bool honourRange = true}) async {
    final name = request.url.pathSegments.last;
    final body = _bodies[name]!;
    final range = request.headers['Range'];
    if (range != null && honourRange) {
      final from = int.parse(RegExp(r'bytes=(\d+)-').firstMatch(range)!.group(1)!);
      return http.StreamedResponse(Stream.value(body.sublist(from)), 206);
    }
    return http.StreamedResponse(Stream.value(body), 200);
  }

  SherpaOnDeviceModel model(
          {AsrDevice device = const AsrDevice(androidSdk: 36, arm64: true, ramMiB: 8000),
          Future<String> Function(String path)? hashFile,
          SherpaRecognizerOpener? openRecognizer,
          Duration recheck = const Duration(hours: 1),
          Duration powerPoll = const Duration(hours: 1)}) =>
      SherpaOnDeviceModel(
        readDevice: () async => device,
        hashFile: hashFile,
        openRecognizer: openRecognizer,
        readSettings: () => settings,
        readLanguage: () => language,
        root: () async => root,
        checkConnectivity: () async => network,
        connectivityChanges: const Stream.empty(),
        power: power,
        newClient: () => _AbortOnClose(MockClient.streaming((request, _) {
          requests.add(request);
          return respond(request);
        }), streaming),
        backoff: const [Duration.zero, Duration.zero],
        recheck: recheck,
        powerPoll: powerPoll,
        // Japanese needs TinyASR; every other language uses [current].
        choose: ({required language, required picked, required device}) => device.supportsSherpa
            ? AsrChoice(_spec(language == 'ja' ? AsrModelId.tinyAsr : current), AsrChoiceReason.auto,
                language: language)
            : AsrChoice(null, AsrChoiceReason.unsupportedDevice, language: language),
      );

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    root = await Directory.systemTemp.createTemp('sherpa_model_test');
    language = 'en';
    streaming = [];
    requests = [];
    power = FakePhonePowerSource(const PhonePowerState(isCharging: true, batteryPercent: 80));
    network = [ConnectivityResult.wifi];
    settings = const OnDeviceSettings();
    current = AsrModelId.parakeetV3;
    respond = serve;
  });

  tearDown(() async {
    if (await root.exists()) await root.delete(recursive: true);
  });

  test('settings default to Auto and charging-only downloads, and round-trip', () async {
    expect(const OnDeviceSettings().asrModel, asrModelAuto);
    expect(const OnDeviceSettings().chargingOnlyDownload, isTrue);
    const saved = OnDeviceSettings(asrModel: 'tinyAsr', chargingOnlyDownload: false);
    await OnDeviceSettingsStore().save(saved);
    expect(OnDeviceSettingsStore().load(), saved);
  });

  test('downloads, verifies and installs only the chosen model', () async {
    final m = model();
    await m.refresh();
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
    expect(m.engine, 'test_parakeetV3');
    await m.download(wifiOnly: true);
    expect(m.status.phase, OnDeviceModelPhase.installed);
    expect(requests.map((r) => r.url.toString()), [
      '$asrModelBaseUrl/repo-parakeetV3/resolve/1111111111111111111111111111111111111111/encoder.int8.onnx',
      '$asrModelBaseUrl/repo-parakeetV3/resolve/1111111111111111111111111111111111111111/tokens.txt',
    ]);
    final dir = await m.installedDirectory();
    expect(dir, '${root.path}/parakeetV3');
    expect(await File('$dir/tokens.txt').readAsBytes(), _bodies['tokens.txt']);
    expect(File('$dir/encoder.int8.onnx.part').existsSync(), isFalse);

    // Installed survives a new instance (marker + sizes), with no network.
    final again = model();
    await again.refresh();
    expect(again.status.isInstalled, isTrue);
    expect(again.status.sizeBytes, _spec(current).sizeBytes);
  });

  test('rejects same-size model corruption before native load and repairs it on download', () async {
    final m = model();
    await m.download(wifiOnly: false);
    final dir = await m.installedDirectory();
    final path = File('$dir/tokens.txt');
    path.writeAsBytesSync(List.filled(path.lengthSync(), 0), flush: true);

    expect(await m.openEngine(language: 'en'), isNull);
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);

    requests.clear();
    await m.download(wifiOnly: false);
    expect(requests.map((r) => r.url.pathSegments.last), ['tokens.txt']);
    expect(path.readAsBytesSync(), _bodies['tokens.txt']);
    expect(m.status.isInstalled, isTrue);
  });

  test('engine opens only rehash changed model files and reject them before native load', () async {
    final hashed = <String>[];
    var opens = 0;
    final m = model(
      hashFile: (path) async {
        hashed.add(File(path).uri.pathSegments.last);
        return sha256OfFile(path);
      },
      openRecognizer: (_, __, {required language, guard}) async {
        opens++;
        return null;
      },
    );
    await m.download(wifiOnly: false);
    hashed.clear();
    await m.openEngine(language: 'en');
    await m.openEngine(language: 'en');
    expect(opens, 2);
    expect(hashed, ['encoder.int8.onnx', 'tokens.txt']);

    final dir = await m.installedDirectory();
    final path = File('$dir/tokens.txt');
    await path.writeAsBytes(List.filled(await path.length(), 0), flush: true);
    await path.setLastModified(DateTime.utc(2020));
    hashed.clear();
    expect(await m.openEngine(language: 'en'), isNull);
    expect(opens, 2);
    expect(hashed, ['tokens.txt']);
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
  });

  test('two downloads started together fetch each file once and install', () async {
    final m = model();
    await Future.wait([m.download(wifiOnly: true), m.download(wifiOnly: true)]);
    expect(m.status.phase, OnDeviceModelPhase.installed);
    expect(requests.map((r) => r.url.pathSegments.last), _bodies.keys);
  });

  test('a tap that may use mobile data still downloads while a Wi-Fi-only start is being checked', () async {
    network = [ConnectivityResult.mobile];
    final m = model();
    await Future.wait([m.download(wifiOnly: true), m.download(wifiOnly: false)]);
    expect(m.status.phase, OnDeviceModelPhase.installed);
    expect(requests.map((r) => r.url.pathSegments.last), _bodies.keys);
  });

  test('resumes a partial file with an HTTP range', () async {
    final dir = Directory('${root.path}/parakeetV3')..createSync(recursive: true);
    File('${dir.path}/encoder.int8.onnx.part').writeAsBytesSync(_bodies['encoder.int8.onnx']!.sublist(0, 7));
    final m = model();
    await m.download(wifiOnly: false);
    expect(m.status.isInstalled, isTrue);
    expect(requests.first.headers['Range'], 'bytes=7-');
    expect(File('${dir.path}/encoder.int8.onnx').readAsBytesSync(), _bodies['encoder.int8.onnx']);
  });

  test('starts over when the server ignores the range', () async {
    final dir = Directory('${root.path}/parakeetV3')..createSync(recursive: true);
    File('${dir.path}/encoder.int8.onnx.part').writeAsBytesSync([1, 2, 3]);
    respond = (request) => serve(request, honourRange: false);
    final m = model();
    await m.download(wifiOnly: false);
    expect(m.status.isInstalled, isTrue);
    expect(File('${dir.path}/encoder.int8.onnx').readAsBytesSync(), _bodies['encoder.int8.onnx']);
  });

  test('follows a CDN redirect and keeps the range', () async {
    final dir = Directory('${root.path}/parakeetV3')..createSync(recursive: true);
    File('${dir.path}/encoder.int8.onnx.part').writeAsBytesSync(_bodies['encoder.int8.onnx']!.sublist(0, 4));
    respond = (request) async {
      if (request.url.host != 'cdn.example') {
        return http.StreamedResponse(const Stream.empty(), 302,
            headers: {'location': 'https://cdn.example/${request.url.pathSegments.last}'}, isRedirect: true);
      }
      return serve(request);
    };
    final m = model();
    await m.download(wifiOnly: false);
    expect(m.status.isInstalled, isTrue);
    expect(requests[1].url.host, 'cdn.example');
    expect(requests[1].headers['Range'], 'bytes=4-');
  });

  test('a checksum mismatch fails and deletes the partial file', () async {
    respond = (request) async =>
        http.StreamedResponse(Stream.value(List.filled(_bodies[request.url.pathSegments.last]!.length, 0)), 200);
    final m = model();
    await m.download(wifiOnly: false);
    expect(m.status.phase, OnDeviceModelPhase.failed);
    expect(File('${root.path}/parakeetV3/encoder.int8.onnx.part').existsSync(), isFalse);
    expect(await m.installedDirectory(), isNull);
  });

  test('retries a dropped connection and resumes', () async {
    var calls = 0;
    respond = (request) async {
      calls++;
      if (calls == 1) {
        final body = _bodies[request.url.pathSegments.last]!;
        final controller = StreamController<List<int>>();
        controller.add(body.sublist(0, 5));
        unawaited(Future(() => controller.addError(const SocketException('reset'))).then((_) => controller.close()));
        return http.StreamedResponse(controller.stream, 200);
      }
      return serve(request);
    };
    final m = model();
    await m.download(wifiOnly: false);
    expect(m.status.isInstalled, isTrue);
    expect(requests[1].headers['Range'], 'bytes=5-');
  });

  test('a server error after every retry is a failure that keeps nothing broken', () async {
    respond = (_) async => http.StreamedResponse(const Stream.empty(), 503);
    final m = model();
    await m.download(wifiOnly: false);
    expect(m.status.phase, OnDeviceModelPhase.failed);
    expect(requests, hasLength(3)); // first try + two retries
  });

  test('waits for Wi-Fi when Wi-Fi only', () async {
    network = [ConnectivityResult.mobile];
    final m = model();
    await m.download(wifiOnly: true);
    expect(m.status.phase, OnDeviceModelPhase.waitingForWifi);
    expect(requests, isEmpty);
    m.dispose();
  });

  test('waits for a charger by default, and not when the reader turned that off', () async {
    power.state = const PhonePowerState(isCharging: false, batteryPercent: 60);
    final m = model();
    await m.download(wifiOnly: true);
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
    expect(m.status.waitingForCharger, isTrue);
    expect(requests, isEmpty);

    settings = const OnDeviceSettings(chargingOnlyDownload: false);
    await m.download(wifiOnly: true);
    expect(m.status.isInstalled, isTrue);
    expect(m.status.waitingForCharger, isFalse);
  });

  test('unplugging mid-download pauses it, keeps the partial file, and resumes on the charger', () async {
    final stalled = StreamController<List<int>>();
    streaming.add(stalled);
    respond = (request) async {
      if (request.url.pathSegments.last == 'encoder.int8.onnx' && requests.length == 1) {
        stalled.add(_bodies['encoder.int8.onnx']!.sublist(0, 5));
        return http.StreamedResponse(stalled.stream, 200);
      }
      return serve(request);
    };
    final m = model(recheck: const Duration(milliseconds: 20), powerPoll: const Duration(milliseconds: 10));
    addTearDown(m.dispose);
    final download = m.download(wifiOnly: false);
    await _until(() => m.status.phase == OnDeviceModelPhase.downloading && m.status.progress > 0);

    power.state = const PhonePowerState(isCharging: false, batteryPercent: 60);
    await download;
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
    expect(m.status.waitingForCharger, isTrue);
    expect(requests, hasLength(1));
    final partial = File('${root.path}/parakeetV3/encoder.int8.onnx.part');
    expect(partial.lengthSync(), 5);
    await Future<void>.delayed(const Duration(milliseconds: 60));
    expect(requests, hasLength(1)); // Still on battery: the retry waits.

    power.state = const PhonePowerState(isCharging: true, batteryPercent: 61);
    await _until(() => m.status.isInstalled);
    expect(requests[1].headers['Range'], 'bytes=5-');
    expect(File('${root.path}/parakeetV3/encoder.int8.onnx').readAsBytesSync(), _bodies['encoder.int8.onnx']);
  });

  test('unplugging does not pause a download the reader allowed on battery', () async {
    settings = const OnDeviceSettings(chargingOnlyDownload: false);
    power.state = const PhonePowerState(isCharging: false, batteryPercent: 60);
    final m = model(powerPoll: const Duration(milliseconds: 1));
    await m.download(wifiOnly: false);
    expect(m.status.isInstalled, isTrue);
  });

  test('a language that needs a missing model opens no engine and offers the download', () async {
    final m = model();
    await m.download(wifiOnly: false);
    expect(m.status.isInstalled, isTrue);

    language = 'ja'; // TinyASR, not downloaded.
    expect(await m.openEngine(language: 'ja'), isNull);
    expect(m.engine, 'test_tinyAsr');
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
    expect(m.status.sizeBytes, _spec(AsrModelId.tinyAsr).sizeBytes);
    expect(Directory('${root.path}/parakeetV3').existsSync(), isTrue); // Nothing deleted.

    language = 'en';
    await m.refresh();
    expect(m.status.isInstalled, isTrue);
  });

  test('changing the choice deletes the old model', () async {
    final m = model();
    await m.download(wifiOnly: false);
    expect(Directory('${root.path}/parakeetV3').existsSync(), isTrue);
    current = AsrModelId.tinyAsr;
    await m.choiceChanged();
    expect(Directory('${root.path}/parakeetV3').existsSync(), isFalse);
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
    await m.download(wifiOnly: false);
    expect(m.status.isInstalled, isTrue);
    expect(root.listSync().whereType<Directory>().map((e) => e.uri.pathSegments.where((s) => s.isNotEmpty).last),
        ['tinyAsr']);
  });

  test('a new pinned revision is not treated as installed', () async {
    final m = model();
    await m.download(wifiOnly: false);
    File('${root.path}/parakeetV3/$installedMarker').writeAsStringSync('0000');
    await m.refresh();
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
  });

  test('an unreadable Android version blocks Sherpa only until the SDK can be verified', () async {
    int? sdk;
    final m = SherpaOnDeviceModel(
      readDevice: () async => AsrDevice(androidSdk: sdk, arm64: true, ramMiB: 8000),
      readLanguage: () => 'en',
      readSettings: () => const OnDeviceSettings(),
      root: () async => root,
    );
    await m.refresh();
    expect(m.status.phase, OnDeviceModelPhase.unsupported);
    sdk = 36;
    await m.refresh();
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
    expect(m.choice!.spec!.id, AsrModelId.parakeetV3);
  });

  test('a non-arm64 phone is unsupported and downloads nothing', () async {
    final m = model(device: const AsrDevice(androidSdk: 36, arm64: false, ramMiB: 8000));
    await m.refresh();
    expect(m.status.phase, OnDeviceModelPhase.unsupported);
    expect(m.engineResolved, isTrue);
    await m.download(wifiOnly: false);
    expect(requests, isEmpty);
  });

  test('remove deletes every model', () async {
    final m = model();
    await m.download(wifiOnly: false);
    await m.remove();
    expect(root.listSync().whereType<Directory>(), isEmpty);
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
  });

  test('the file hash runs over the whole file', () async {
    final file = File('${root.path}/hash.bin')..writeAsBytesSync(List.generate(300000, (i) => i % 251));
    expect(await sha256OfFile(file.path), sha256.convert(file.readAsBytesSync()).toString());
  });
}
