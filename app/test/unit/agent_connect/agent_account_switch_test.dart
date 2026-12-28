// The account changes while a request about the pendant button is on its way: nothing more is sent for the
// first one, and its answer changes nothing on the phone or in the second one.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/connector_access.dart';
import 'package:omi/backend/schema/lead_agent.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _Env implements EnvFields {
  @override
  String? get apiBaseUrl => 'https://api.omi.me/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Firebase implements AuthTokenGateway {
  String? uid;

  @override
  AuthUserSnapshot? get currentUser => uid == null ? null : AuthUserSnapshot(uid: uid!);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;

  @override
  Future<void> signOut() async {}
}

McpApiKey _key(String id, {required int day, bool used = true}) => McpApiKey.fromJson({
      'id': id,
      'name': 'OpenClaw (Omi app)',
      'key_prefix': 'omi_mcp_ab',
      'created_at': '2026-10-${day}T09:00:00Z',
      if (used) 'last_used_at': '2026-10-${day}T10:00:00Z',
    });

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final openClaw = KeyAgent.listed(ComputerAgent.openClaw);

  setUpAll(() {
    PlatformManager.initializeForLocalHarness();
    Env.init(_Env());
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'u1'});
    await SharedPreferencesUtil.init();
    LeadAgentState.instance = LeadAgentState(load: () async => null);
    addTearDown(() => LeadAgentState.instance = LeadAgentState());
  });

  String? savedFor(String uid) => LeadAgentState.instance.keyIdFor(uid);

  void switchAccount() {
    SharedPreferencesUtil().clearUserDisplayCache();
    SharedPreferencesUtil().uid = 'u2';
  }

  /// Runs [action], which may fail, and hides how.
  Future<void> attempt(Future<Object?> Function() action) async {
    try {
      await action();
    } catch (_) {}
  }

  group('requests', () {
    /// A server that sees the account change before it answers with [status]. Returns the requests it got.
    Future<List<String>> serve(int status, Future<void> Function() action) async {
      final overrides = HttpOverrides.current;
      HttpOverrides.global = null;
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      final requests = <String>[];
      server.listen((request) async {
        requests.add('${request.method} ${request.uri.path}');
        await request.drain<void>();
        SharedPreferencesUtil().uid = 'u2';
        request.response
          ..statusCode = status
          ..headers.contentType = ContentType.json
          ..write(jsonEncode({
            'lead_agent_key_id': 'k1',
            'hosted_agents': <Object>[],
            'message': 'm',
            'url': 'https://chatgpt.com/',
            'ok': true,
          }));
        await request.response.close();
      });
      Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
      try {
        await action();
        return requests;
      } finally {
        Env.clearApiBaseUrlOverrideForTesting();
        HttpOverrides.global = overrides;
        await server.close(force: true);
      }
    }

    for (final MapEntry(key: name, value: call) in <String, Future<Object?> Function()>{
      'reading who has the button': McpApi.getLeadAgent,
      'choosing who has it': () => McpApi.setLeadAgent('k1'),
      'the setup of a hosted agent': () => McpApi.getButtonAgentSetup('chatgpt'),
      'connecting Claude': () => McpApi.connectClaudeRoutine('pasted'),
      'disconnecting a hosted agent': () => McpApi.disconnectButtonAgent('chatgpt'),
      'a test': McpApi.testLeadAgent,
    }.entries) {
      test('$name drops an answer that comes after the account changed', () async {
        final requests = await serve(200, () => expectLater(call(), throwsException));
        expect(requests, hasLength(1));
      });

      test('$name is not sent while the phone and the sign-in name different accounts', () async {
        final firebase = _Firebase()..uid = 'u2';
        AuthService.installLocalHarnessTokenGateway(firebase);
        addTearDown(() => firebase.uid = null);
        expect(await serve(200, () => expectLater(call(), throwsException)), isEmpty);
      });
    }

    test('a key is not made in the other account', () async {
      expect(await serve(404, () => attempt(() => McpApi.createMcpApiKey('OpenClaw'))), ['GET /v1/mcp/keys/scopes']);
    });

    test('a choice that failed is not sent again for the other account', () async {
      expect(await serve(503, () => attempt(() => McpApi.setLeadAgent('k1'))), hasLength(1));
    });
  });

  test('an answer to refresh is not kept for an account that signed out', () async {
    final answer = Completer<String?>();
    final state = LeadAgentState(load: () => answer.future);
    final refresh = state.refresh();
    switchAccount();
    answer.complete('k1');
    await refresh;
    expect(savedFor('u1'), isNull);
    expect(savedFor('u2'), isNull);
  });

  test('a choice and a Claude setup leave nothing behind for an account that signed out', () async {
    for (final start in <Future<void> Function(AgentConnectService)>[
      (service) => service.setLeadAgent('k1'),
      (service) => service.connectClaudeRoutine('pasted'),
    ]) {
      SharedPreferencesUtil().uid = 'u1';
      final answer = Completer<LeadAgentStatus>();
      final service =
          AgentConnectService(saveLeadAgent: (_) => answer.future, connectClaudeRoutine: (_) => answer.future);
      final done = attempt(() => start(service));
      switchAccount();
      answer.complete(const LeadAgentStatus(leadAgentKeyId: 'k1'));
      await done;
      expect(savedFor('u1'), isNull);
      expect(savedFor('u2'), isNull);
    }
  });

  test('disconnecting stops before it takes anything back from the other account', () async {
    final revoked = <String>[];
    final answer = Completer<LeadAgentStatus>();
    final service = AgentConnectService(
      disconnectButton: (_) => answer.future,
      revokeGrant: (id) async => revoked.add(id),
    );
    final done = attempt(() => service.disconnect(HostedAgent.chatGpt,
        const AgentConnections(chatGptGrantIds: ['g1'], agentKeys: {}, readyHosted: {HostedAgent.chatGpt})));
    switchAccount();
    answer.complete(const LeadAgentStatus());
    await done;
    expect(revoked, isEmpty);
  });

  test("disconnecting never revokes the other account's keys", () async {
    final revoked = <String>[];
    final keys = Completer<List<McpApiKey>>();
    final service = AgentConnectService(loadKeys: () => keys.future, deleteKey: (id) async => revoked.add(id));
    final done = attempt(() => service.revokeAgent(openClaw, shownKeyId: 'k-first'));
    switchAccount();
    keys.complete([_key('k-second', day: 14)]);
    await done;
    expect(revoked, isEmpty);
  });

  group('loading the connections', () {
    late Completer<LeadAgentStatus> read;
    late Completer<LeadAgentStatus> moved;
    late List<String?> writes;
    late List<String> revoked;

    AgentConnectService service() {
      read = Completer();
      moved = Completer();
      writes = [];
      revoked = [];
      return AgentConnectService(
        loadGrants: () async => const McpOauthGrants(grants: []),
        loadKeys: () async => [_key('k-old', day: 14), _key('k-new', day: 16)],
        loadLeadAgent: () => read.future,
        saveLeadAgent: (id) {
          writes.add(id);
          return moved.future;
        },
        deleteKey: (id) async => revoked.add(id),
      );
    }

    test('changes nothing once another account is signed in', () async {
      final done = attempt(service().load);
      await pumpEventQueue();
      switchAccount();
      moved.complete(const LeadAgentStatus(leadAgentKeyId: 'k-new'));
      read.complete(const LeadAgentStatus(leadAgentKeyId: 'k-old'));
      await done;
      expect(writes, isEmpty);
      expect(revoked, isEmpty);
      expect(savedFor('u1'), isNull);
      expect(savedFor('u2'), isNull);
    });

    test('stops when the account changes while the button moves to a newer key', () async {
      final done = attempt(service().load);
      read.complete(const LeadAgentStatus(leadAgentKeyId: 'k-old'));
      await pumpEventQueue();
      expect(writes, ['k-new']);
      switchAccount();
      moved.complete(const LeadAgentStatus(leadAgentKeyId: 'k-new'));
      await done;
      expect(revoked, isEmpty);
      expect(savedFor('u1'), isNull);
      expect(savedFor('u2'), isNull);
    });
  });
}
