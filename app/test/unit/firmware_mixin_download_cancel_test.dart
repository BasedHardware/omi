import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';

import 'package:omi/pages/home/firmware_mixin.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/utils/firmware_archive.dart';

import '../helpers/firmware_zip_fixture.dart';

void main() {
  for (final component in ['application', 'bootloader', 'softdevice', 'softdevice_bootloader']) {
    test('both Nordic updaters recognize $component', () {
      final bytes = Uint8List.fromList(firmwareZipFixture(nordicComponent: component));
      validateFirmwareArchive((bytes: bytes, legacy: true, android: false));
      validateFirmwareArchive((bytes: bytes, legacy: true, android: true));
    });
  }

  for (final component in ['bootloader_application', 'softdevice_application', 'softdevice_bootloader_application']) {
    test('only the Android Nordic updater recognizes $component', () {
      final bytes = Uint8List.fromList(firmwareZipFixture(nordicComponent: component));
      validateFirmwareArchive((bytes: bytes, legacy: true, android: true));
      expect(() => validateFirmwareArchive((bytes: bytes, legacy: true, android: false)), throwsFormatException);
    });
  }

  final valid = firmwareZipFixture();
  final corrupt = firmwareZipFixture();
  corrupt[14] ^= 1; // Checksum in the local file header.
  for (final (name, status, data, length) in [
    ('HTTP error', 503, valid, valid.length),
    ('partial response', 206, valid, valid.length),
    ('truncated response', 200, valid, valid.length + 1),
    ('oversized response', 200, valid, valid.length - 1),
    ('empty response', 200, <int>[], 0),
    ('stream failure', 200, valid, null),
    ('HTML instead of ZIP', 200, '<html>'.codeUnits, null),
    ('missing ZIP trailer', 200, valid.sublist(0, valid.length - 1), null),
    ('corrupt ZIP checksum', 200, corrupt, corrupt.length),
    ('missing image', 200, firmwareZipFixture(omitImage: true), null),
    ('unknown Nordic component', 200, firmwareZipFixture(nordicComponent: 'unknown'), null),
  ]) {
    testWidgets('rejects a firmware download with $name before DFU and allows retry', (tester) async {
      final dir = Directory.systemTemp.createTempSync('firmware-response-');
      addTearDown(() => dir.deleteSync(recursive: true));
      const channel = MethodChannel('plugins.flutter.io/path_provider');
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (call) async => dir.path);
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      final oldFile = File('${dir.path}/firmware.zip')..writeAsBytesSync([9]);
      final key = GlobalKey<_FirmwareHarnessState>();
      final provider = _DeviceProvider();
      await tester.pumpWidget(InheritedProvider<DeviceProvider>.value(
        value: provider,
        child: _FirmwareHarness(key: key),
      ));
      Stream<List<int>> body() async* {
        yield data;
        if (name == 'stream failure') throw const HttpException('interrupted');
      }

      final state = key.currentState!
        ..latestFirmwareDetails = {'zip_url': 'https://firmware.invalid/fw.zip'}
        ..response = http.StreamedResponse(body(), status, contentLength: length);
      expect(await tester.runAsync(state.downloadFirmware), isFalse);
      expect(state.updateFailure, FirmwareUpdateFailure.download);
      expect(state.isDownloaded, isFalse);
      expect(state.isDownloading, isFalse);
      expect(provider.resets, 1);
      expect(oldFile.readAsBytesSync(), [9]);

      // Exercise both updater formats, including decoded and lengthless responses.
      final decoded = name == 'truncated response';
      state.isLegacySecureDFU = !decoded;
      final retry = firmwareZipFixture(legacy: state.isLegacySecureDFU);
      state.response = http.StreamedResponse(
        Stream.fromIterable([retry.sublist(0, 4), retry.sublist(4)]),
        200,
        contentLength: length == null ? null : (decoded ? 30 : retry.length),
        headers: decoded ? {'content-encoding': 'gzip'} : {},
      );
      expect(await tester.runAsync(state.downloadFirmware), isTrue);
      expect(state.updateFailure, isNull);
      expect(state.isDownloaded, isTrue);
      expect(oldFile.readAsBytesSync(), retry);
    });
  }

  testWidgets('a stalled response releases the update after a minute without data', (tester) async {
    const channel = MethodChannel('plugins.flutter.io/path_provider');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(channel, (call) async => Directory.systemTemp.path);
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    final cleanup = Completer<void>();
    final body = StreamController<List<int>>(onCancel: () => cleanup.future);
    final provider = _DeviceProvider();
    final key = GlobalKey<_FirmwareHarnessState>();
    await tester.pumpWidget(InheritedProvider<DeviceProvider>.value(
      value: provider,
      child: _FirmwareHarness(key: key),
    ));
    final state = key.currentState!
      ..latestFirmwareDetails = {'zip_url': 'https://firmware.invalid/fw.zip'}
      ..response = http.StreamedResponse(body.stream, 200, contentLength: 2);
    final result = state.downloadFirmware();
    await tester.pump();
    await tester.pump(const Duration(seconds: 45));
    body.add([1]);
    await tester.pump();
    await tester.pump(const Duration(seconds: 45));
    expect(state.isDownloading, isTrue);
    await tester.pump(const Duration(seconds: 15));
    expect(body.hasListener, isFalse);
    expect(state.isDownloading, isFalse);
    expect(await result, isFalse);
    expect(state.updateFailure, FirmwareUpdateFailure.download);
    expect(provider.resets, 1);
    cleanup.complete();
    unawaited(body.close());
    await tester.pump();
  });

  testWidgets('leaving the page cancels an unfinished firmware download', (tester) async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => Directory.systemTemp.path,
    );
    addTearDown(() => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null));

    var bodyCancelled = false;
    final body = StreamController<List<int>>(onCancel: () => bodyCancelled = true);
    final key = GlobalKey<_FirmwareHarnessState>();
    await tester.pumpWidget(MaterialApp(home: _FirmwareHarness(key: key)));
    final state = key.currentState!
      ..response = http.StreamedResponse(body.stream, 200, contentLength: 100)
      ..latestFirmwareDetails = {'zip_url': 'https://firmware.invalid/fw.zip'};

    final result = state.downloadFirmware();
    await tester.pump();
    body.add(List<int>.filled(10, 1));
    await tester.pump();
    expect(state.downloadProgress, 10);
    expect(state.abortTrigger, isNotNull);

    await tester.pumpWidget(const SizedBox.shrink());

    expect(bodyCancelled, isTrue, reason: 'the HTTP stream is cancelled with the page');
    var aborted = false;
    unawaited(state.abortTrigger!.then((_) => aborted = true));
    await tester.pump();
    expect(aborted, isTrue, reason: 'the request is aborted, not left downloading');
    expect(await result, isFalse);
  });

  testWidgets('leaving the page before the response arrives cancels cleanly', (tester) async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => Directory.systemTemp.path,
    );
    addTearDown(() => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null));

    final key = GlobalKey<_FirmwareHarnessState>();
    await tester.pumpWidget(MaterialApp(home: _FirmwareHarness(key: key)));
    final pending = Completer<http.StreamedResponse>();
    final state = key.currentState!
      ..pendingResponse = pending
      ..latestFirmwareDetails = {'zip_url': 'https://firmware.invalid/fw.zip'};

    final result = state.downloadFirmware();
    await tester.pump();
    await tester.pumpWidget(const SizedBox.shrink());
    // The aborted request fails; the cancellation must not surface as an uncaught error.
    pending.completeError(http.RequestAbortedException(Uri.parse('https://firmware.invalid/fw.zip')));
    await tester.pump();
    expect(await result, isFalse);
  });
}

class _FirmwareHarness extends StatefulWidget {
  const _FirmwareHarness({super.key});

  @override
  State<_FirmwareHarness> createState() => _FirmwareHarnessState();
}

class _FirmwareHarnessState extends State<_FirmwareHarness> with FirmwareMixin<_FirmwareHarness> {
  late http.StreamedResponse response;
  Completer<http.StreamedResponse>? pendingResponse;
  Future<void>? abortTrigger;

  @override
  Future<http.StreamedResponse> requestFirmwareZip(String url, Future<void> abortTrigger) async {
    this.abortTrigger = abortTrigger;
    final pending = pendingResponse;
    if (pending != null) return pending.future;
    return response;
  }

  @override
  Widget build(BuildContext context) => const SizedBox.shrink();
}

class _DeviceProvider extends Fake implements DeviceProvider {
  int resets = 0;

  @override
  void resetFirmwareUpdateState() => resets++;
}
