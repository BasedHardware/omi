// Hermetic unit tests for ChatLocationService ownership, spatial hysteresis,
// freshness window, toggle/revocation cleanup, and sign-out isolation.

import 'package:flutter_test/flutter_test.dart';
import 'package:geolocator/geolocator.dart';

import 'package:omi/services/chat_location_service.dart';

Position _pos(double lat, double lon, DateTime timestamp) => Position(
      longitude: lon,
      latitude: lat,
      timestamp: timestamp,
      accuracy: 10.0,
      altitude: 0.0,
      altitudeAccuracy: 0.0,
      heading: 0.0,
      headingAccuracy: 0.0,
      speed: 0.0,
      speedAccuracy: 0.0,
    );

void main() {
  group('ChatLocationService', () {
    late Map<String, bool> boolStore;
    late Map<String, String> stringStore;
    late String activeUid;
    late DateTime now;
    late LocationPermission permission;
    late bool serviceEnabled;
    late Position? lastKnown;
    late Position current;
    late int gpsCalls;
    late int geocodeCalls;
    late String? Function(double, double) geocodeImpl;

    ChatLocationService buildService() => ChatLocationService(
          isLocationServiceEnabled: () async => serviceEnabled,
          checkPermission: () async => permission,
          getLastKnownPosition: () async => lastKnown,
          getCurrentPosition: (_) async {
            gpsCalls++;
            return current;
          },
          reverseGeocode: (lat, lon) async {
            geocodeCalls++;
            return geocodeImpl(lat, lon);
          },
          now: () => now,
          currentUid: () => activeUid,
          readBool: (k, {required bool defaultValue}) => boolStore[k] ?? defaultValue,
          writeBool: (k, v) async => boolStore[k] = v,
          readString: (k) => stringStore[k] ?? '',
          writeString: (k, v) async => stringStore[k] = v,
          removeKey: (k) async {
            boolStore.remove(k);
            stringStore.remove(k);
          },
        );

    setUp(() {
      boolStore = <String, bool>{};
      stringStore = <String, String>{};
      activeUid = 'user-1';
      now = DateTime.utc(2026, 12, 30, 18, 0, 0);
      permission = LocationPermission.whileInUse;
      serviceEnabled = true;
      lastKnown = null;
      current = _pos(30.267153, -97.743061, now);
      gpsCalls = 0;
      geocodeCalls = 0;
      geocodeImpl = (_, __) => 'Austin, TX, US';
    });

    test('auto-enables when OS permission is granted, quantizes coords, and attaches label', () async {
      final service = buildService();
      expect(service.isEnabled, isTrue);

      await service.refreshIfNeeded(force: true);
      final snap = await service.snapshotForSend();

      expect(snap, isNotNull);
      expect(snap!.status, ChatLocationStatus.available);
      expect(snap.toJson(), {
        'status': 'available',
        'latitude': 30.2672,
        'longitude': -97.7431,
        'label': 'Austin, TX, US',
        'observed_at': '2026-12-30T18:00:00.000Z',
      });
      expect(gpsCalls, 1);
      expect(geocodeCalls, 1);
    });

    test('freshness window skips GPS refresh and spatial hysteresis skips geocoder within 200m', () async {
      final service = buildService();
      await service.refreshIfNeeded(force: true);
      expect(gpsCalls, 1);
      expect(geocodeCalls, 1);

      // Within 5m freshness window -> no GPS or geocode call.
      now = now.add(const Duration(minutes: 2));
      await service.refreshIfNeeded();
      expect(gpsCalls, 1);
      expect(geocodeCalls, 1);

      // Past 5m freshness window, moved ~50m -> refreshes GPS but reuses cached label (no geocode).
      now = now.add(const Duration(minutes: 10));
      current = _pos(30.2675, -97.7431, now);
      await service.refreshIfNeeded();
      expect(gpsCalls, 2);
      expect(geocodeCalls, 1);

      // Moved >200m (~1km) -> triggers reverse geocoder again.
      now = now.add(const Duration(minutes: 10));
      current = _pos(30.2775, -97.7431, now);
      geocodeImpl = (_, __) => 'Downtown Austin, TX, US';
      await service.refreshIfNeeded();
      expect(gpsCalls, 3);
      expect(geocodeCalls, 2);
      final snap = await service.snapshotForSend();
      expect(snap!.label, 'Downtown Austin, TX, US');
    });

    test('moving beyond 200m with a failed reverse geocode clears stale label instead of pairing it with new coords',
        () async {
      final service = buildService();
      await service.refreshIfNeeded(force: true);
      expect((await service.snapshotForSend())!.label, 'Austin, TX, US');

      // Travel to Dallas (>200m away) while native reverse geocoder fails.
      now = now.add(const Duration(minutes: 10));
      current = _pos(32.7767, -96.7970, now);
      geocodeImpl = (_, __) => null;
      await service.refreshIfNeeded();

      final snap = await service.snapshotForSend();
      expect(snap!.toJson(), {
        'status': 'available',
        'latitude': 32.7767,
        'longitude': -96.797,
        'observed_at': now.toIso8601String(),
      });
    });

    test('toggling off clears cache and sends status off', () async {
      final service = buildService();
      await service.refreshIfNeeded(force: true);
      expect(stringStore.isNotEmpty, isTrue);

      await service.setEnabled(false);
      expect(service.isEnabled, isFalse);
      expect(stringStore.isEmpty, isTrue);

      final snap = await service.snapshotForSend();
      expect(snap!.toJson(), {'status': 'off'});
    });

    test('revoking OS permission clears cache and sends permission_needed', () async {
      final service = buildService();
      await service.refreshIfNeeded(force: true);

      permission = LocationPermission.denied;
      final snap = await service.snapshotForSend();
      expect(snap!.toJson(), {'status': 'permission_needed'});
      expect(stringStore.isEmpty, isTrue);
    });

    test('cold cache with no last-known position returns unavailable without blocking', () async {
      final service = buildService();
      current = _pos(30.2672, -97.7431, now);

      final snap = await service.snapshotForSend();
      expect(snap!.toJson(), {'status': 'unavailable'});
    });

    test('native reverse geocoder failure keeps exact coordinates without label', () async {
      geocodeImpl = (_, __) => null;
      final service = buildService();

      await service.refreshIfNeeded(force: true);
      final snap = await service.snapshotForSend();
      expect(snap!.toJson(), {
        'status': 'available',
        'latitude': 30.2672,
        'longitude': -97.7431,
        'observed_at': '2026-12-30T18:00:00.000Z',
      });
    });

    test('sign-out clears per-account cache without leaking to another account', () async {
      final service = buildService();
      await service.refreshIfNeeded(force: true);

      await service.clearForSignOut();
      expect(stringStore.isEmpty, isTrue);

      activeUid = 'user-2';
      final snap = await service.snapshotForSend();
      expect(snap!.toJson(), {'status': 'unavailable'});
    });
  });
}
