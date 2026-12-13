import 'dart:async';
import 'dart:typed_data';
import 'dart:ui';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/secure_link.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';

const _id = 'AA:BB:CC:DD:EE:01';
const _iosRejected = 'Error Domain=CBATTErrorDomain Code=15 "Encryption is insufficient."';
const _iosStaleKey = 'Error Domain=CBErrorDomain Code=14 "Peer removed pairing information"';
const _iosNotAdmitted = 'Error Domain=CBATTErrorDomain Code=8 "Authorization is insufficient."';

final _services = [
  BleService(uuid: OmiDeviceConnection.featuresServiceUuid, characteristicUuids: [
    OmiDeviceConnection.featuresCharacteristicUuid,
  ]),
  BleService(uuid: timeSyncServiceUuid, characteristicUuids: [
    timeSyncWriteCharacteristicUuid,
    timeSyncReadCharacteristicUuid,
  ]),
  BleService(uuid: storageDataStreamServiceUuid, characteristicUuids: [
    storageDataStreamCharacteristicUuid,
    storageReadControlCharacteristicUuid,
  ]),
];

/// A pendant in recovery mode: diagnostics and the update service only, no
/// features characteristic and nothing protected.
final _recoveryServices = [
  BleService(uuid: '19b10040-e8f2-537e-4f6c-d104768a1214', characteristicUuids: [
    '19b10042-e8f2-537e-4f6c-d104768a1214',
    '19b10043-e8f2-537e-4f6c-d104768a1214',
  ]),
  BleService(uuid: '8d53dc1d-1db7-4cd3-868b-8a527460aa84', characteristicUuids: [
    'da2e7828-fbce-4e01-ae9e-261174997c48',
  ]),
];

