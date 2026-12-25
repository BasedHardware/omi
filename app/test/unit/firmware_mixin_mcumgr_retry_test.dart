import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mcumgr_flutter/mcumgr_flutter.dart' as mcumgr;
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/pages/home/firmware_mixin.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/firmware_update_telemetry.dart';

const _missing = 'UpdateManagerDoesNotExist';

void main() {
  const channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.getBluetoothState';
  for (final scenario in [
    (offOnRetry: false, off: 'off', resume: 'on', platform: TargetPlatform.iOS),
    (offOnRetry: true, off: 'off', resume: 'unauthorized', platform: TargetPlatform.iOS),
    (offOnRetry: false, off: 'off', resume: 'unknown', platform: TargetPlatform.iOS),
    (offOnRetry: false, off: 'off', resume: 'on', platform: TargetPlatform.android),
    (offOnRetry: true, off: 'resetting', resume: 'on', platform: TargetPlatform.android),
  ]) {
    final offOnRetry = scenario.offOnRetry;
    final platform = scenario.platform;
    testWidgets(
        '${platform.name} stops before acquiring an MCU manager with Bluetooth off (retry: $offOnRetry, resume: ${scenario.resume})',
        (tester) async {
      final messenger = tester.binding.defaultBinaryMessenger;
      var reads = 0;
      var poweredOff = true;
      final first = _Manager(errorCode: offOnRetry ? _missing : null);
      final factory = _Factory(first, _Manager(errorCode: null));
      final provider = _DeviceProvider();
      final analytics = _Analytics();
      final key = GlobalKey<_FirmwareState>();
      await tester.pumpWidget(InheritedProvider<DeviceProvider>.value(
        value: provider,
        child: _FirmwareHarness(key: key, factory: factory, analytics: analytics),
      ));
      final state = key.currentState!;
      messenger.setMockMessageHandler(channel, (_) async {
        reads++;
        final initial = offOnRetry && reads == 1 ? 'on' : scenario.off;
        return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[poweredOff ? initial : scenario.resume]);
      });
      debugDefaultTargetPlatformOverride = platform;
      try {
        await tester.runAsync(() async {
          final directory = await Directory.systemTemp.createTemp('firmware-radio-');
          try {
            final file = await File('${directory.path}/firmware.zip').writeAsBytes([1]);
            await state.startMCUDfu(BtDevice.empty(), zipFilePath: file.path);
            expect(factory.acquisitions, offOnRetry ? 1 : 0);
            expect(first.kills, offOnRetry ? 1 : 0);
            expect(state.isInstalling, isFalse);
            expect(state.updateFailure, FirmwareUpdateFailure.bluetoothOff);
            expect(provider.resets, 1);
            expect(analytics.events.map((row) => row.name), ['Firmware Update Started', 'Firmware Update Failed']);
            expect(analytics.events.last.properties['failure_class'], 'disconnected');
            poweredOff = false;
            await state.startMCUDfu(BtDevice.empty(), zipFilePath: file.path);
            expect(factory.acquisitions, offOnRetry ? 2 : 1);
            expect(state.isInstalling, isTrue);
            expect(state.updateFailure, isNull);
            expect(reads, offOnRetry ? 3 : 2);
          } finally {
            await directory.delete(recursive: true);
          }
        });
        await tester.pump();
        expect(tester.takeException(), isNull);
      } finally {
        messenger.setMockMessageHandler(channel, null);
        debugDefaultTargetPlatformOverride = null;
      }
    });
  }

  const scenarios = [
    (name: 'retries a missing handle once', code: _missing, retryCode: null, progress: false, acquisitions: 2),
    (
      name: 'reports one failure if the retry fails',
      code: _missing,
      retryCode: _missing,
      progress: false,
      acquisitions: 2
    ),
    (name: 'does not retry an unrelated error', code: 'OtherError', retryCode: null, progress: false, acquisitions: 1),
    (name: 'does not retry after transfer progress', code: _missing, retryCode: null, progress: true, acquisitions: 1),
  ];

  for (final scenario in scenarios) {
    testWidgets(scenario.name, (tester) async {
      final first = _Manager(errorCode: scenario.code, sendProgress: scenario.progress);
      final second = _Manager(errorCode: scenario.retryCode);
      final factory = _Factory(first, second);
      final provider = _DeviceProvider();
      final analytics = _Analytics();
      final key = GlobalKey<_FirmwareState>();
      await tester.pumpWidget(InheritedProvider<DeviceProvider>.value(
        value: provider,
        child: _FirmwareHarness(key: key, factory: factory, analytics: analytics),
      ));
      final state = key.currentState!;

      await tester.runAsync(() async {
        final directory = await Directory.systemTemp.createTemp('firmware-retry-');
        try {
          final file = await File('${directory.path}/firmware.zip').writeAsBytes([1]);
          await state.startMCUDfu(BtDevice.empty(), zipFilePath: file.path);
        } finally {
          await directory.delete(recursive: true);
        }
      });
      await tester.pump();

      final recovered = scenario.acquisitions == 2 && scenario.retryCode == null;
      expect(factory.acquisitions, scenario.acquisitions);
      expect(provider.preparations, 1);
      expect(state.archiveReads, 1);
      expect(state.retryDelays, scenario.acquisitions - 1);
      expect(first.updates, 1);
      expect(first.kills, 1);
      expect(first.hasListeners, isFalse);
      expect(second.updates, scenario.acquisitions - 1);
      expect(second.hasListeners, recovered);
      expect(state.isInstalling, recovered);
      expect(state.updateFailure, recovered ? null : FirmwareUpdateFailure.install);
      expect(provider.resets, recovered ? 0 : 1);
      expect(analytics.events.map((row) => row.name), [
        'Firmware Update Started',
        if (!recovered) 'Firmware Update Failed',
      ]);
      if (!recovered) expect(analytics.events.last.properties['failure_class'], 'native_dfu_error');

      await tester.pumpWidget(const SizedBox.shrink());
      // The listeners were attached in runAsync. Let their cancellation futures
      // complete before flushing the widget zone's native cleanup continuation.
      await tester.runAsync(() => Future<void>.delayed(Duration.zero));
      await tester.pump();
      expect(second.hasListeners, isFalse);
      expect(second.kills, scenario.acquisitions - 1);
      expect(provider.resets, recovered ? 0 : 1);
    });
  }

  testWidgets('preserves stage failureClass when update throws after upload starts', (tester) async {
    final first = _Manager(errorCode: 'OtherError', emitState: mcumgr.FirmwareUpgradeState.upload);
    final second = _Manager(errorCode: null);
    final factory = _Factory(first, second);
    final provider = _DeviceProvider();
    final analytics = _Analytics();
    final key = GlobalKey<_FirmwareState>();
    await tester.pumpWidget(InheritedProvider<DeviceProvider>.value(
      value: provider,
      child: _FirmwareHarness(key: key, factory: factory, analytics: analytics),
    ));
    final state = key.currentState!;

    await tester.runAsync(() async {
      final directory = await Directory.systemTemp.createTemp('firmware-stage-');
      try {
        final file = await File('${directory.path}/firmware.zip').writeAsBytes([1]);
        await state.startMCUDfu(BtDevice.empty(), zipFilePath: file.path);
      } finally {
        await directory.delete(recursive: true);
      }
    });
    await tester.pump();

    expect(factory.acquisitions, 1);
    expect(analytics.events.map((row) => row.name), ['Firmware Update Started', 'Firmware Update Failed']);
    expect(analytics.events.last.properties['failure_class'], 'upload_error');
  });

  for (final (legacy, wedged, ios, radio) in [
    (false, true, false, 'on'),
    (true, true, false, 'on'),
    (false, false, false, 'on'),
    (true, false, false, 'on'),
    (false, false, false, 'off'),
    (true, false, false, 'off'),
    (false, false, false, 'resetting'),
    (false, false, true, 'off'),
    (true, false, true, 'off'),
    (false, false, true, 'resetting'),
  ]) {
    final radioOff = radio == 'off' || (radio == 'resetting' && !ios);
    testWidgets(
        '${wedged ? 'wedged' : 'failed'} disconnect stops DFU before acquisition (legacy: $legacy, iOS: $ios, radio: $radio)',
        (tester) async {
      final factory = _Factory(_Manager(errorCode: null), _Manager(errorCode: null));
      final provider = _DeviceProvider()..disconnect = Completer<void>();
      final analytics = _Analytics();
      final key = GlobalKey<_FirmwareState>();
      await tester.pumpWidget(InheritedProvider<DeviceProvider>.value(
        value: provider,
        child: _FirmwareHarness(key: key, factory: factory, analytics: analytics),
      ));
      final state = key.currentState!..isLegacySecureDFU = legacy;
      var reads = 0;
      final messenger = tester.binding.defaultBinaryMessenger;
      messenger.setMockMessageHandler(channel, (_) async {
        reads++;
        return BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[radio]);
      });
      debugDefaultTargetPlatformOverride = ios ? TargetPlatform.iOS : TargetPlatform.android;
      try {
        final attempt = state.startDfu(BtDevice.empty().copyWith(id: 'selected'), zipFilePath: 'unused');
        if (!wedged) provider.disconnect!.completeError(StateError('Native BLE release was not acknowledged'));
        await tester.pump(const Duration(seconds: 3));
        await attempt;
      } finally {
        messenger.setMockMessageHandler(channel, null);
        debugDefaultTargetPlatformOverride = null;
      }
      expect(reads, 1);
      expect(provider.preparedId, 'selected');
      expect(provider.resets, 1);
      expect(state.updateFailure, radioOff ? FirmwareUpdateFailure.bluetoothOff : FirmwareUpdateFailure.install);
      expect(analytics.events.last.properties['failure_class'], 'disconnected');
      if (wedged) provider.disconnect!.complete();
      await tester.pump(const Duration(seconds: 3));
      expect(provider.resets, 1);
      expect(factory.acquisitions, 0);
      expect(state.archiveReads, 0);
    });
  }

  testWidgets('Bluetooth turned off during the transfer is named as the reason', (tester) async {
    final factory = _Factory(_Manager(errorCode: 'OtherError', sendProgress: true), _Manager(errorCode: null));
    final analytics = _Analytics();
    final key = GlobalKey<_FirmwareState>();
    await tester.pumpWidget(InheritedProvider<DeviceProvider>.value(
      value: _DeviceProvider(),
      child: _FirmwareHarness(key: key, factory: factory, analytics: analytics),
    ));
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMessageHandler(channel,
        (_) async => BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[factory.first.updates == 0 ? 'on' : 'off']));
    addTearDown(() => messenger.setMockMessageHandler(channel, null));
    await tester.runAsync(() async {
      final directory = await Directory.systemTemp.createTemp('firmware-midway-');
      try {
        final file = await File('${directory.path}/firmware.zip').writeAsBytes([1]);
        await key.currentState!.startMCUDfu(BtDevice.empty(), zipFilePath: file.path);
      } finally {
        await directory.delete(recursive: true);
      }
    });
    await tester.pump();
    expect(key.currentState!.updateFailure, FirmwareUpdateFailure.bluetoothOff);
    expect(analytics.events.last.properties['failure_class'], 'native_dfu_error');
  });

  testWidgets('a transport error keeps reconnect paused until the manager releases BLE', (tester) async {
    final first = _Manager(errorCode: null);
    final factory = _Factory(first, _Manager(errorCode: null));
    final provider = _DeviceProvider();
    final analytics = _Analytics();
    final key = GlobalKey<_FirmwareState>();
    await tester.pumpWidget(InheritedProvider<DeviceProvider>.value(
      value: provider,
      child: _FirmwareHarness(key: key, factory: factory, analytics: analytics),
    ));
    final state = key.currentState!;
    await tester.runAsync(() async {
      final directory = await Directory.systemTemp.createTemp('firmware-error-');
      final release = Completer<void>();
      try {
        final file = await File('${directory.path}/firmware.zip').writeAsBytes([1]);
        await state.startMCUDfu(BtDevice.empty(), zipFilePath: file.path);
        first.killCompleter = release;
        first.states.add(mcumgr.FirmwareUpgradeState.upload);
        first.states.addError(StateError('transfer failed'));
        await Future<void>.delayed(Duration.zero);
        expect(first.hasListeners, isFalse);
        expect(provider.resets, 0);
        expect(state.isInstalling, isTrue);
        release.complete();
        // The phone's radio is read before the failure is named.
        for (var i = 0; i < 100 && provider.resets == 0; i++) {
          await Future<void>.delayed(const Duration(milliseconds: 10));
        }
        expect(first.kills, 1);
        expect(provider.resets, 1);
        expect(state.updateFailure, FirmwareUpdateFailure.install);
        expect(analytics.events.last.properties['failure_class'], 'upload_error');
        expect(factory.acquisitions, 1);
      } finally {
        if (!release.isCompleted) release.complete();
        await directory.delete(recursive: true);
      }
    });
    await tester.pump();
  });

  testWidgets('bounds a wedged kill cleanup so a subsequent update still starts', (tester) async {
    final hungKill = Completer<void>();
    final first = _Manager(errorCode: 'OtherError', killCompleter: hungKill);
    final second = _Manager(errorCode: null);
    final factory = _Factory(first, second, expectFirstKillCompleted: false);
    final provider = _DeviceProvider();
    final analytics = _Analytics();
    final key = GlobalKey<_FirmwareState>();
    await tester.pumpWidget(InheritedProvider<DeviceProvider>.value(
      value: provider,
      child: _FirmwareHarness(key: key, factory: factory, analytics: analytics),
    ));
    final state = key.currentState!;

    await tester.runAsync(() async {
      final directory = await Directory.systemTemp.createTemp('firmware-wedged-kill-');
      try {
        final file = await File('${directory.path}/firmware.zip').writeAsBytes([1]);
        await state.startMCUDfu(BtDevice.empty(), zipFilePath: file.path);
        await state.startMCUDfu(BtDevice.empty(), zipFilePath: file.path);
      } finally {
        hungKill.complete();
        await directory.delete(recursive: true);
      }
    });
    await tester.pump();

    expect(factory.acquisitions, 2);
    expect(second.updates, 1);
    expect(state.isInstalling, isTrue);
  });
}

