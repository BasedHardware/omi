import 'package:flutter_test/flutter_test.dart';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'u1';
  });

  test('offered until dismissed', () {
    final gate = AgentCardGate(hasAnyConnection: () async => false);
    expect(gate.isDone, isFalse);
    gate.dismiss();
    expect(gate.isDone, isTrue);
    expect(AgentCardGate(hasAnyConnection: () async => false).isDone, isTrue, reason: 'kept on disk');
  });

  test('"I don\'t use AI tools" keeps it away; other answers keep it', () {
    final gate = AgentCardGate(hasAnyConnection: () async => false);
    expect(gate.aiTools, isNull);
    gate.saveAiTools({AiTool.chatgpt, AiTool.codingAgents});
    expect(gate.aiTools, {AiTool.chatgpt, AiTool.codingAgents});
    expect(gate.isDone, isFalse);
    gate.saveAiTools({AiTool.none});
    expect(gate.isDone, isTrue);
  });

  test('someone who saw the old full-screen page is not asked again', () {
    SharedPreferencesUtil().saveBool('connectAiPrompt/v1/done/u1', true);
    expect(AgentCardGate(hasAnyConnection: () async => false).isDone, isTrue);
  });

  test('a connection retires it for good; the check runs once until refresh', () async {
    var calls = 0;
    var connected = false;
    final gate = AgentCardGate(hasAnyConnection: () async {
      calls++;
      return connected;
    });
    expect(await gate.nothingConnected(), isTrue);
    expect(await gate.nothingConnected(), isTrue);
    expect(calls, 1);
    connected = true;
    gate.refresh();
    expect(await gate.nothingConnected(), isFalse);
    expect(calls, 2);
    expect(gate.isDone, isTrue);
  });

  test('another account signing in on the device gets its own check', () async {
    var connected = true;
    var calls = 0;
    final gate = AgentCardGate(hasAnyConnection: () async {
      calls++;
      return connected;
    });
    expect(await gate.nothingConnected(), isFalse);
    SharedPreferencesUtil().uid = 'u2';
    connected = false;
    expect(await gate.nothingConnected(), isTrue);
    expect(calls, 2);
  });

  test('a failed check hides it for the session without retiring it', () async {
    final gate = AgentCardGate(hasAnyConnection: () async => throw Exception('offline'));
    expect(await gate.nothingConnected(), isFalse);
    expect(gate.isDone, isFalse);
  });

  test('shown counts once per local day', () {
    var now = DateTime(2026, 12, 5, 9);
    final gate = AgentCardGate(hasAnyConnection: () async => false, now: () => now);
    expect(gate.takeShownToday(), isTrue);
    expect(gate.takeShownToday(), isFalse);
    now = DateTime(2026, 12, 6, 8);
    expect(gate.takeShownToday(), isTrue);
  });

  test('signed out: nothing is offered or stored', () {
    SharedPreferencesUtil().uid = '';
    final gate = AgentCardGate(hasAnyConnection: () async => false);
    expect(gate.isDone, isTrue);
    gate.saveAiTools({AiTool.claude});
    expect(gate.aiTools, isNull);
  });
}
