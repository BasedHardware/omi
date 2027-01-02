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
}
