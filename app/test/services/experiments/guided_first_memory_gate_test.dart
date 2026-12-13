import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/experiments/guided_first_memory_gate.dart';

typedef _Reply = ApiResult<List<GeneratedClientFlag>>;

_Reply _rule(bool on) => ApiSuccess([GeneratedClientFlag(key: GuidedFirstMemoryGate.enabledFlag, enabled: on)]);
const _Reply _noRule = ApiSuccess(<GeneratedClientFlag>[GeneratedClientFlag(key: 'other-flag', enabled: true)]);
const _Reply _failed = ApiFailure(ApiProblem(ApiProblemKind.transport));

void main() {
  AuthSessionSnapshot? session;
  late _Reply reply;

  setUp(() {
    session = const AuthSessionSnapshot(ownerUid: 'owner-a', generation: 1);
    reply = _rule(true);
    GuidedFirstMemoryGate.debugConfigure(
      session: () => session,
      isCurrent: (s) => session != null && session!.ownerUid == s.ownerUid && session!.generation == s.generation,
      fetch: () async => reply,
      sessionChanges: () => const Stream<int>.empty(),
    );
  });
  tearDown(GuidedFirstMemoryGate.debugReset);

  Future<void> ask() async {
    GuidedFirstMemoryGate.refreshIfDue();
    await pumpEventQueue();
  }

  test('off before any answer: today\'s step', () {
    expect(GuidedFirstMemoryGate.enabled, isFalse);
    expect(GuidedFirstMemoryGate.shouldShow(pendantConnected: true), isFalse);
  });

  test('on only when the rule is on and a pendant is connected', () async {
    await ask();
    expect(GuidedFirstMemoryGate.enabled, isTrue);
    expect(GuidedFirstMemoryGate.shouldShow(pendantConnected: true), isTrue);
    expect(GuidedFirstMemoryGate.shouldShow(pendantConnected: false), isFalse);
  });

  test('rule off, no rule, failed request or signed out: off', () async {
    for (final r in [_rule(false), _noRule, _failed]) {
      GuidedFirstMemoryGate.debugReset();
      reply = r;
      GuidedFirstMemoryGate.debugConfigure(
        session: () => session,
        isCurrent: (s) => session != null && session!.ownerUid == s.ownerUid && session!.generation == s.generation,
        fetch: () async => reply,
        sessionChanges: () => const Stream<int>.empty(),
      );
      await ask();
      expect(GuidedFirstMemoryGate.shouldShow(pendantConnected: true), isFalse, reason: '$r');
    }
    session = null;
    await ask();
    expect(GuidedFirstMemoryGate.shouldShow(pendantConnected: true), isFalse);
  });

  test('the local override needs a debug build and still needs a pendant', () {
    expect(GuidedFirstMemoryGate.resolve(flagOn: false, pendantConnected: true, localOverride: true), isTrue);
    expect(GuidedFirstMemoryGate.resolve(flagOn: false, pendantConnected: false, localOverride: true), isFalse);
    expect(GuidedFirstMemoryGate.resolve(flagOn: false, pendantConnected: true), isFalse);
  });

  test('in the test only when the answer names the rule: on is guided, off is control', () async {
    expect(GuidedFirstMemoryGate.inTest, isFalse, reason: 'no answer yet');
    for (final (r, inTest, on) in [
      (_rule(true), true, true),
      (_rule(false), true, false),
      (_noRule, false, false),
      (_failed, false, false)
    ]) {
      GuidedFirstMemoryGate.debugReset();
      reply = r;
      GuidedFirstMemoryGate.debugConfigure(
        session: () => session,
        isCurrent: (s) => session != null && session!.ownerUid == s.ownerUid && session!.generation == s.generation,
        fetch: () async => reply,
        sessionChanges: () => const Stream<int>.empty(),
      );
      await ask();
      expect(GuidedFirstMemoryGate.inTest, inTest, reason: '$r');
      expect(GuidedFirstMemoryGate.enabled, on, reason: '$r');
    }
  });

  test('a session that ends drops it from the test', () async {
    final changes = StreamController<int>();
    addTearDown(changes.close);
    GuidedFirstMemoryGate.debugReset();
    reply = _rule(false);
    GuidedFirstMemoryGate.debugConfigure(
      session: () => session,
      isCurrent: (s) => session != null && session!.ownerUid == s.ownerUid && session!.generation == s.generation,
      fetch: () async => reply,
      sessionChanges: () => changes.stream,
    );
    await ask();
    expect(GuidedFirstMemoryGate.inTest, isTrue);
    changes.add(2);
    await pumpEventQueue();
    expect(GuidedFirstMemoryGate.inTest, isFalse);
  });
}
