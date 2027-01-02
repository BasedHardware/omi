import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';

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

  test('someone who saw the old full-screen page, or had a key nobody used, is offered it again', () {
    SharedPreferencesUtil().saveBool('connectAiPrompt/v1/done/u1', true);
    SharedPreferencesUtil().saveBool('agentCard/v1/connected/u1', true);
    expect(AgentCardGate(hasAnyConnection: () async => false).isDone, isFalse);
  });

  test('the agent named in onboarding is the one to set up', () {
    final gate = AgentCardGate(hasAnyConnection: () async => false);
    expect(gate.namedAgent, isNull);
    gate.saveAiTools({AiTool.claude, AiTool.codingAgents});
    expect(gate.namedAgent, HostedAgent.claude);
    gate.saveAiTools({AiTool.claude, AiTool.chatgpt});
    expect(gate.namedAgent, HostedAgent.chatGpt);
    gate.saveAiTools({AiTool.other});
    expect(gate.namedAgent, isNull);
  });

  test('chat offers once a day, and stays quiet for two weeks after a dismissal there or on Home', () async {
    var now = DateTime(2026, 12, 5, 9);
    final gate = AgentCardGate(hasAnyConnection: () async => false, now: () => now);
    expect(await gate.takeChatOffer(), isTrue);
    expect(await gate.takeChatOffer(), isFalse);
    now = DateTime(2026, 12, 6, 9);
    expect(await gate.takeChatOffer(), isTrue);
    for (final dismiss in [gate.dismissChatOffer, gate.dismiss]) {
      dismiss();
      now = now.add(const Duration(days: 13));
      expect(await gate.takeChatOffer(), isFalse);
      now = now.add(const Duration(days: 2));
      expect(await gate.takeChatOffer(), isTrue);
    }
  });

  test('chat offers nothing with an agent connected, without AI tools, offline or right after onboarding', () async {
    Future<bool> offered(Future<bool> Function() check, {void Function(AgentCardGate gate)? then}) {
      final gate = AgentCardGate(hasAnyConnection: check);
      then?.call(gate);
      return gate.takeChatOffer();
    }

    expect(await offered(() async => throw Exception('offline')), isFalse);
    expect(await offered(() async => true), isFalse);
    expect(await offered(() async => false, then: (gate) => gate.deferAfterOnboarding()), isFalse);
    SharedPreferencesUtil().uid = 'u2';
    expect(await offered(() async => false, then: (gate) => gate.saveAiTools({AiTool.none})), isFalse);
    SharedPreferencesUtil().uid = 'u3';
    expect(await offered(() async => false), isTrue);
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

  test('an answer that comes after another account signed in belongs to neither', () async {
    final first = Completer<bool>();
    var offline = false;
    final gate = AgentCardGate(hasAnyConnection: () => offline ? throw Exception('offline') : first.future);
    final left = gate.anyConnected();
    SharedPreferencesUtil().uid = 'u2';
    offline = true;
    first.complete(true);
    expect(await left, isNull);
    expect(await gate.anyConnected(), isNull);
    expect(SharedPreferencesUtil().getBool(AgentCardGate.connectedKey('u1')), isFalse);
    expect(SharedPreferencesUtil().getBool(AgentCardGate.connectedKey('u2')), isFalse);
    // After a relaunch too.
    expect(await AgentCardGate(hasAnyConnection: () async => throw Exception('offline')).anyConnected(), isNull);
    expect(gate.isDone, isFalse);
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
