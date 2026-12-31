import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:geolocator/geolocator.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/capture/conversation_location_capture.dart';
import 'package:omi/services/devices/device_last_seen_store.dart';
import 'package:omi/services/devices/device_last_seen_tracker.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';

const _id = 'aa:bb:01';
final _t0 = DateTime.utc(2026, 12, 28, 12);

Geolocation _fix(double latitude, DateTime at) =>
    Geolocation(latitude: latitude, longitude: -122.4, accuracy: 12, time: at);

BtDevice _device(String id) => BtDevice(id: id, name: 'Omi', type: DeviceType.omi, rssi: -50);

/// Answers each capture when the test says so.
class _Location implements ConversationLocationCapture {
  final requests = <Completer<Geolocation?>>[];
  final prompts = <bool>[];

  @override
  Future<Geolocation?> capture({bool promptIfDenied = true}) {
    prompts.add(promptIfDenied);
    requests.add(Completer());
    return requests.last.future;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final store = DeviceLastSeenStore();

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().btDeviceSet(_device(_id));
  });

  group('store', () {
    test('a record survives a relaunch and is found by any spelling of the id', () async {
      store.recordConnected(_id, _t0);
      store.recordDisconnected(_id, _t0.add(const Duration(hours: 1)), batteryLevel: 72);
      expect(
        store.attachLocation(_id, _fix(37.7, _t0.add(const Duration(minutes: 59))),
            seenAt: _t0.add(const Duration(hours: 1))),
        isTrue,
      );
      SharedPreferences.resetStatic();
      await SharedPreferencesUtil.init();

      final record = store.read(' AA:BB:01 ')!;
      expect(record.latitude, 37.7);
      expect(record.longitude, -122.4);
      expect(record.accuracyMeters, 12);
      expect(record.locationCapturedAt, _t0.add(const Duration(minutes: 59)));
      expect(record.lastConnectedAt, _t0);
      expect(record.disconnectedAt, _t0.add(const Duration(hours: 1)));
      expect(record.batteryLevel, 72);
    });

    test('one record per device, replaced by each disconnect', () {
      store.recordDisconnected(_id, _t0, batteryLevel: 72);
      store.recordConnected(_id.toUpperCase(), _t0.add(const Duration(hours: 1)));
      store.recordDisconnected(_id, _t0.add(const Duration(hours: 2)), batteryLevel: 40);
      expect(store.read(_id)!.disconnectedAt, _t0.add(const Duration(hours: 2)));
      expect(store.read(_id)!.batteryLevel, 40);
      final keys = SharedPreferencesUtil.rawPreferences!.getKeys().where((key) => key.startsWith('deviceLastSeen'));
      expect(keys, hasLength(1));
    });

    test('repeated reports of one drop keep its first time and battery', () {
      store.recordDisconnected(_id, _t0, batteryLevel: 72);
      expect(store.recordDisconnected(_id, _t0.add(const Duration(seconds: 1))), isFalse);
      expect(store.read(_id)!.disconnectedAt, _t0);
      expect(store.read(_id)!.batteryLevel, 72);
    });

    for (final level in [-1, 101]) {
      test('a battery of $level is unknown', () {
        store.recordDisconnected(_id, _t0, batteryLevel: level);
        expect(store.read(_id)!.batteryLevel, isNull);
      });
    }

    test('a corrupt record reads as none', () async {
      store.recordDisconnected(_id, _t0);
      final key =
          SharedPreferencesUtil.rawPreferences!.getKeys().singleWhere((key) => key.startsWith('deviceLastSeen'));
      await SharedPreferencesUtil().saveString(key, '{oops');
      expect(store.read(_id), isNull);
    });

    test('Forget Device erases it, and a drop that lands later cannot bring it back', () async {
      store.recordDisconnected(_id, _t0);
      await SharedPreferencesUtil().btDeviceForget(_id.toUpperCase());
      expect(store.read(_id), isNull);
      expect(store.recordDisconnected(_id, _t0), isFalse);
      expect(store.read(_id), isNull);
    });

    test('forgetting one device keeps the record of another', () async {
      await SharedPreferencesUtil().btDeviceAdd(_device('other'));
      store.recordDisconnected(_id, _t0);
      store.recordDisconnected('other', _t0);
      await SharedPreferencesUtil().btDeviceForget('other');
      expect(store.read('other'), isNull);
      expect(store.read(_id), isNotNull);
    });

    for (final (name, clear) in [
      ('Sign Out', clearPreferencesForSignOut),
      ('account deletion', () => clearPreferencesForDeletion()),
    ]) {
      test('$name erases it', () async {
        store.recordDisconnected(_id, _t0);
        await clear();
        expect(
            SharedPreferencesUtil.rawPreferences!.getKeys().where((key) => key.startsWith('deviceLastSeen')), isEmpty);
      });
    }

    test('another account on this phone does not see it', () {
      store.recordDisconnected(_id, _t0);
      SharedPreferencesUtil().uid = 'other-account';
      expect(store.read(_id), isNull);
    });

    test('a fix from well after the drop is where the phone went, so it is refused', () {
      store.recordDisconnected(_id, _t0);
      expect(store.attachLocation(_id, _fix(1, _t0.add(const Duration(hours: 1))), seenAt: _t0), isFalse);
      expect(store.read(_id)!.hasLocation, isFalse);
    });

    test('an older fix does not replace a newer one', () {
      store.recordDisconnected(_id, _t0);
      store.attachLocation(_id, _fix(1, _t0), seenAt: _t0);
      expect(store.attachLocation(_id, _fix(2, _t0.subtract(const Duration(minutes: 1))), seenAt: _t0), isFalse);
      expect(store.read(_id)!.latitude, 1);
    });
  });

  group('tracker', () {
    late _Location location;
    late DateTime now;
    late int changes;
    late DeviceLastSeenTracker tracker;

    setUp(() {
      location = _Location();
      now = _t0;
      changes = 0;
      tracker = DeviceLastSeenTracker(clock: () => now, location: location, onChanged: () => changes++);
    });

    test('a drop is on disk before the location answers, keeps the connected fix, and never prompts', () async {
      final connected = tracker.refreshWhileConnected(_id);
      location.requests.single.complete(_fix(1, now));
      await connected;

      now = now.add(const Duration(hours: 1));
      final lost = tracker.linkLost(_id, batteryLevel: 55);
      expect(store.read(_id)!.disconnectedAt, now);
      expect(store.read(_id)!.batteryLevel, 55);
      expect(store.read(_id)!.latitude, 1);

      location.requests.last.complete(_fix(2, now));
      await lost;
      expect(store.read(_id)!.latitude, 2);
      expect(changes, 2);
      expect(location.prompts, [false, false]);
    });

    test('a slow fix cannot land on a newer disconnect', () async {
      final first = tracker.linkLost(_id, batteryLevel: 55);
      now = now.add(const Duration(seconds: 2));
      tracker.linkUp(_id);
      now = now.add(const Duration(seconds: 2));
      final second = tracker.linkLost(_id, batteryLevel: 54);
      location.requests[1].complete(_fix(2, now));
      await second;
      location.requests[0].complete(_fix(1, now));
      await first;
      expect(store.read(_id)!.latitude, 2);
      expect(store.read(_id)!.batteryLevel, 54);
    });

    for (final (name, clear) in [
      ('Forget Device', () => SharedPreferencesUtil().btDeviceForget(_id)),
      ('Sign Out', clearPreferencesForSignOut),
    ]) {
      test('a slow fix cannot undo $name', () async {
        final lost = tracker.linkLost(_id, batteryLevel: 55);
        await clear();
        SharedPreferencesUtil().uid = 'owner';
        location.requests.single.complete(_fix(1, now));
        await lost;
        expect(store.read(_id), isNull);
        expect(changes, 0);
      });
    }

    test('a retired link records nothing until a device connects again', () async {
      tracker.retire();
      await tracker.linkLost(_id, batteryLevel: 55);
      await tracker.refreshWhileConnected(_id);
      expect(store.read(_id), isNull);
      expect(location.requests, isEmpty);
      tracker.linkUp(_id);
      expect(store.read(_id), isNotNull);
    });

    test('while connected a recent location is not asked for again', () async {
      final first = tracker.refreshWhileConnected(_id);
      location.requests.single.complete(_fix(1, now));
      await first;
      now = now.add(const Duration(minutes: 14));
      await tracker.refreshWhileConnected(_id);
      expect(location.requests, hasLength(1));
      expect(store.read(_id)!.lastConnectedAt, now);
      now = now.add(const Duration(minutes: 1));
      unawaited(tracker.refreshWhileConnected(_id));
      expect(location.requests, hasLength(2));
    });

    BleDisconnectEvent event(DateTime at, String type) => BleDisconnectEvent(
          timestamp: at.millisecondsSinceEpoch,
          reason: 'connection_timeout',
          reasonCode: 8,
          isManual: false,
          eventType: type,
          lastRssi: -82,
          connectionDurationMs: 1250,
          appState: 'background',
          timeToReconnectMs: 0,
          rssiTrend: 'sudden',
        );

    test('a drop the closed app missed takes its time from native history', () async {
      tracker.linkUp(_id);
      final dropped = _t0.add(const Duration(hours: 5));
      await tracker.recoverMissedDrop(
        _id,
        (_) async => _Diagnostics([
          event(_t0.subtract(const Duration(hours: 1)), 'disconnect'),
          event(dropped, 'disconnect'),
          event(dropped.add(const Duration(minutes: 1)), 'fail_to_connect'),
        ]),
      );
      expect(store.read(_id)!.disconnectedAt, dropped);
      expect(changes, 1);
    });

    test('native history from before the last link, or none at all, changes nothing', () async {
      tracker.linkUp(_id);
      await tracker.recoverMissedDrop(
          _id, (_) async => _Diagnostics([event(_t0.subtract(const Duration(hours: 1)), 'disconnect')]));
      await tracker.recoverMissedDrop(_id, (_) async => throw StateError('no diagnostics'));
      expect(store.read(_id)!.disconnectedAt, isNull);
      expect(store.read(_id)!.seenAt, _t0);
    });
  });

  test('a denied phone is not prompted by a disconnect', () async {
    var requests = 0;
    final tracker = DeviceLastSeenTracker(
      clock: () => _t0,
      onChanged: () {},
      location: ConversationLocationCapture(
        isLocationServiceEnabled: () async => true,
        checkPermission: () async => LocationPermission.denied,
        requestPermission: () async {
          requests++;
          return LocationPermission.whileInUse;
        },
      ),
    );
    await tracker.linkLost(_id, batteryLevel: 10);
    expect(requests, 0);
    expect(store.read(_id)!.hasLocation, isFalse);
    expect(store.read(_id)!.disconnectedAt, _t0);
  });
}

class _Diagnostics implements BleDeviceDiagnostics {
  _Diagnostics(this.disconnectHistory);

  @override
  List<BleDisconnectEvent> disconnectHistory;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