class _FirmwareHarness extends StatefulWidget {
  const _FirmwareHarness({super.key, required this.factory, required this.analytics});

  final _Factory factory;
  final _Analytics analytics;

  @override
  State<_FirmwareHarness> createState() => _FirmwareState();
}

class _FirmwareState extends State<_FirmwareHarness> with FirmwareMixin<_FirmwareHarness> {
  int archiveReads = 0;
  int retryDelays = 0;

  @override
  mcumgr.UpdateManagerFactory get managerFactory => widget.factory;

  @override
  FirmwareUpdateTelemetry createFirmwareTelemetry(BtDevice device, String protocol) =>
      FirmwareUpdateTelemetry.start(device: device, protocol: protocol, analytics: widget.analytics);

  @override
  Duration get mcuCleanupTimeout => const Duration(milliseconds: 20);

  @override
  Future<void> waitBeforeMcuRetry() async => retryDelays++;

  @override
  Future<List<mcumgr.Image>> processZipFile(Uint8List zipFileData) async {
    archiveReads++;
    return [mcumgr.Image(image: 0, data: zipFileData)];
  }

  @override
  void dispose() {
    unawaited(killMcuUpdateManager());
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => const SizedBox.shrink();
}

class _DeviceProvider extends Fake implements DeviceProvider {
  int preparations = 0;
  String? preparedId;
  int resets = 0;

