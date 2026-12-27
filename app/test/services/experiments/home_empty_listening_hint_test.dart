import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/experiments/home_empty_listening_hint.dart';

typedef _Reply = ApiResult<List<GeneratedClientFlag>>;

const _key = HomeEmptyListeningHint.enabledFlag;
_Reply _rule(bool on) => ApiSuccess([GeneratedClientFlag(key: _key, enabled: on)]);
const _Reply _noRule = ApiSuccess(<GeneratedClientFlag>[GeneratedClientFlag(key: 'other-flag', enabled: true)]);
const _Reply _failed = ApiFailure(ApiProblem(ApiProblemKind.transport));

/// The signed-in session and the flag store, as the gate sees them through its seams.
class _World {
  AuthSessionSnapshot? session = const AuthSessionSnapshot(ownerUid: 'owner-a', generation: 1);
  final requests = <({AuthSessionSnapshot? session, Completer<_Reply> reply})>[];
  final sessionChanges = StreamController<int>.broadcast(sync: true);
  DateTime now = DateTime(2026, 12, 8, 9);

  void install() => HomeEmptyListeningHint.debugConfigure(
        session: () => session,
        isCurrent: (s) => session != null && session!.ownerUid == s.ownerUid && session!.generation == s.generation,
        fetch: () {
          final reply = Completer<_Reply>();
          requests.add((session: session, reply: reply));
          return reply.future;
        },
        sessionChanges: () => sessionChanges.stream,
        now: () => now,
      );

  Future<void> answer(_Reply reply, {int? index}) async {
    requests[index ?? requests.length - 1].reply.complete(reply);
    await pumpEventQueue();
  }

  /// Sign-out, then sign-in; [uid] defaults to the same account.
  void signInAgain({String? uid}) {
    final previous = session!;
    session = null;
    sessionChanges.add(previous.generation + 1);
    session = AuthSessionSnapshot(ownerUid: uid ?? previous.ownerUid, generation: previous.generation + 2);
    sessionChanges.add(previous.generation + 2);
  }
}

void main() {
  late _World world;

  setUp(() {
    world = _World()..install();
  });

  tearDown(HomeEmptyListeningHint.debugReset);

  test('on only after its own request for this session says on', () async {
    expect(HomeEmptyListeningHint.enabled, isFalse);
    HomeEmptyListeningHint.refreshIfDue();
    expect(world.requests, hasLength(1));
    await world.answer(_rule(true));
    expect(HomeEmptyListeningHint.enabled, isTrue);
  });

  test('no rule for the key is off', () async {
    HomeEmptyListeningHint.refreshIfDue();
    await world.answer(_noRule);
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });

  test('a failed refresh is off, even after on', () async {
    HomeEmptyListeningHint.refreshIfDue();
    await world.answer(_rule(true));
    world.now = world.now.add(HomeEmptyListeningHint.refreshEvery);
    HomeEmptyListeningHint.refreshIfDue();
    await world.answer(_failed);
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });

  test('a rule turned off reaches an open Home on its next refresh', () async {
    HomeEmptyListeningHint.refreshIfDue();
    await world.answer(_rule(true));
    world.now = world.now.add(HomeEmptyListeningHint.refreshEvery);
    HomeEmptyListeningHint.refreshIfDue();
    await world.answer(_rule(false));
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });

  test('a reply that arrives after sign-out and sign-in to the same account is dropped', () async {
    HomeEmptyListeningHint.refreshIfDue();
    final stale = world.requests.single;
    world.signInAgain();
    HomeEmptyListeningHint.refreshIfDue();
    expect(world.requests, hasLength(2), reason: 'the new session asks for itself, it does not join the old request');
    stale.reply.complete(_rule(true));
    await pumpEventQueue();
    expect(HomeEmptyListeningHint.enabled, isFalse, reason: "the old session's answer is not this session's");
    await world.answer(_rule(false));
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });

  test("the new session's answer is its own after the old request comes back late", () async {
    HomeEmptyListeningHint.refreshIfDue();
    world.signInAgain();
    HomeEmptyListeningHint.refreshIfDue();
    await world.answer(_rule(true), index: 1);
    expect(HomeEmptyListeningHint.enabled, isTrue);
    await world.answer(_failed, index: 0);
    expect(HomeEmptyListeningHint.enabled, isTrue, reason: "the old session's failure does not reach the new one");
  });

  test('a result for another account is dropped and the old answer cleared', () async {
    HomeEmptyListeningHint.refreshIfDue();
    await world.answer(_rule(true));
    expect(HomeEmptyListeningHint.enabled, isTrue);
    world.now = world.now.add(HomeEmptyListeningHint.refreshEvery);
    HomeEmptyListeningHint.refreshIfDue();
    final forA = world.requests.last;
    world.signInAgain(uid: 'owner-b');
    expect(HomeEmptyListeningHint.enabled, isFalse, reason: "A's answer leaves with A");
    forA.reply.complete(_rule(true));
    await pumpEventQueue();
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });

  test('signed out or anonymous: no request and off', () async {
    world.session = null;
    world.install();
    HomeEmptyListeningHint.refreshIfDue();
    expect(world.requests, isEmpty);
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });

  test('a reply that lands after sign-out is dropped', () async {
    HomeEmptyListeningHint.refreshIfDue();
    world.session = null;
    await world.answer(_rule(true));
    expect(HomeEmptyListeningHint.enabled, isFalse);
  });

  test('at most one ask per window per session, none while one is in flight', () async {
    HomeEmptyListeningHint.refreshIfDue();
    HomeEmptyListeningHint.refreshIfDue();
    expect(world.requests, hasLength(1));
    await world.answer(_failed);
    HomeEmptyListeningHint.refreshIfDue();
    world.now = world.now.add(const Duration(minutes: 14));
    HomeEmptyListeningHint.refreshIfDue();
    expect(world.requests, hasLength(1), reason: 'bounded: one ask per ${HomeEmptyListeningHint.refreshEvery}');
    world.now = world.now.add(const Duration(minutes: 1));
    HomeEmptyListeningHint.refreshIfDue();
    expect(world.requests, hasLength(2));
  });
}
