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

void main() {
  late Directory root;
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

  SherpaOnDeviceModel model({AsrDevice device = const AsrDevice(arm64: true, ramMiB: 8000)}) => SherpaOnDeviceModel(
        readDevice: () async => device,
        readSettings: () => settings,
        readLanguage: () => 'en',
        root: () async => root,
        checkConnectivity: () async => network,
        connectivityChanges: const Stream.empty(),
        power: power,
        newClient: () => MockClient.streaming((request, _) {
          requests.add(request);
          return respond(request);
        }),
        backoff: const [Duration.zero, Duration.zero],
        recheck: const Duration(hours: 1),
        choose: ({required language, required picked, required device}) => device.arm64
            ? AsrChoice(_spec(current), AsrChoiceReason.auto, language: language)
            : AsrChoice(null, AsrChoiceReason.unsupportedAbi, language: language),
      );

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    root = await Directory.systemTemp.createTemp('sherpa_model_test');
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
    const saved = OnDeviceSettings(asrModel: 'senseVoice', chargingOnlyDownload: false);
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

  test('changing the choice deletes the old model', () async {
    final m = model();
    await m.download(wifiOnly: false);
    expect(Directory('${root.path}/parakeetV3').existsSync(), isTrue);
    current = AsrModelId.senseVoice;
    await m.choiceChanged();
    expect(Directory('${root.path}/parakeetV3').existsSync(), isFalse);
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
    await m.download(wifiOnly: false);
    expect(m.status.isInstalled, isTrue);
    expect(root.listSync().map((e) => e.uri.pathSegments.where((s) => s.isNotEmpty).last), ['senseVoice']);
  });

  test('a new pinned revision is not treated as installed', () async {
    final m = model();
    await m.download(wifiOnly: false);
    File('${root.path}/parakeetV3/$installedMarker').writeAsStringSync('0000');
    await m.refresh();
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
  });

  test('a non-arm64 phone is unsupported and downloads nothing', () async {
    final m = model(device: const AsrDevice(arm64: false, ramMiB: 8000));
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
    expect(root.existsSync(), isFalse);
    expect(m.status.phase, OnDeviceModelPhase.notDownloaded);
  });

  test('the file hash runs over the whole file', () async {
    final file = File('${root.path}/hash.bin')..writeAsBytesSync(List.generate(300000, (i) => i % 251));
    expect(await sha256OfFile(file.path), sha256.convert(file.readAsBytesSync()).toString());
  });
}