  @override
  BtDevice? get pairedDevice => null;

  @override
  Future<void> prepareDFU(String targetId) async {
    preparedId = targetId;
    preparations++;
    await disconnect?.future;
  }

  Completer<void>? disconnect;

  @override
  void resetFirmwareUpdateState() => resets++;
}

class _Analytics extends Fake implements AnalyticsManager {
  final events = <({String name, Map<String, dynamic> properties})>[];

  @override
  void track(String eventName, {Map<String, dynamic>? properties}) =>
      events.add((name: eventName, properties: properties!));
}

class _Factory implements mcumgr.UpdateManagerFactory {
  _Factory(this.first, this.second, {this.expectFirstKillCompleted = true});

  final _Manager first;
  final _Manager second;
  final bool expectFirstKillCompleted;
  int acquisitions = 0;

  @override
  Future<mcumgr.FirmwareUpdateManager> getUpdateManager(String deviceId) async {
    if (acquisitions++ == 0) return first;
    if (expectFirstKillCompleted) expect(first.kills, 1);
    expect(first.hasListeners, isFalse);
    return second;
  }
}

class _Manager extends Fake implements mcumgr.FirmwareUpdateManager {
  _Manager({required this.errorCode, this.sendProgress = false, this.emitState, this.killCompleter});

