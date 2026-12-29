import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/connector_access.dart';
import 'package:omi/backend/schema/lead_agent.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';

import '../../pages/settings/connect_agent/connect_agent_fixture.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final openClaw = KeyAgent.listed(ComputerAgent.openClaw);
  final used = DateTime.utc(2026, 10, 15);

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'u1'});
    await SharedPreferencesUtil.init();
    LeadAgentState.instance = LeadAgentState(load: () async => null);
    addTearDown(() => LeadAgentState.instance = LeadAgentState());
  });

  FakeAgentBackend backend({String? lead, Set<HostedAgent> ready = const {}}) =>
      FakeAgentBackend(keys: {'OpenClaw': used, 'Hermes': used}, leadAgentId: lead, readyHosted: ready);

  test('load finds the Lead Agent and remembers it for the next pendant tap', () async {
    final connections = await backend(lead: 'key-OpenClaw').service().load();
    expect(connections.leadAgentId, 'key-OpenClaw');
    expect(connections.leadAgent, openClaw);
    expect(LeadAgentState.instance.isActive, isTrue);
  });

  test('setLeadAgent promotes and demotes', () async {
    final server = backend();
    await server.service().setLeadAgent('key-OpenClaw');
    expect(LeadAgentState.instance.isActive, isTrue);
    await server.service().setLeadAgent(null);
    expect(LeadAgentState.instance.isActive, isFalse);
    expect(server.leadAgentWrites, ['key-OpenClaw', null]);
  });

  test('a failed read keeps the connections and the last known answer', () async {
    final server = backend(lead: 'key-OpenClaw');
    await server.service().load();
    server.failLeadAgent = true;
    final connections = await server.service().load();
    expect(connections.agentKeys, hasLength(2));
    expect(connections.leadAgentKey?.id, 'key-OpenClaw', reason: 'the pendant still goes there');
    expect(LeadAgentState.instance.isActive, isTrue);
  });

  test('a Lead Agent whose key is gone is no Lead Agent', () async {
    final connections = await backend(lead: 'key-deleted').service().load();
    expect(connections.leadAgentId, isNull);
    expect(LeadAgentState.instance.isActive, isFalse);
  });

  test('a key made elsewhere can lead, and its agent is found by key', () async {
    final server =
        FakeAgentBackend(keys: {'Bot': used, 'Other': used}, manualKeys: {'Bot', 'Other'}, leadAgentId: 'key-Bot');
    final connections = await server.service().load();
    expect(connections.leadAgent!.manualKeyId, 'key-Bot');
    expect([for (final agent in connections.customAgents) agent.name], ['Bot'], reason: 'the other takes no voice');
  });

  test('ChatGPT and Claude lead without a key', () async {
    for (final agent in HostedAgent.values) {
      final server = backend(lead: agent.id, ready: {agent});
      final connections = await server.service().load();
      expect(connections.leadAgentName, agent.displayName);
      expect(connections.leadAgentKey, isNull);
      expect(connections.hasButton(agent), isTrue);
      expect(connections.takesButton(agent), isTrue);
      expect(LeadAgentState.instance.isActive, isTrue);

      await server.service().disconnect(agent, connections);
      expect(server.readyHosted, isEmpty);
      expect(LeadAgentState.instance.isActive, isFalse, reason: 'the next press goes to Omi');
    }
  });

  test('a hosted agent keeps the button on screen while the server cannot say who has it', () async {
    final server = backend(lead: HostedAgent.claude.id, ready: {HostedAgent.claude});
    await server.service().load();
    server.failLeadAgent = true;
    final connections = await server.service().load();
    expect(connections.leadAgentName, 'Claude');
    expect(connections.takesButton(HostedAgent.claude), isTrue);
  });

  test('only Instinct is left out of voice, in the preview and in the copied prompt', () async {
    final service = backend().service();
    final instinct = KeyAgent.named('instinct');
    expect(instinct.supportsLeadAgent, isFalse);
    expect(service.previewPrompt(instinct), isNot(contains('voice-inbox')));
    expect((await service.preparePrompt(instinct)).prompt, isNot(contains('voice-inbox')));
    for (final name in ['Grok Bot', 'Hermes', 'OpenClaw', 'Claude Code', 'Codex', 'My Bot']) {
      final agent = KeyAgent.named(name);
      expect(agent.supportsLeadAgent, isTrue, reason: name);
      expect(service.previewPrompt(agent), contains('voice-inbox'), reason: name);
      expect((await service.preparePrompt(agent)).prompt, contains('voice-inbox'), reason: name);
    }
  });

  test('voice setup asks for a reply that proves the test arrived, not only an ok', () {
    final prompt = backend().service().voiceSetupPrompt(openClaw);
    expect(prompt, contains('`{"ok": true}` only means Omi sent the test'));
    expect(prompt, contains('reply to me right in our own chat, quoting the test text or test ID'));
  });

  test('testLeadAgent asks the server once and passes its answer on', () async {
    final server = backend(lead: 'key-OpenClaw')
      ..leadAgentTest = () async => LeadAgentTestResult.fromJson(const {
            'ok': false,
            'mode': 'webhook',
            'status_code': 500,
            'error': 'HTTP 500',
            'latency_ms': 12,
            'test_id': 'test_1',
            'agent_name': 'OpenClaw',
          });
    final result = await server.service().testLeadAgent();
    expect((result.ok, result.mode, result.error, result.latencyMs, result.agentName),
        (false, 'webhook', 'HTTP 500', 12, 'OpenClaw'));
    expect(server.leadAgentTests, 1);
    final bare = LeadAgentTestResult.fromJson(const {'ok': false, 'error': 'not_configured', 'mode': null});
    expect((bare.mode, bare.latencyMs), (null, null));
  });

  group('when the Lead Agent moves to a new key', () {
    Future<FakeAgentBackend> rekeyed() async {
      final server = backend(lead: 'key-OpenClaw');
      await server.service().preparePrompt(openClaw);
      server.useKey('key-new-1', DateTime.utc(2026, 10, 17));
      return server;
    }

    test('it stays the Lead Agent before its old key is revoked', () async {
      final server = await rekeyed();
      final connections = await server.service().load();
      expect(server.leadAgentWrites, ['key-new-1']);
      expect(server.revokedKeys, ['key-OpenClaw']);
      expect(connections.leadAgent, openClaw);
    });

    test('its old key stays when the server cannot say who leads', () async {
      final server = await rekeyed();
      LeadAgentState.instance.record('key-OpenClaw', uid: 'u1');
      server.failLeadAgent = true;
      await server.service().load();
      expect(server.revokedKeys, isEmpty);
      server.failLeadAgent = false;
      await server.service().load();
      expect(server.leadAgentWrites, ['key-new-1']);
      expect(server.revokedKeys, ['key-OpenClaw']);
    });

    test('its old key stays until the move is saved', () async {
      final server = await rekeyed();
      final service = AgentConnectService(
        loadGrants: () async => const McpOauthGrants(grants: []),
        loadKeys: () async => server.keys.values.toList(),
        deleteKey: (id) async => server.revokedKeys.add(id),
        loadLeadAgent: () async => const LeadAgentStatus(leadAgentKeyId: 'key-OpenClaw'),
        saveLeadAgent: (_) async => throw Exception('offline'),
      );
      final connections = await service.load();
      expect(server.revokedKeys, isEmpty);
      expect(connections.leadAgent, openClaw);
    });
  });

  group('LeadAgentState', () {
    test('is per account', () async {
      LeadAgentState.instance.record('k', uid: 'u1');
      expect(LeadAgentState.instance.isActive, isTrue);
      SharedPreferencesUtil().uid = 'u2';
      expect(LeadAgentState.instance.isActive, isFalse);
    });

    test('refresh keeps the last answer when it fails', () async {
      var asked = 0;
      final state = LeadAgentState(load: () async => ++asked == 1 ? 'k' : throw Exception('offline'));
      await state.refresh();
      await state.refresh();
      expect(asked, 2);
      expect(state.isActive, isTrue);
    });

    test('a change made during a refresh wins over its older answer', () async {
      final answer = Completer<String?>();
      final state = LeadAgentState(load: () => answer.future);
      final refresh = state.refresh();
      state.record(null, uid: 'u1');
      answer.complete('old');
      await refresh;
      expect(state.isActive, isFalse);
    });
  });
}
