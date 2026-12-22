import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/pages/home/firmware_mixin.dart';

void main() {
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