  final String? errorCode;
  final bool sendProgress;
  final mcumgr.FirmwareUpgradeState? emitState;
  Completer<void>? killCompleter;
  final states = StreamController<mcumgr.FirmwareUpgradeState>.broadcast(sync: true);
  final progress = StreamController<mcumgr.ProgressUpdate>.broadcast(sync: true);
  final logs = _Logger();
  int kills = 0;
  int updates = 0;

  bool get hasListeners => states.hasListener || progress.hasListener || logs.messages.hasListener;

  @override
  Stream<mcumgr.FirmwareUpgradeState> setup() => states.stream;

  @override
  Stream<mcumgr.ProgressUpdate> get progressStream => progress.stream;

  @override
  mcumgr.FirmwareUpdateLogger get logger => logs;

  @override
  Future<void> update(
    List<mcumgr.Image> images, {
    mcumgr.FirmwareUpgradeConfiguration configuration = const mcumgr.FirmwareUpgradeConfiguration(),
  }) async {
    updates++;
    // Mute, name and mic gain live in the settings; an update must not reset them.
    expect(configuration.eraseAppSettings, isFalse);
    if (emitState != null) states.add(emitState!);
    if (sendProgress) progress.add(mcumgr.ProgressUpdate(1, 2, DateTime.now()));
    if (errorCode != null) throw PlatformException(code: errorCode!);
  }

  @override
  Future<void> kill() async {
    expect(hasListeners, isFalse);
    if (killCompleter != null) await killCompleter!.future;
    kills++;
    await Future.wait([states.close(), progress.close(), logs.messages.close()]);
  }
}

class _Logger extends Fake implements mcumgr.FirmwareUpdateLogger {
  final messages = StreamController<mcumgr.McuLogMessage>.broadcast();

  @override
  Stream<mcumgr.McuLogMessage> get logMessageStream => messages.stream;
}
