import 'dart:async';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/notifications/fcm_token_registration.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const alice = AuthSessionSnapshot(ownerUid: 'alice', generation: 1);
  late AuthSessionSnapshot? owner;
  late String? apns;
  late String? token;
  late String zone;
  late bool accept;
  late List<(String, String, String)> saves;
  late int tokenReads;
  late List<(PushRegistrationStage, PushRegistrationResult)> diagnostics;
  setUp(() {
    owner = alice;
    apns = 'synthetic-apns';
    token = 'synthetic-fcm';
    zone = 'Asia/Tokyo';
    accept = true;
    saves = [];
    tokenReads = 0;
    diagnostics = [];
  });
  FcmTokenRegistration registrar({
    Future<String?> Function()? apnsRead,
    Future<String?> Function()? tokenRead,
    FcmTokenPersistence? persist,
    bool requiresApns = true,
    Future<void> Function()? requestApns,
    void Function(PushRegistrationStage, PushRegistrationResult)? diagnostic,
  }) =>
      FcmTokenRegistration(
        capture: () => owner,
        isCurrent: (snapshot) => snapshot.ownerUid == owner?.ownerUid && snapshot.generation == owner?.generation,
        readApns: apnsRead ?? () async => apns,
        readToken: tokenRead ??
            () async {
              tokenReads++;
              return token;
            },
        readTimeZone: () async => zone,
        persist: persist ??
            (value, timeZone, snapshot, _) async {
              saves.add((value, timeZone, snapshot.ownerUid));
              return accept;
            },
        requiresApns: requiresApns,
        requestApns: requestApns,
        onDiagnostic: diagnostic ?? (stage, result) => diagnostics.add((stage, result)),
        deadline: const Duration(seconds: 2),
        retryDelays: const [Duration(seconds: 1), Duration(seconds: 2), Duration(seconds: 4), Duration(seconds: 8)],
      );

  test('overlapping registrations reserve durable orders even after a clock rollback and sign-out', () async {
    final previous = DateTime.now().add(const Duration(days: 1)).microsecondsSinceEpoch;
    SharedPreferences.setMockInitialValues({fcmRegistrationOrderKey: previous});
    await SharedPreferencesUtil.init();
    final first = reserveFcmRegistrationOrder();
    final second = reserveFcmRegistrationOrder();
    expect(await first, previous + 1);
    expect(await second, previous + 2);

    await clearPreferencesForSignOut();
    await SharedPreferencesUtil.init();
    expect(await reserveFcmRegistrationOrder(), previous + 3);
  });

  test('launch with a restored owner registers without a token-refresh event', () async {
    final service = registrar();
    addTearDown(service.dispose);
    await service.refresh();
    expect(saves, [('synthetic-fcm', 'Asia/Tokyo', 'alice')]);
    expect(diagnostics, [(PushRegistrationStage.persistence, PushRegistrationResult.accepted)]);
    await service.refresh();
    expect(saves, hasLength(1), reason: 'repeated lifecycle wakes do not repost an accepted token');
    expect(diagnostics, hasLength(1), reason: 'cached receipts do not produce repeated diagnostic writes');
    zone = 'America/New_York';
    await service.refresh();
    expect(saves.last.$2, zone);
  });

  test('a duplicate token event cannot mask the next SDK token', () async {
    final service = registrar();
    addTearDown(service.dispose);
    await service.refresh();
    await service.refresh(token: 'synthetic-fcm');
    expect(saves, hasLength(1));

    token = 'new-sdk-token';
    await service.refresh();
    expect(saves.map((row) => row.$1), ['synthetic-fcm', 'new-sdk-token']);
  });

  test('a missing APNs token asks the OS to deliver it again, and the next retry registers', () {
    fakeAsync((clock) {
      apns = null;
      var requests = 0;
      final service = registrar(requestApns: () async {
        requests++;
        // The re-requested delivery now reaches a configured Firebase.
        apns = 'redelivered-apns';
      });
      unawaited(service.refresh());
      clock.flushMicrotasks();
      expect(requests, 1);
      expect(saves, isEmpty);
      clock.elapse(const Duration(seconds: 1));
      clock.flushMicrotasks();
      expect(saves, [('synthetic-fcm', 'Asia/Tokyo', 'alice')]);
      expect(requests, 1, reason: 'a present token is not requested again');
      expect(diagnostics.where((event) => event.$2 == PushRegistrationResult.exhausted), isEmpty);
      service.dispose();
      expect(clock.pendingTimers, isEmpty);
    });
  });

  test('a failing APNs re-request does not stop the retry schedule', () {
    fakeAsync((clock) {
      apns = null;
      final service = registrar(requestApns: () => Future<void>.error(StateError('no native channel')));
      unawaited(service.refresh());
      clock.flushMicrotasks();
      apns = 'late-apns';
      clock.elapse(const Duration(seconds: 1));
      clock.flushMicrotasks();
      expect(saves, hasLength(1));
      service.dispose();
    });
  });

  test('APNs arriving after the former ten-second window retries without rotation', () {
    fakeAsync((clock) {
      apns = null;
      final service = registrar();
      unawaited(service.refresh());
      clock.flushMicrotasks();
      clock.elapse(const Duration(seconds: 10));
      clock.flushMicrotasks();
      expect(saves, isEmpty);
      expect(tokenReads, 0);
      expect(diagnostics.every((event) => event == (PushRegistrationStage.apns, PushRegistrationResult.unavailable)),
          isTrue);
      apns = 'late-apns';
      clock.elapse(const Duration(seconds: 5));
      clock.flushMicrotasks();
      expect(saves, hasLength(1));
      service.dispose();
      expect(clock.pendingTimers, isEmpty);
    });
  });

  test('a failed HTTP acknowledgement retries rather than becoming a saved receipt', () {
    fakeAsync((clock) {
      accept = false;
      final service = registrar();
      unawaited(service.refresh());
      clock.flushMicrotasks();
      expect(saves, hasLength(1));
      accept = true;
      clock.elapse(const Duration(seconds: 1));
      clock.flushMicrotasks();
      expect(saves, hasLength(2));
      clock.elapse(const Duration(seconds: 30));
      clock.flushMicrotasks();
      expect(saves, hasLength(2));
      service.dispose();
    });
  });

  test('SDK exceptions retry; Android does not require an APNs token', () {
    fakeAsync((clock) {
      var reads = 0;
      final service = registrar(
        requiresApns: false,
        apnsRead: () async => throw StateError('APNs must not be used'),
        tokenRead: () async {
          if (reads++ == 0) throw StateError('transient SDK failure');
          return token;
        },
      );
      unawaited(service.refresh());
      clock.flushMicrotasks();
      expect(saves, isEmpty);
      clock.elapse(const Duration(seconds: 1));
      clock.flushMicrotasks();
      expect(saves, hasLength(1));
      service.dispose();
    });
  });

  test('session invalidation cancels retries without implicitly admitting a replacement', () {
    fakeAsync((clock) {
      apns = null;
      final service = registrar();
      unawaited(service.refresh());
      clock.flushMicrotasks();
      service.invalidateSession();
      owner = const AuthSessionSnapshot(ownerUid: 'bob', generation: 2);
      apns = 'ready';
      clock.elapse(const Duration(minutes: 2));
      clock.flushMicrotasks();
      expect(saves, isEmpty);
      expect(clock.pendingTimers, isEmpty);
      unawaited(service.refresh());
      clock.flushMicrotasks();
      expect(saves.single.$3, 'bob');
      service.dispose();
    });
  });

  test('sign-out while APNs is pending cannot save a token', () async {
    final pending = Completer<String?>();
    final service = registrar(apnsRead: () => pending.future);
    addTearDown(service.dispose);
    final work = service.refresh();
    owner = null;
    await service.refresh();
    pending.complete('old-apns');
    await work;
    expect(saves, isEmpty);
    expect(diagnostics, [(PushRegistrationStage.session, PushRegistrationResult.unavailable)],
        reason: 'cancelled owner cannot publish a misleading SDK error');
  });

  test('a replacement account does not wait for the old SDK request', () async {
    final pending = Completer<String?>();
    var first = true;
    final service = registrar(apnsRead: () {
      if (first) {
        first = false;
        return pending.future;
      }
      return Future.value(apns);
    });
    addTearDown(service.dispose);
    final oldWork = service.refresh();
    owner = const AuthSessionSnapshot(ownerUid: 'bob', generation: 2);
    await service.refresh();
    expect(saves.single.$3, 'bob');
    pending.complete('late-alice-apns');
    await oldWork;
    expect(saves, hasLength(1));
  });

  test('same-user reauthentication invalidates the saved registration receipt', () async {
    final service = registrar();
    addTearDown(service.dispose);
    await service.refresh();
    owner = const AuthSessionSnapshot(ownerUid: 'alice', generation: 2);
    await service.refresh();
    expect(saves, hasLength(2));
  });

  test('rotation arriving during a save is persisted after that save', () async {
    final pending = Completer<bool>();
    final service = registrar(persist: (value, timeZone, snapshot, _) {
      saves.add((value, timeZone, snapshot.ownerUid));
      return saves.length == 1 ? pending.future : Future.value(true);
    });
    addTearDown(service.dispose);
    final work = service.refresh();
    // Allow the acquisition awaits to reach the physical save boundary.
    for (var i = 0; i < 12 && saves.isEmpty; i++) {
      await Future<void>.value();
    }
    expect(saves, hasLength(1));
    unawaited(service.refresh(token: 'rotated-fcm'));
    pending.complete(true);
    await work;
    for (var i = 0; i < 12 && saves.length < 2; i++) {
      await Future<void>.value();
    }
    expect(saves.map((row) => row.$1), ['synthetic-fcm', 'rotated-fcm']);
  });

  test('rotation consumed during APNs acquisition is not replaced by an older SDK read', () async {
    final pending = Completer<String?>();
    var reads = 0;
    final service = registrar(apnsRead: () {
      reads++;
      return reads == 1 ? pending.future : Future.value(apns);
    });
    addTearDown(service.dispose);
    final work = service.refresh();
    unawaited(service.refresh(token: 'rotated-fcm'));
    pending.complete(apns);
    await work;
    for (var i = 0; i < 20; i++) {
      await Future<void>.value();
    }
    expect(saves.map((row) => row.$1), ['rotated-fcm']);
    expect(tokenReads, 0, reason: 'the coalesced rotation was already accepted by this attempt');
  });

  test('a hanging SDK is deadline bounded and exhausts only the retry budget', () {
    fakeAsync((clock) {
      var reads = 0;
      final service = registrar(apnsRead: () {
        reads++;
        return Completer<String?>().future;
      });
      unawaited(service.refresh());
      clock.flushMicrotasks();
      clock.elapse(const Duration(minutes: 2));
      clock.flushMicrotasks();
      expect(reads, 5);
      expect(diagnostics.where((event) => event == (PushRegistrationStage.apns, PushRegistrationResult.timeout)),
          hasLength(5));
      expect(diagnostics.last, (PushRegistrationStage.retry, PushRegistrationResult.exhausted));
      expect(saves, isEmpty);
      expect(clock.pendingTimers, isEmpty);
      unawaited(service.refresh());
      clock.flushMicrotasks();
      expect(reads, 6, reason: 'foreground/permission wake starts a fresh bounded attempt');
      service.dispose();
      clock.flushMicrotasks();
      expect(clock.pendingTimers, isEmpty);
    });
  });
  test('missing FCM token is distinguished from missing APNs', () async {
    token = null;
    final service = registrar();
    addTearDown(service.dispose);
    await service.refresh();
    expect(saves, isEmpty);
    expect(diagnostics, [(PushRegistrationStage.token, PushRegistrationResult.unavailable)]);
  });

  test('diagnostic observer failures cannot prevent persistence or its retry', () {
    fakeAsync((clock) {
      accept = false;
      final service = registrar(diagnostic: (_, __) => throw StateError('diagnostic storage unavailable'));
      unawaited(service.refresh());
      clock.flushMicrotasks();
      expect(saves, hasLength(1));
      accept = true;
      clock.elapse(const Duration(seconds: 1));
      clock.flushMicrotasks();
      expect(saves, hasLength(2));
      service.dispose();
    });
  });

  test('persistence rejection reports failure then recovery without recording payloads', () {
    fakeAsync((clock) {
      accept = false;
      final service = registrar();
      unawaited(service.refresh());
      clock.flushMicrotasks();
      expect(diagnostics, [(PushRegistrationStage.persistence, PushRegistrationResult.declined)]);
      accept = true;
      clock.elapse(const Duration(seconds: 1));
      clock.flushMicrotasks();
      expect(diagnostics.last, (PushRegistrationStage.persistence, PushRegistrationResult.accepted));
      service.dispose();
    });
  });
}
