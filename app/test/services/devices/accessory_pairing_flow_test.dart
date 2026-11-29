import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/accessory_pairing_flow.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';

BtDevice _device(String id, {DeviceType type = DeviceType.omi}) =>
    BtDevice(id: id, name: 'Omi', type: type, rssi: 0, locator: DeviceLocator.bluetooth(deviceId: id));

AccessoryPick _picked(String id, {bool known = false, DeviceType type = DeviceType.omi}) =>
    AccessoryPick(AccessoryPickOutcome.picked, device: _device(id, type: type), known: known);

void main() {
  test('a picked device connects directly by its identifier, with no scan step', () async {
    final connected = <BtDevice>[];
    final flow = AccessoryPairingFlow(
      pick: (_) async => _picked('ID-1', type: DeviceType.bee),
      connect: (device) async {
        connected.add(device);
        return true;
      },
    );
    final phases = <AccessoryPairingPhase>[];
    flow.addListener(() => phases.add(flow.phase));
    await flow.start();
    expect(phases, [AccessoryPairingPhase.picking, AccessoryPairingPhase.connecting, AccessoryPairingPhase.connected]);
    expect(connected.single.id, 'ID-1');
    expect(connected.single.type, DeviceType.bee);
    expect(flow.device?.id, 'ID-1');
  });

  test('closing the picker offers Try again and connects nothing', () async {
    var connects = 0;
    final flow = AccessoryPairingFlow(
      pick: (_) async => const AccessoryPick(AccessoryPickOutcome.cancelled),
      connect: (_) async => ++connects > 0,
    );
    await flow.start();
    expect(flow.phase, AccessoryPairingPhase.cancelled);
    expect(flow.failure, isNull);
    expect(connects, 0);
  });

  test('every failure ends on a retryable failed phase with its reason', () async {
    for (final (pick, failure) in [
      (const AccessoryPick(AccessoryPickOutcome.unavailable), AccessoryPairingFailure.pickerUnavailable),
      (const AccessoryPick(AccessoryPickOutcome.failed), AccessoryPairingFailure.setupFailed),
      (_picked('ID-1'), AccessoryPairingFailure.connectFailed),
    ]) {
      final flow = AccessoryPairingFlow(pick: (_) async => pick, connect: (_) async => false);
      await flow.start();
      expect(flow.phase, AccessoryPairingPhase.failed);
      expect(flow.failure, failure);
    }
  });

  test('a connect that throws is a connect failure', () async {
    final flow = AccessoryPairingFlow(pick: (_) async => _picked('ID-1'), connect: (_) async => throw StateError('x'));
    await flow.start();
    expect(flow.failure, AccessoryPairingFailure.connectFailed);
  });

  test('a known device that did not connect is skipped next time so the picker shows', () async {
    final skips = <List<String>>[];
    var attempt = 0;
    final flow = AccessoryPairingFlow(
      skipKnown: ['saved-1'],
      pick: (skip) async {
        skips.add(skip);
        return attempt++ == 0 ? _picked('known-1', known: true) : _picked('NEW-2');
      },
      connect: (device) async => device.id == 'NEW-2',
    );
    await flow.start();
    expect(flow.phase, AccessoryPairingPhase.failed);
    await flow.start();
    expect(flow.phase, AccessoryPairingPhase.connected);
    expect(skips[0], ['SAVED-1']);
    expect(skips[1], unorderedEquals(['SAVED-1', 'KNOWN-1']));
  });

  test('a device picked in the sheet that failed is not skipped: the sheet already chose it', () async {
    final skips = <List<String>>[];
    final flow = AccessoryPairingFlow(
      pick: (skip) async {
        skips.add(skip);
        return _picked('ID-1');
      },
      connect: (_) async => false,
    );
    await flow.start();
    await flow.start();
    expect(skips, [<String>[], <String>[]]);
  });

  test('a second start while picking is ignored; nothing runs after connected or dispose', () async {
    final pending = Completer<AccessoryPick>();
    var picks = 0;
    final flow = AccessoryPairingFlow(
      pick: (_) {
        picks++;
        return pending.future;
      },
      connect: (_) async => true,
    );
    unawaited(flow.start());
    unawaited(flow.start());
    expect(picks, 1);
    expect(flow.isBusy, isTrue);
    pending.complete(_picked('ID-1'));
    await pumpEventQueue();
    expect(flow.phase, AccessoryPairingPhase.connected);
    await flow.start();
    expect(picks, 1);

    final late = Completer<AccessoryPick>();
    final disposed = AccessoryPairingFlow(pick: (_) => late.future, connect: (_) async => true);
    unawaited(disposed.start());
    disposed.dispose();
    late.complete(_picked('ID-2'));
    await pumpEventQueue();
    expect(disposed.phase, AccessoryPairingPhase.picking);
  });
}