/// A saved 3.0.21 pendant that now runs firmware with the encrypted-link bit,
/// as after the OTA: its metadata already qualifies for the custody probe.
BtDevice _savedDevice() => BtDevice(id: _id, name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.21');

/// Native, as the Pigeon channels see it: the ready event arrives through
/// [BleBridge], exactly as on a device.
class _Native {
  int? features = OmiFeatures.encryptedLink | OmiFeatures.captureMute;
  FutureOr<bool> Function()? isConnectedHook;
  Future<void> Function()? unmanageHook;
  bool connected = true;
  final calls = <String>[];

  /// Answers the next protected read; null keeps it pending.
  FutureOr<Object> Function(int attempt) probe = (_) => Uint8List(4);
  int probes = 0;
  bool readyOnManage = true;

  /// The GATT table the pendant shows on its next link.
  List<BleService> services = _services;

  final _channels = <String>{};

  void install() {
    _handle('getBluetoothState', (_) async => ['on']);
    _handle('manageDevice', (_) async {
      calls.add('manage');
      if (readyOnManage) BleBridge.instance.onDeviceReady(_id, services);
      return <Object?>[];
    });
    _handle('unmanageDevice', (_) async {
      calls.add('unmanage');
      await unmanageHook?.call();
      return <Object?>[];
    });
    _handle('isPeripheralConnected', (_) async {
      final result = isConnectedHook != null ? await isConnectedHook!() : connected;
      return [result];
    });
    _handle('readCharacteristic', (message) async {
      final args = (message! as List<Object?>).cast<String>();
      final characteristic = args[2];
      calls.add('read:$characteristic');
      if (characteristic == OmiDeviceConnection.featuresCharacteristicUuid) {
        final value = features;
        if (value == null) return ['Exception', 'Read failed with status 133', null];
        return [(ByteData(4)..setUint32(0, value, Endian.little)).buffer.asUint8List()];
      }
      if (characteristic == timeSyncReadCharacteristicUuid) {
        final answer = await probe(probes++);
        if (answer is String) return [answer, 'NSError', null];
        return [answer];
      }
      return [Uint8List(0)];
    });
    _handle('writeCharacteristic', (message) async {
      calls.add('write:${(message! as List<Object?>)[2]}');
      return <Object?>[];
    });
    _handle('subscribeCharacteristic', (message) async {
      calls.add('subscribe:${(message! as List<Object?>)[2]}');
      return <Object?>[];
    });
    _handle('unsubscribeCharacteristic', (_) async => <Object?>[]);
    _handle('setCaptureAuthorized', (_) async => <Object?>[]);
  }

  void _handle(String method, Future<Object?> Function(Object? message) handler) {
    final name = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
    _channels.add(name);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(name, (data) async {
      final reply = await handler(BleHostApi.pigeonChannelCodec.decodeMessage(data));
      return BleHostApi.pigeonChannelCodec.encodeMessage(reply);
    });
  }

  void uninstall() {
    for (final name in _channels) {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(name, null);
    }
  }

  /// Host calls that touch a protected characteristic (anything but the
  /// features bitmap and the secure-link probe).
  Iterable<String> get protectedTraffic => calls.where((c) =>
      (c.startsWith('read:') || c.startsWith('write:') || c.startsWith('subscribe:')) &&
      c != 'read:${OmiDeviceConnection.featuresCharacteristicUuid}' &&
      c != 'read:$timeSyncReadCharacteristicUuid');
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late _Native native;
  final losses = <(String, PairingLoss)>[];

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    BleBridge.instance.resetBondedLinkPendantsForTest();
    BleBridge.instance.clearPeripheralForTesting(_id);
    losses.clear();
    BleBridge.instance.pairingLostCallback = (id, loss) => losses.add((id, loss));
    OmiDeviceConnection.pairingPromptBudget = const Duration(seconds: 30);
    OmiDeviceConnection.rejectedRetryDelay = const Duration(milliseconds: 5);
    NativeBleTransport.secureLinkRetryDelays = const [Duration(milliseconds: 10), Duration(milliseconds: 10)];
    native = _Native()..install();
  });

  tearDown(() {
    OmiDeviceConnection.rejectedRetryDelay = const Duration(seconds: 5);
    NativeBleTransport.secureLinkRetryDelays = const [
      Duration(seconds: 2),
      Duration(seconds: 5),
      Duration(seconds: 15),
    ];
    native.uninstall();
    BleBridge.instance.pairingLostCallback = null;
    BleBridge.instance.clearPeripheralForTesting(_id);
  });

  OmiDeviceConnection connection() => OmiDeviceConnection(_savedDevice(), NativeBleTransport(_id));

  test('custody, time sync and capture wait for a protected read on the real connected event', () async {
    final answer = Completer<Object>();
    native.probe = (_) => answer.future;
    final omi = connection();
    final connected = omi.connect();

    await pumpEventQueue();
    expect(native.calls, contains('read:$timeSyncReadCharacteristicUuid'));
    expect(native.protectedTraffic, isEmpty);
    expect(omi.status, isNot(DeviceConnectionState.connected));

    answer.complete(Uint8List(4));
    await connected;

    expect(omi.status, DeviceConnectionState.connected);
    expect(native.calls, contains('write:$timeSyncWriteCharacteristicUuid'));
    final probe = native.calls.indexOf('read:$timeSyncReadCharacteristicUuid');
    expect(native.calls.indexWhere((c) => native.protectedTraffic.contains(c)), greaterThan(probe));
    expect(BleBridge.instance.isBondedLinkPendant(_id), isTrue);
    expect(losses, isEmpty);
  });

  test('firmware without the encrypted-link bit is admitted without a protected read', () async {
    native.features = OmiFeatures.captureMute;
    final omi = connection();
    await omi.connect();

    expect(native.calls, isNot(contains('read:$timeSyncReadCharacteristicUuid')));
    expect(native.calls, contains('write:$timeSyncWriteCharacteristicUuid'));
    expect(BleBridge.instance.isBondedLinkPendant(_id), isFalse);
  });

  test('a pairing the pendant refuses names this device and sends nothing protected', () async {
    native.probe = (_) => _iosRejected;
    await expectLater(connection().connect(), throwsA(isA<DeviceConnectionException>()));

    // Ambiguous until the retries ran out: never refused on the first error.
    expect(native.probes, 3);
    expect(losses, [(_id, PairingLoss.refused)]);
    expect(native.protectedTraffic, isEmpty);
  });

  test('an ATT error while the prompt is open stays in the pairing flow', () async {
    native.probe = (attempt) => attempt < 2 ? _iosRejected : Uint8List(4);
    final omi = connection();
    await omi.connect();

    expect(native.probes, 3);
    expect(omi.status, DeviceConnectionState.connected);
    expect(losses, isEmpty);
  });

  test('a link the pendant is still admitting is retried, not refused', () async {
    native.probe = (attempt) => attempt < 3 ? _iosNotAdmitted : Uint8List(4);
    final omi = connection();
    await omi.connect();

    expect(native.probes, 4); // more than the rejected budget: not counted as a refusal
    expect(omi.status, DeviceConnectionState.connected);
    expect(losses, isEmpty);
  });

  test('a pairing outcome for a replaced link is never reported', () async {
    final omi = connection();
    await omi.connect();
    await pumpEventQueue();

    await BleBridge.instance.onPeripheralDisconnected(_id, 'gatt_status_8');
    final stale = Completer<Object>();
    native.probe = (attempt) => attempt == 1 ? stale.future : Uint8List(4);
    BleBridge.instance.onDeviceReady(_id, _services); // link 2, still proving
    await pumpEventQueue();
    await BleBridge.instance.onPeripheralDisconnected(_id, 'gatt_status_8');
    BleBridge.instance.onDeviceReady(_id, _services); // link 3 replaces it
    await pumpEventQueue();
    expect(omi.status, DeviceConnectionState.connected);

    stale.complete(_iosStaleKey); // link 2's answer arrives late
    await pumpEventQueue();
    expect(losses, isEmpty);
    expect(omi.status, DeviceConnectionState.connected);
  });

  test('a saved link refused for a transient reason is retried on the same link', () async {
    native.features = OmiFeatures.captureMute; // not yet known to need an encrypted link
    final omi = connection();
    await omi.connect();
    await BleBridge.instance.onPeripheralDisconnected(_id, 'gatt_status_8');

    native.features = null; // the first gate run cannot read the bitmap
    BleBridge.instance.onDeviceReady(_id, _services);
    await Future<void>.delayed(const Duration(milliseconds: 1200));
    expect(omi.status, DeviceConnectionState.disconnected);
    native.features = OmiFeatures.encryptedLink;
    await Future<void>.delayed(const Duration(milliseconds: 1500));

    expect(omi.status, DeviceConnectionState.connected);
    expect(native.calls.where((c) => c == 'unmanage'), isEmpty);
    expect(losses, isEmpty);
  });

  test('a replacement link during the retry connectivity check stops the old retry', () async {
    native.features = OmiFeatures.captureMute;
    final omi = connection();
    await omi.connect();
    await BleBridge.instance.onPeripheralDisconnected(_id, 'gatt_status_8');

    // The saved link's features read keeps failing: the gate refuses it, and its
    // retry waits on the connectivity check.
    final parked = Completer<void>();
    final stillConnected = Completer<bool>();
    native.features = null;
    native.isConnectedHook = () {
      if (!parked.isCompleted) parked.complete();
      return stillConnected.future;
    };
    BleBridge.instance.onDeviceReady(_id, _services);
    await parked.future.timeout(const Duration(seconds: 20));

    // A replacement link arrives and is admitted meanwhile.
    native.isConnectedHook = null;
    native.features = OmiFeatures.encryptedLink;
    BleBridge.instance.onDeviceReady(_id, _services);
    await pumpEventQueue();
    expect(omi.status, DeviceConnectionState.connected);
    int featureReads() =>
        native.calls.where((c) => c == 'read:${OmiDeviceConnection.featuresCharacteristicUuid}').length;
    final reads = featureReads();
    final probes = native.probes;

    // The old link's check answers late. Its retry must stop: rerunning the gate
    // would read and probe again and supersede the admitted replacement.
    stillConnected.complete(true);
    await Future<void>.delayed(const Duration(milliseconds: 300));
    expect(featureReads(), reads);
    expect(native.probes, probes);
    expect(omi.status, DeviceConnectionState.connected);
    expect(losses, isEmpty);
  });

  test('a saved link the gate keeps refusing is retired for a fresh connection', () async {
    native.features = OmiFeatures.captureMute;
    final omi = connection();
    await omi.connect();
    await BleBridge.instance.onPeripheralDisconnected(_id, 'gatt_status_8');
    native.features = null;
    native.readyOnManage = false;
    BleBridge.instance.onDeviceReady(_id, _services);
    await Future<void>.delayed(const Duration(milliseconds: 4500));

    expect(native.calls, containsAllInOrder(['unmanage', 'manage']));
    expect(omi.status, DeviceConnectionState.disconnected);
    expect(losses, isEmpty);
  });

  test('a connect made while a refused link is being retired keeps its own attempt', () async {
    native.features = OmiFeatures.captureMute;
    final omi = connection();
    await omi.connect();
    await BleBridge.instance.onPeripheralDisconnected(_id, 'gatt_status_8');
    native.features = null;
    native.readyOnManage = false;
    final release = Completer<void>();
    native.unmanageHook = () => release.future;
    BleBridge.instance.onDeviceReady(_id, _services);
    for (var i = 0; i < 200 && !native.calls.contains('unmanage'); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }
    expect(native.calls, contains('unmanage'));

    // The replacement attempt: a connect from above while the retirement's unmanage is pending.
    native.unmanageHook = null;
    native.features = OmiFeatures.captureMute;
    native.readyOnManage = true;
    final manages = native.calls.where((call) => call == 'manage').length;
    await omi.connect();
    release.complete();
    await Future<void>.delayed(const Duration(milliseconds: 200));

    expect(native.calls.where((call) => call == 'manage').length, manages + 1);
    expect(omi.status, DeviceConnectionState.connected);
  });

  test('a key the pendant forgot is a stale key', () async {
    native.probe = (_) => _iosStaleKey;
    await expectLater(connection().connect(), throwsA(isA<DeviceConnectionException>()));

    expect(losses, [(_id, PairingLoss.staleKey)]);
    expect(native.protectedTraffic, isEmpty);
  });

  test('a pairing prompt still on screen is retried, then counted as cancelled', () async {
    OmiDeviceConnection.pairingPromptBudget = const Duration(milliseconds: 300);
    native.probe = (_) => Completer<Object>().future; // never answered
    await expectLater(connection().connect(), throwsA(isA<DeviceConnectionException>()));

    expect(losses, [(_id, PairingLoss.cancelled)]);
    expect(native.protectedTraffic, isEmpty);
  });

  test('a prompt answered after a slow first read still admits the link', () async {
    OmiDeviceConnection.pairingPromptBudget = const Duration(seconds: 5);
    native.probe = (attempt) => attempt == 0 ? 'Exception: Read timed out' : Uint8List(4);
    final omi = connection();
    await omi.connect();

    expect(native.probes, 2);
    expect(omi.status, DeviceConnectionState.connected);
    expect(losses, isEmpty);
  });

  test('a link that drops mid-pairing is an ordinary disconnect', () async {
    native.probe = (_) {
      native.connected = false;
      return 'Exception: Peripheral disconnected';
    };
    await expectLater(connection().connect(), throwsA(isA<DeviceConnectionException>()));

    expect(losses, isEmpty);
  });

  test('native reconnect runs the gate again before anything is resubscribed', () async {
    final omi = connection();
    omi.transport.getCharacteristicStream(storageDataStreamServiceUuid, storageDataStreamCharacteristicUuid);
    await omi.connect();
    await pumpEventQueue();
    final firstLink = native.calls.length;

    await BleBridge.instance.onPeripheralDisconnected(_id, 'gatt_status_8');
    expect(omi.status, DeviceConnectionState.disconnected);
    final answer = Completer<Object>();
    native.probe = (_) => answer.future;
    BleBridge.instance.onDeviceReady(_id, _services); // native auto-reconnect: no connect() call
    await pumpEventQueue();

    final secondLink = native.calls.sublist(firstLink);
    expect(secondLink, contains('read:${OmiDeviceConnection.featuresCharacteristicUuid}'));
    expect(secondLink, contains('read:$timeSyncReadCharacteristicUuid'));
    expect(secondLink.where((c) => c.startsWith('subscribe:')), isEmpty);
    expect(omi.status, DeviceConnectionState.disconnected);

    answer.complete(Uint8List(4));
    await pumpEventQueue();
    expect(omi.status, DeviceConnectionState.connected);
    expect(native.calls.sublist(firstLink), contains('subscribe:$storageDataStreamCharacteristicUuid'));
  });

  test('an unreadable features bitmap is never cached as legacy firmware', () async {
    native.features = null;
    await expectLater(connection().connect(), throwsA(isA<DeviceConnectionException>()));
    expect(native.calls, isNot(contains('read:$timeSyncReadCharacteristicUuid')));

    // Next link: the bitmap reads, and the pendant is gated as it should be.
    native.features = OmiFeatures.encryptedLink;
    native.calls.clear();
    final omi = connection();
    await omi.connect();
    expect(native.calls, contains('read:$timeSyncReadCharacteristicUuid'));
    expect(await omi.getFeatures(), OmiFeatures.encryptedLink);
  });

  test('a known secure pendant stays gated when its features read fails', () async {
    BleBridge.instance.markBondedLinkPendant(_id);
    native.features = null;
    native.probe = (_) => _iosRejected;
    await expectLater(connection().connect(), throwsA(isA<DeviceConnectionException>()));

    expect(losses, [(_id, PairingLoss.refused)]);
    expect(native.calls, contains('read:$timeSyncReadCharacteristicUuid'));
  });

  test('the secure classification survives a cold launch', () async {
    BleBridge.instance.markBondedLinkPendant(_id.toLowerCase());
    BleBridge.instance.resetBondedLinkPendantsForTest();

    expect(BleBridge.instance.isBondedLinkPendant(_id), isTrue);
  });

  test('native pairing failures are scoped to the failing device', () async {
    await BleBridge.instance.onPeripheralDisconnected('limitless-1', 'pairing_lost');
    await BleBridge.instance.onPeripheralDisconnected(_id, 'pairing_refused');
    await BleBridge.instance.onPeripheralDisconnected(_id, 'pairing_cancelled');
    await BleBridge.instance.onPeripheralDisconnected(_id, 'gatt_status_8');

    expect(losses, [
      ('LIMITLESS-1', PairingLoss.staleKey),
      (_id, PairingLoss.refused),
      (_id, PairingLoss.cancelled),
    ]);
    // Only the CV1 secure-link flow refuses or cancels natively.
    expect(BleBridge.instance.isBondedLinkPendant('limitless-1'), isFalse);
    expect(BleBridge.instance.isBondedLinkPendant(_id), isTrue);
  });

  // The owner flows a bonding release must not break. Firmware halves:
  // omi/firmware/tests/test_button_boot_held.c (taps, reset gesture) and
  // omi/firmware/omi/tests/test_bond_policy.c (window, one bond, recovery).
  group('owner flows', () {
    /// Lets the gate's short retry delays run.
    Future<void> settle() async {
      await Future<void>.delayed(const Duration(milliseconds: 150));
      await pumpEventQueue();
    }

    /// Index of the first protected call after the last secure-link probe, or
    /// -1 when the link never carried protected traffic.
    int firstProtectedAfterProbe() {
      final probe = native.calls.lastIndexOf('read:$timeSyncReadCharacteristicUuid');
      final first = native.calls.indexWhere((c) => native.protectedTraffic.contains(c));
      expect(first == -1 || first > probe, isTrue, reason: 'protected traffic before the link was secured');
      return first;
    }

    test('app first, then firmware: the saved pendant comes back after one tap, with no new setup', () async {
      // The updated app on the previous firmware: no pairing, nothing changes.
      native.features = OmiFeatures.captureMute;
      final omi = connection();
      await omi.connect();
      await pumpEventQueue();
      expect(omi.status, DeviceConnectionState.connected);
      expect(native.calls, isNot(contains('read:$timeSyncReadCharacteristicUuid')));
      expect(BleBridge.instance.isBondedLinkPendant(_id), isFalse);

      // The firmware update reboots the pendant; native reconnects the saved
      // device. The pairing prompt stays open until the owner taps and accepts.
      await BleBridge.instance.onPeripheralDisconnected(_id, 'gatt_status_8');
      native.features = OmiFeatures.encryptedLink | OmiFeatures.captureMute;
      native.probe = (attempt) => attempt < 2 ? _iosRejected : Uint8List(4);
      native.calls.clear();
      BleBridge.instance.onDeviceReady(_id, _services);
      await settle();

      expect(omi.status, DeviceConnectionState.connected);
      expect(native.probes, 3);
      expect(firstProtectedAfterProbe(), isNot(-1));
      expect(BleBridge.instance.isBondedLinkPendant(_id), isTrue);
      expect(losses, isEmpty);
    });

    test('a new phone is refused with reset guidance, then pairs after the reset gesture', () async {
      // The pendant still holds the previous phone's bond and has no window open.
      native.probe = (_) => _iosRejected;
      await expectLater(connection().connect(), throwsA(isA<DeviceConnectionException>()));
      expect(losses, [(_id, PairingLoss.refused)]);
      expect(native.protectedTraffic, isEmpty);
      final guidance = pendantPairingMessage(lookupAppLocalizations(const Locale('en')), PairingLoss.refused);
      expect(guidance, contains('paired with another phone'));
      expect(guidance, contains('hold it for 3 seconds'));

      // Double tap, then a 3 s hold: the pendant clears the bond and opens a window.
      losses.clear();
      native.calls.clear();
      native.probes = 0;
      native.probe = (attempt) => attempt == 0 ? _iosRejected : Uint8List(4);
      final omi = connection();
      await omi.connect();

      expect(omi.status, DeviceConnectionState.connected);
      expect(firstProtectedAfterProbe(), isNot(-1));
      expect(losses, isEmpty);
    });

    test('a pendant reset while this phone keeps its key asks to forget it, then pairs again', () async {
      native.probe = (_) => _iosStaleKey;
      await expectLater(connection().connect(), throwsA(isA<DeviceConnectionException>()));
      expect(losses, [(_id, PairingLoss.staleKey)]);
      expect(native.protectedTraffic, isEmpty);
      final l10n = lookupAppLocalizations(const Locale('en'));
      expect(pendantPairingMessage(l10n, PairingLoss.staleKey), contains('Forget Omi in Bluetooth settings'));
      expect(
          pendantPairingMessage(l10n, PairingLoss.staleKey), isNot(pendantPairingMessage(l10n, PairingLoss.refused)));

      // Forgotten in Bluetooth settings, one tap on the pendant: a fresh pairing.
      losses.clear();
      native.calls.clear();
      native.probe = (_) => Uint8List(4);
      final omi = connection();
      await omi.connect();

      expect(omi.status, DeviceConnectionState.connected);
      expect(firstProtectedAfterProbe(), isNot(-1));
      expect(losses, isEmpty);
    });

    test('a pendant in recovery mode is reachable without pairing, and gated again once it is back', () async {
      // An interrupted update left the pendant in recovery: it shows no
      // features characteristic and accepts no pairing.
      BleBridge.instance.markBondedLinkPendant(_id);
      native.services = _recoveryServices;
      native.probe = (_) => _iosRejected;
      final omi = connection();
      await omi.connect();

      expect(omi.status, DeviceConnectionState.connected);
      expect(native.calls, isNot(contains('read:$timeSyncReadCharacteristicUuid')));
      expect(losses, isEmpty);

      // The retried update boots the normal firmware: the gate applies again.
      await BleBridge.instance.onPeripheralDisconnected(_id, 'gatt_status_8');
      native.probe = (_) => Uint8List(4);
      native.calls.clear();
      BleBridge.instance.onDeviceReady(_id, _services);
      await settle();

      expect(omi.status, DeviceConnectionState.connected);
      expect(native.calls, contains('read:$timeSyncReadCharacteristicUuid'));
      expect(firstProtectedAfterProbe(), isNot(-1));
      expect(losses, isEmpty);
    });
  });

  test('protected read errors classify by platform message', () {
    expect(classifyProtectedReadError(PlatformException(code: _iosRejected)), ProtectedReadOutcome.rejected);
    expect(classifyProtectedReadError(PlatformException(code: _iosStaleKey)), ProtectedReadOutcome.staleKey);
    expect(
      classifyProtectedReadError(PlatformException(code: 'Exception', message: 'Read failed with status 5')),
      ProtectedReadOutcome.rejected,
    );
    expect(
      classifyProtectedReadError(PlatformException(code: 'Exception', message: 'Read failed with status 137')),
      ProtectedReadOutcome.staleKey,
    );
    expect(
      classifyProtectedReadError(PlatformException(code: 'Exception', message: 'Read failed with status 133')),
      ProtectedReadOutcome.failed,
    );
    expect(classifyProtectedReadError(PlatformException(code: _iosNotAdmitted)), ProtectedReadOutcome.notAdmitted);
    expect(
      classifyProtectedReadError(PlatformException(code: 'Exception', message: 'Read failed with status 8')),
      ProtectedReadOutcome.notAdmitted,
    );
  });
}
