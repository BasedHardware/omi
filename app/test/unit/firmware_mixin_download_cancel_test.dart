import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';

import 'package:omi/pages/home/firmware_mixin.dart';
import 'package:omi/providers/device_provider.dart';

void main() {
  for (final (name, status, length) in [
    ('HTTP error', 503, 3),
    ('partial response', 206, 3),
    ('truncated response', 200, 4),
    ('oversized response', 200, 2),
    ('empty response', 200, 0),
    ('stream failure', 200, null),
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
        if (length != 0) yield [1, 2, 3];
        if (length == null) throw const HttpException('interrupted');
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

      // Retry with an ordinary, decoded or lengthless response.
      final decoded = name == 'truncated response';
      state.response = http.StreamedResponse(
        Stream.fromIterable([
          [4],
          [5, 6]
        ]),
        200,
        contentLength: length == null ? null : (decoded ? 30 : 3),
        headers: decoded ? {'content-encoding': 'gzip'} : {},
      );
      expect(await tester.runAsync(state.downloadFirmware), isTrue);
      expect(state.updateFailure, isNull);
      expect(state.isDownloaded, isTrue);
      expect(oldFile.readAsBytesSync(), [4, 5, 6]);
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
