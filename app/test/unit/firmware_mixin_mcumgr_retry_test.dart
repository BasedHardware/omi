import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mcumgr_flutter/mcumgr_flutter.dart' as mcumgr;
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/home/firmware_mixin.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/firmware_update_telemetry.dart';

const _missing = 'UpdateManagerDoesNotExist';

void main() {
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
  int resets = 0;

  @override
  BtDevice? get pairedDevice => null;

  @override
  Future<void> prepareDFU() async => preparations++;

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
  _Factory(this.first, this.second);

  final _Manager first;
  final _Manager second;
  int acquisitions = 0;

  @override
  Future<mcumgr.FirmwareUpdateManager> getUpdateManager(String deviceId) async {
    if (acquisitions++ == 0) return first;
    expect(first.kills, 1);
    expect(first.hasListeners, isFalse);
    return second;
  }
}

class _Manager extends Fake implements mcumgr.FirmwareUpdateManager {
  _Manager({required this.errorCode, this.sendProgress = false});

  final String? errorCode;
  final bool sendProgress;
  final states = StreamController<mcumgr.FirmwareUpgradeState>.broadcast();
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
    if (sendProgress) progress.add(mcumgr.ProgressUpdate(1, 2, DateTime.now()));
    if (errorCode != null) throw PlatformException(code: errorCode!);
  }

  @override
  Future<void> kill() async {
    expect(hasListeners, isFalse);
    kills++;
    await Future.wait([states.close(), progress.close(), logs.messages.close()]);
  }
}

class _Logger extends Fake implements mcumgr.FirmwareUpdateLogger {
  final messages = StreamController<mcumgr.McuLogMessage>.broadcast();

  @override
  Stream<mcumgr.McuLogMessage> get logMessageStream => messages.stream;
}
