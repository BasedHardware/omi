import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/experiments/default_on_flags.dart';
import 'package:omi/services/experiments/locked_uplink_park_gate.dart';

const _keys = [
  LockedUplinkParkGate.enabledFlag,
  EndOpenConversation.enabledFlag,
  EndButtonByDevice.enabledFlag,
  InstantLiveText.enabledFlag,
  EarlyTitleIcon.enabledFlag,
  NoLivePlayer.enabledFlag,
];

void main() {
  tearDown(DefaultOnFlags.debugReset);

  List<bool> read() => [for (final key in _keys) DefaultOnFlags.enabled(key)];
  final allOn = List.filled(_keys.length, true);

  for (final (name, reply, want) in <(String, Future<ApiResult<List<GeneratedClientFlag>>> Function(), bool)>[
    ('no rule', () async => const ApiSuccess([]), true),
    ('true', () async => ApiSuccess([for (final key in _keys) GeneratedClientFlag(key: key, enabled: true)]), true),
    (
      'explicit false',
      () async => ApiSuccess([for (final key in _keys) GeneratedClientFlag(key: key, enabled: false)]),
      false
    ),
    ('a failed request', () async => const ApiFailure(ApiProblem(ApiProblemKind.transport)), true),
    ('a request that throws', () async => throw StateError('offline'), true),
  ]) {
    test('$name: every key is ${want ? 'on' : 'off'}, from one request', () async {
      var requests = 0;
      DefaultOnFlags.debugConfigure(
        session: () => const AuthSessionSnapshot(ownerUid: 'a', generation: 1),
        isCurrent: (_) => true,
        fetch: () {
          requests++;
          return reply();
        },
      );
      expect(read(), allOn, reason: 'on before the store answers');
      for (var i = 0; i < 3; i++) {
        DefaultOnFlags.refreshIfDue();
        await pumpEventQueue();
      }
      expect(read(), List.filled(_keys.length, want));
      expect(requests, 1);
    });
  }

  test('one explicit false leaves the other keys on', () async {
    DefaultOnFlags.debugConfigure(
      session: () => const AuthSessionSnapshot(ownerUid: 'a', generation: 1),
      isCurrent: (_) => true,
      fetch: () async => const ApiSuccess([GeneratedClientFlag(key: NoLivePlayer.enabledFlag, enabled: false)]),
    );
    DefaultOnFlags.refreshIfDue();
    await pumpEventQueue();
    expect(NoLivePlayer.enabled, isFalse);
    expect(EarlyTitleIcon.enabled, isTrue);
  });

  test('the store is asked again only once refreshEvery has passed', () async {
    var now = DateTime.utc(2027);
    var requests = 0;
    DefaultOnFlags.debugConfigure(
      session: () => const AuthSessionSnapshot(ownerUid: 'a', generation: 1),
      isCurrent: (_) => true,
      now: () => now,
      fetch: () async {
        requests++;
        return ApiSuccess([GeneratedClientFlag(key: NoLivePlayer.enabledFlag, enabled: requests == 1)]);
      },
    );
    Future<void> ask() async {
      DefaultOnFlags.refreshIfDue();
      await pumpEventQueue();
    }

    await ask();
    now = now.add(DefaultOnFlags.refreshEvery - const Duration(seconds: 1));
    await ask();
    expect(requests, 1);
    expect(NoLivePlayer.enabled, isTrue);

    now = now.add(const Duration(seconds: 1));
    await ask();
    expect(requests, 2);
    expect(NoLivePlayer.enabled, isFalse, reason: 'the kill switch lands on the next ask');
  });

  test('a cached false counts only until the store answers, even when the answer leaves the key out', () async {
    DefaultOnFlags.debugConfigure(
      session: () => const AuthSessionSnapshot(ownerUid: 'a', generation: 1),
      isCurrent: (_) => true,
      cached: (_) => false,
      fetch: () async => const ApiSuccess([]),
    );
    expect(NoLivePlayer.enabled, isFalse);
    DefaultOnFlags.refreshIfDue();
    await pumpEventQueue();
    expect(NoLivePlayer.enabled, isTrue);
  });
}
