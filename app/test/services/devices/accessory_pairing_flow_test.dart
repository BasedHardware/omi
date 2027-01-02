import 'dart:async';

import 'package:fake_async/fake_async.dart';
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
  setUp(AccessoryPickerSession.current.reset);

  test('cancellation rechecks even an empty list and probes only the newly authorized device', () async {
    for (final discovery in [null, const AccessoryDiscovery(filtered: true)]) {
      var loads = 0;
      final flow = AccessoryPairingFlow(
        devices: () async => ++loads == 1 ? [] : [_device('AUTHORIZED')],
        nearby: (ids) async {
          expect(ids, ['AUTHORIZED']);
          return {'AUTHORIZED': -55};
        },
        pick: (_) async => AccessoryPick(AccessoryPickOutcome.cancelled, discovery: discovery),
        connect: (_) async => fail('must wait for a tap'),
      );
      await flow.start();
      await pumpEventQueue();
      expect(loads, 2);
      expect(flow.choices.single.device.id, 'AUTHORIZED');
      expect(flow.choices.single.nearby, isTrue);
      expect(flow.showConnectionGuide, isFalse);
      flow.dispose();
    }
  });

  test('only observed empty cancellations count across screens and only the current one shows help', () async {
    const empty = AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true));
    final picks = [
      empty,
      const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: false)),
      const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true, rows: 1)),
      empty,
      const AccessoryPick(AccessoryPickOutcome.failed, discovery: AccessoryDiscovery(filtered: true)),
    ];
    final reports = <Map<String, Object>>[];
    for (final pick in picks) {
      final flow = AccessoryPairingFlow(pick: (_) async => pick, connect: (_) async => false, onPick: reports.add);
      await flow.start();
      expect(flow.showConnectionGuide, reports.length == 4);
      flow.dispose();
    }
    expect(reports.map((event) => event['empty_attempt_count']), [1, 1, 1, 2, 2]);
    expect(reports.map((event) => event['duration_ms']), everyElement(inInclusiveRange(0, 300000)));
  });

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

  test('a closed sheet that listed nothing is told apart from one that listed a device', () async {
    final picks = <AccessoryPick>[
      const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true)),
      const AccessoryPick(AccessoryPickOutcome.cancelled,
          discovery: AccessoryDiscovery(filtered: true, found: 1, rows: 1)),
      // Below iOS 26.1 the sheet lists its own finds: unknown, so not "nothing found".
      const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: false)),
      const AccessoryPick(AccessoryPickOutcome.cancelled),
    ];
    final flow = AccessoryPairingFlow(pick: (_) async => picks.removeAt(0), connect: (_) async => true);
    final seen = <bool>[];
    for (var i = 0; i < 4; i++) {
      await flow.start();
      expect(flow.phase, AccessoryPairingPhase.cancelled);
      seen.add(flow.nothingFound);
    }
    expect(seen, [true, false, false, false]);
  });

  test('"nothing found" belongs to the closed sheet only', () async {
    final pending = Completer<AccessoryPick>();
    final picks = <Future<AccessoryPick>>[
      Future.value(const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true))),
      pending.future,
    ];
    final flow = AccessoryPairingFlow(pick: (_) => picks.removeAt(0), connect: (_) async => false);
    await flow.start();
    expect(flow.nothingFound, isTrue);
    final retry = flow.start();
    expect(flow.phase, AccessoryPairingPhase.picking);
    expect(flow.nothingFound, isFalse, reason: 'cleared once the sheet is up again');
    pending.complete(_picked('ID-1'));
    await retry;
    expect(flow.phase, AccessoryPairingPhase.failed);
    expect(flow.nothingFound, isFalse);
  });

  test('a sheet iOS refused (550) even after its retry ends on pickerUnavailable; Try again picks again', () async {
    final picks = <AccessoryPick>[
      AccessoryPick.fromNative({
        'outcome': 'unavailable',
        'error': 'ASErrorDomain:550',
        'stage': 'show_picker',
        'appState': 'active',
        'retry': 'failed',
      }),
      _picked('ID-1'),
    ];
    final reported = <Map<String, Object>>[];
    final connected = <String>[];
    final flow = AccessoryPairingFlow(
      pick: (_) async => picks.removeAt(0),
      connect: (device) async {
        connected.add(device.id);
        return true;
      },
      onPick: reported.add,
    );
    await flow.start();
    expect(flow.phase, AccessoryPairingPhase.failed);
    expect(flow.failure, AccessoryPairingFailure.pickerUnavailable);
    expect(flow.canRetrySame, isFalse, reason: 'nothing was picked, so Try again opens the picker');
    expect(connected, isEmpty);
    expect(reported.single['error'], 'ASErrorDomain:550');
    expect(reported.single['picker_retry'], 'failed');

    await flow.start();
    expect(flow.phase, AccessoryPairingPhase.connected);
    expect(connected, ['ID-1']);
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

  test('a connect past its deadline is stopped and fails instead of spinning forever', () async {
    final stopped = <String>[];
    final flow = AccessoryPairingFlow(
      pick: (_) async => _picked('ID-1'),
      connect: (_) => Completer<bool>().future, // never answers
      stop: (device) async => stopped.add(device.id),
      connectTimeout: const Duration(milliseconds: 20),
    );
    await flow.start();
    expect(flow.phase, AccessoryPairingPhase.failed);
    expect(flow.failure, AccessoryPairingFailure.connectFailed);
    expect(stopped, ['ID-1'], reason: 'the attempt underneath is stopped so it cannot connect later');
  });

  test('a connect that fails underneath (its own ready timeout) is stopped too', () async {
    final stopped = <String>[];
    final flow = AccessoryPairingFlow(
      pick: (_) async => _picked('ID-1'),
      connect: (_) async => false,
      stop: (device) async => stopped.add(device.id),
    );
    await flow.start();
    expect(flow.phase, AccessoryPairingPhase.failed);
    expect(stopped, ['ID-1']);
  });

  test('the current device leads the nearby devices; devices out of reach come last', () async {
    final flow = AccessoryPairingFlow(
      pick: (_) async => _picked('NEW'),
      connect: (_) async => true,
      current: 'CUR',
      devices: () async => [_device('FAR'), _device('NEAR'), _device('CUR')],
      nearby: (_) async => {'NEAR': -40, 'CUR': -80},
    );
    await flow.loadChoices();
    expect(flow.choices.map((c) => c.device.id), ['CUR', 'NEAR', 'FAR']);
  });

  test('a connect to a listed device is said on its row', () async {
    final connecting = Completer<bool>();
    final flow = AccessoryPairingFlow(
      pick: (_) async => _picked('NEW'),
      connect: (_) => connecting.future,
      devices: () async => [_device('A')],
    );
    await flow.loadChoices();
    expect(flow.onListedDevice, isFalse);
    final done = flow.connectChoice(flow.choices.single.device);
    expect(flow.onListedDevice, isTrue);
    connecting.complete(true);
    await done;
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

  test('a device picked in the sheet that failed is never handed back on its own', () async {
    // Failing there leaves it authorized; handing it back would trap the reader on a wrong pick.
    final skips = <List<String>>[];
    final flow = AccessoryPairingFlow(
      pick: (skip) async {
        skips.add(skip);
        return _picked('ID-1');
      },
      connect: (_) async => false,
    );
    await flow.start();
    expect(flow.canRetrySame, isTrue);
    await flow.start();
    expect(skips, [
      <String>[],
      ['ID-1']
    ]);
  });

  test('Choose a different device gives the failed pick back and opens the picker', () async {
    final released = <String>[];
    var picks = 0;
    final flow = AccessoryPairingFlow(
      pick: (_) async => ++picks == 1 ? _picked('WRONG') : _picked('RIGHT'),
      connect: (device) async => device.id == 'RIGHT',
      release: (device) async => released.add(device.id),
    );
    await flow.start();
    expect(flow.phase, AccessoryPairingPhase.failed);
    await flow.chooseDifferent();
    expect(released, ['WRONG']);
    expect(picks, 2);
    expect(flow.phase, AccessoryPairingPhase.connected);
    expect(flow.device?.id, 'RIGHT');
  });

  test('a known device is skipped but never released: it belongs to an earlier setup', () async {
    final released = <String>[];
    final flow = AccessoryPairingFlow(
      pick: (_) async => _picked('KNOWN', known: true),
      connect: (_) async => false,
      release: (device) async => released.add(device.id),
    );
    await flow.start();
    await flow.chooseDifferent();
    expect(released, isEmpty);
  });

  test('Try again reconnects the same device without the picker', () async {
    var picks = 0;
    var connects = 0;
    final flow = AccessoryPairingFlow(
      pick: (_) async {
        picks++;
        return _picked('ID-1');
      },
      connect: (_) async => ++connects == 2,
    );
    await flow.start();
    expect(flow.phase, AccessoryPairingPhase.failed);
    await flow.retrySame();
    expect(picks, 1);
    expect(connects, 2);
    expect(flow.phase, AccessoryPairingPhase.connected);
  });

  test('a long connect turns slow, and switching mid-connect stops it, then picks again', () {
    fakeAsync((async) {
      final firstConnect = Completer<bool>();
      final released = <String>[];
      var picks = 0;
      final flow = AccessoryPairingFlow(
        slowAfter: const Duration(seconds: 20),
        pick: (_) async => ++picks == 1 ? _picked('SLOW') : _picked('NEXT'),
        connect: (device) => device.id == 'SLOW' ? firstConnect.future : Future.value(true),
        release: (device) async {
          released.add(device.id);
          // Giving up access ends the attempt, as the real disconnect and removal do.
          if (!firstConnect.isCompleted) firstConnect.complete(false);
        },
      );
      flow.start();
      async.flushMicrotasks();
      expect(flow.phase, AccessoryPairingPhase.connecting);
      expect(flow.slow, isFalse);
      async.elapse(const Duration(seconds: 21));
      expect(flow.slow, isTrue);

      flow.chooseDifferent();
      async.flushMicrotasks();
      expect(released, ['SLOW']);
      expect(picks, 2);
      expect(flow.phase, AccessoryPairingPhase.connected);
      expect(flow.device?.id, 'NEXT');
      expect(flow.slow, isFalse);
      flow.dispose();
    });
  });

  test('leaving with a picked device that never connected gives it back', () async {
    final released = <String>[];
    final flow = AccessoryPairingFlow(
      pick: (_) async => _picked('ID-1'),
      connect: (_) async => false,
      release: (device) async => released.add(device.id),
    );
    await flow.start();
    flow.dispose();
    await pumpEventQueue();
    expect(released, ['ID-1']);

    final kept = <String>[];
    final connected = AccessoryPairingFlow(
      pick: (_) async => _picked('ID-2'),
      connect: (_) async => true,
      release: (device) async => kept.add(device.id),
    );
    await connected.start();
    connected.dispose();
    await pumpEventQueue();
    expect(kept, isEmpty, reason: 'a connected device stays');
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

  group('set-up devices are listed, never handed back unseen', () {
    test('several set-up devices: start lists them, nearby first, and opens no picker', () async {
      var picks = 0;
      final flow = AccessoryPairingFlow(
        skipKnown: ['saved'],
        pick: (_) async {
          picks++;
          return _picked('X');
        },
        pickNew: () async {
          picks++;
          return _picked('NEW');
        },
        connect: (_) async => true,
        devices: () async => [_device('FAR'), _device('SAVED'), _device('NEAR'), _device('LINKED')],
        nearby: (ids) async => {'NEAR': -60, 'LINKED': 0},
      );
      await flow.start();
      expect(picks, 0);
      expect(flow.phase, AccessoryPairingPhase.idle);
      expect(flow.checkingNearby, isFalse);
      expect(flow.choices.map((c) => c.device.id), ['LINKED', 'NEAR', 'SAVED', 'FAR']);
      expect(flow.choices.firstWhere((c) => c.device.id == 'SAVED').saved, isTrue);
      expect(flow.choices.firstWhere((c) => c.device.id == 'FAR').nearby, isFalse);
    });

    test('only the device in use is marked current, not every device used before', () async {
      final flow = AccessoryPairingFlow(
        skipKnown: ['OLD', 'NOW'],
        current: 'now',
        pick: (_) async => _picked('X'),
        pickNew: () async => _picked('NEW'),
        connect: (_) async => true,
        devices: () async => [_device('OLD'), _device('NOW'), _device('OTHER')],
        nearby: (_) async => const {},
      );
      await flow.start();
      expect(flow.choices.where((c) => c.saved).map((c) => c.device.id), ['NOW']);
    });

    test('without pickNew, pairing a new device opens the picker instead of looping', () async {
      var picks = 0;
      final flow = AccessoryPairingFlow(
        pick: (_) async {
          picks++;
          return _picked('NEW');
        },
        connect: (_) async => true,
        devices: () async => const [],
        nearby: (_) async => const {},
      );
      await flow.start().timeout(const Duration(seconds: 1));
      expect(picks, 1);
      expect(flow.phase, AccessoryPairingPhase.connected);
    });

    test('a row tapped while the list loads keeps its connect', () async {
      final nearbyDone = Completer<Map<String, int>>();
      final connect = Completer<bool>();
      final flow = AccessoryPairingFlow(
        pick: (_) async => _picked('X'),
        pickNew: () async => _picked('NEW'),
        connect: (_) => connect.future,
        devices: () async => [_device('ONE'), _device('TWO')],
        nearby: (_) => nearbyDone.future,
      );
      final started = flow.start();
      await Future<void>.delayed(Duration.zero);
      expect(flow.choices, hasLength(2));
      unawaited(flow.connectChoice(flow.choices.first.device));
      expect(flow.phase, AccessoryPairingPhase.connecting);
      nearbyDone.complete(const {});
      await started;
      expect(flow.phase, AccessoryPairingPhase.connecting);
      connect.complete(true);
      await Future<void>.delayed(Duration.zero);
      expect(flow.phase, AccessoryPairingPhase.connected);
    });

    test('choosing another device mid-connect stops a listed one, keeps it set up, and shows the list', () async {
      final stopped = <String>[];
      final released = <String>[];
      final connect = Completer<bool>();
      final flow = AccessoryPairingFlow(
        pick: (_) async => _picked('X'),
        pickNew: () async => _picked('NEW'),
        connect: (_) => connect.future,
        release: (device) async => released.add(device.id),
        stop: (device) async => stopped.add(device.id),
        devices: () async => [_device('ONE'), _device('TWO')],
        nearby: (_) async => const {},
      );
      await flow.start();
      unawaited(flow.connectChoice(_device('ONE')));
      expect(flow.phase, AccessoryPairingPhase.connecting);
      await flow.chooseDifferent();
      expect(stopped, ['ONE']);
      expect(released, isEmpty);
      expect(flow.phase, AccessoryPairingPhase.idle);
      expect(flow.choices, hasLength(2));
      // The stopped attempt reporting success later changes nothing.
      connect.complete(true);
      await Future<void>.delayed(Duration.zero);
      expect(flow.phase, AccessoryPairingPhase.idle);
    });

    test('a stopped attempt finishing late does not cancel the next connect\'s slow notice', () async {
      final first = Completer<bool>();
      final second = Completer<bool>();
      var calls = 0;
      final flow = AccessoryPairingFlow(
        pick: (_) async => _picked('X'),
        pickNew: () async => _picked('NEW'),
        connect: (_) => calls++ == 0 ? first.future : second.future,
        stop: (_) async {},
        devices: () async => [_device('ONE'), _device('TWO')],
        nearby: (_) async => const {},
        slowAfter: const Duration(milliseconds: 20),
      );
      await flow.start();
      unawaited(flow.connectChoice(_device('ONE')));
      await flow.chooseDifferent();
      unawaited(flow.connectChoice(_device('TWO')));
      first.complete(false);
      await Future<void>.delayed(const Duration(milliseconds: 60));
      expect(flow.phase, AccessoryPairingPhase.connecting);
      expect(flow.slow, isTrue);
      second.complete(true);
      await Future<void>.delayed(Duration.zero);
      expect(flow.phase, AccessoryPairingPhase.connected);
    });

    test('pairing a new device first gives back a fresh pick that failed', () async {
      final released = <String>[];
      var picks = 0;
      final flow = AccessoryPairingFlow(
        pick: (_) async => _picked('X'),
        pickNew: () async => picks++ == 0 ? _picked('FRESH') : const AccessoryPick(AccessoryPickOutcome.cancelled),
        connect: (_) async => false,
        release: (device) async => released.add(device.id),
        devices: () async => const [],
        nearby: (_) async => const {},
      );
      await flow.start();
      expect(flow.phase, AccessoryPairingPhase.failed);
      await flow.pairNew();
      expect(released, ['FRESH']);
    });

    test('one set-up device is listed too, and connects only when chosen', () async {
      final connected = <String>[];
      final flow = AccessoryPairingFlow(
        pick: (_) async => _picked('X', known: true),
        pickNew: () async => _picked('NEW'),
        connect: (device) async {
          connected.add(device.id);
          return true;
        },
        devices: () async => [_device('ONLY')],
        nearby: (_) async => const {},
      );
      await flow.start();
      expect(connected, isEmpty);
      expect(flow.choices.single.device.id, 'ONLY');
      await flow.connectChoice(flow.choices.single.device);
      expect(connected, ['ONLY']);
      expect(flow.phase, AccessoryPairingPhase.connected);
    });

    test('nothing set up: start opens the picker for a new device', () async {
      var newPicks = 0;
      final flow = AccessoryPairingFlow(
        pick: (_) async => throw StateError('the hand-back path must not run'),
        pickNew: () async {
          newPicks++;
          return _picked('NEW');
        },
        connect: (_) async => true,
        devices: () async => const [],
        nearby: (_) async => const {},
      );
      await flow.start();
      expect(newPicks, 1);
      expect(flow.phase, AccessoryPairingPhase.connected);
      expect(flow.device?.id, 'NEW');
    });

    test('a listed device that does not connect stays listed and can be tried again', () async {
      var attempts = 0;
      final flow = AccessoryPairingFlow(
        pick: (_) async => _picked('X'),
        connect: (_) async => ++attempts > 1,
        devices: () async => [_device('A'), _device('B')],
        nearby: (_) async => const {},
      );
      await flow.start();
      await flow.connectChoice(_device('A'));
      expect(flow.phase, AccessoryPairingPhase.failed);
      expect(flow.failure, AccessoryPairingFailure.connectFailed);
      expect(flow.device?.id, 'A');
      await flow.loadChoices();
      expect(flow.choices.map((c) => c.device.id), containsAll(['A', 'B']));
      await flow.connectChoice(_device('A'));
      expect(flow.phase, AccessoryPairingPhase.connected);
    });

    test('removing a device drops it from the list; a failed removal keeps it', () async {
      var listed = [_device('OLD'), _device('MINE')];
      final flow = AccessoryPairingFlow(
        pick: (_) async => _picked('X'),
        connect: (_) async => true,
        devices: () async => listed,
        nearby: (_) async => const {},
        remove: (device) async {
          if (device.id == 'STUCK') return false;
          listed = listed.where((d) => d.id != device.id).toList();
          return true;
        },
      );
      await flow.loadChoices();
      expect(await flow.removeChoice(_device('OLD')), isTrue);
      await pumpEventQueue();
      expect(flow.choices.map((c) => c.device.id), ['MINE']);
      listed = [...listed, _device('STUCK')];
      await flow.loadChoices();
      expect(await flow.removeChoice(_device('STUCK')), isFalse);
      await pumpEventQueue();
      expect(flow.choices.map((c) => c.device.id), containsAll(['MINE', 'STUCK']));
    });

    test('a sheet closed under the list starts over once the last listed device is gone', () async {
      const empty = AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true));
      var listed = [_device('ONLY')];
      final flow = AccessoryPairingFlow(
        pick: (_) async => empty,
        pickNew: () async => empty,
        connect: (_) async => true,
        devices: () async => listed,
        nearby: (_) async => const {},
        remove: (device) async {
          listed = listed.where((d) => d.id != device.id).toList();
          return true;
        },
      );
      await flow.loadChoices();
      await flow.pairNew();
      expect(flow.phase, AccessoryPairingPhase.cancelled);
      expect(await flow.removeChoice(_device('ONLY')), isTrue);
      expect(flow.phase, AccessoryPairingPhase.idle, reason: 'removed in the app');
      expect(flow.nothingFound, isFalse);

      // Removed in Settings → the app → Accessories: the reload finds none.
      listed = [_device('ONLY')];
      await flow.loadChoices();
      await flow.pairNew();
      expect(flow.phase, AccessoryPairingPhase.cancelled);
      listed = [];
      await flow.loadChoices();
      expect(flow.phase, AccessoryPairingPhase.idle, reason: 'removed in Settings');

      // Nothing was listed when the sheet closed (back from the sheet, the page reloads): it stays.
      await flow.pairNew();
      await flow.loadChoices();
      expect(flow.phase, AccessoryPairingPhase.cancelled);
      expect(flow.nothingFound, isTrue);
    });

    test('the list shows before the nearby check ends', () async {
      final seen = Completer<Map<String, int>>();
      final flow = AccessoryPairingFlow(
        pick: (_) async => _picked('X'),
        connect: (_) async => true,
        devices: () async => [_device('A')],
        nearby: (_) => seen.future,
      );
      final loading = flow.loadChoices();
      await pumpEventQueue();
      expect(flow.choices.single.nearby, isFalse);
      expect(flow.checkingNearby, isTrue);
      seen.complete({'A': -50});
      await loading;
      expect(flow.checkingNearby, isFalse);
      expect(flow.choices.single.rssi, -50);
    });

    test('closing the sheet from Pair a New Device rechecks the listed devices and keeps the list', () async {
      // Apple's sheet hides devices already set up for this app: someone looking for one closes it.
      var loads = 0;
      var nearbyChecks = 0;
      final flow = AccessoryPairingFlow(
        pick: (_) async => _picked('X'),
        pickNew: () async => const AccessoryPick(AccessoryPickOutcome.cancelled),
        connect: (_) async => true,
        devices: () async {
          loads++;
          return [_device('MINE')];
        },
        nearby: (_) async => {if (++nearbyChecks > 1) 'MINE': -55},
      );
      await flow.start();
      expect(loads, 1);
      expect(flow.choices.single.nearby, isFalse);
      await flow.pairNew();
      await pumpEventQueue();
      expect(flow.phase, AccessoryPairingPhase.cancelled);
      expect(loads, 2);
      expect(flow.choices.single.device.id, 'MINE');
      expect(flow.choices.single.rssi, -55, reason: 'the device in hand now shows as nearby');
    });

    test('a still-empty list reloads once after a close without probing nearby', () async {
      var loads = 0;
      final flow = AccessoryPairingFlow(
        pick: (_) async => _picked('X'),
        pickNew: () async => const AccessoryPick(AccessoryPickOutcome.cancelled),
        connect: (_) async => true,
        devices: () async {
          loads++;
          return const [];
        },
        nearby: (_) async => fail('no authorized identifiers to probe'),
      );
      await flow.start();
      await pumpEventQueue();
      expect(flow.phase, AccessoryPairingPhase.cancelled);
      expect(loads, 2);
    });
  });
}
