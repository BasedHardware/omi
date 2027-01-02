import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/integrations.dart';
import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/backend/schema/connector_access.dart';
import 'package:omi/backend/schema/lead_agent.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/agent_connect/zkr_share.dart';
import 'package:omi/ui/ui.dart';

const fakeAgentLink = 'https://zkr.scalingforever.com/a/AbCdEfGhIjKlMnOpQrStUv#v1.KEYKEYKEY.TOKENTOKEN';

/// An in-memory backend for the agent screens in Integrations: grants, keys, who has the pendant button,
/// and a zkr link that never leaves the process.
class FakeAgentBackend {
  FakeAgentBackend({
    this.chatGptConnected = false,
    this.claudeConnected = false,
    this.museConnected = false,
    Map<String, DateTime?> keys = const {},
    Set<String> manualKeys = const {},
    this.failLoad = false,
    this.chatGptScopes,
    this.leadAgentId,
    Set<HostedAgent> readyHosted = const {},
    Map<String, Map<String, dynamic>> voiceInbox = const {},
  })  : readyHosted = {...readyHosted},
        keys = {
          for (final entry in keys.entries)
            'key-${entry.key}': McpApiKey.fromJson({
              'id': 'key-${entry.key}',
              // [manualKeys] were made in Settings or on the web, so they carry no suffix.
              'name': manualKeys.contains(entry.key) ? entry.key : '${entry.key} (Omi app)',
              'key_prefix': 'omi_mcp_ab',
              'created_at': '2026-10-14T09:00:00Z',
              if (entry.value != null) 'last_used_at': entry.value!.toUtc().toIso8601String(),
              if (voiceInbox[entry.key] != null) 'voice_inbox': voiceInbox[entry.key],
            }),
        };

  bool chatGptConnected;

  /// Who has the pendant button: a key's id or a hosted agent's. Null is Omi.
  String? leadAgentId;

  /// Hosted agents that take the button now.
  final Set<HostedAgent> readyHosted;
  bool failLeadAgent = false;
  final leadAgentWrites = <String?>[];

  /// The hosted agents whose setup was asked for, and what the person pasted for Claude.
  final setups = <String>[];
  bool failSetup = false;

  /// The page the setup message goes in, when it is not the agent's usual one.
  String? setupUrl;

  /// Opens the setup chat in the agent's own app.
  String? setupAppUrl;
  final claudePastes = <String>[];

  /// Claude does not know the token that was pasted.
  bool rejectClaudeRoutine = false;

  /// Answers Send Test; each call is counted in [leadAgentTests].
  Future<LeadAgentTestResult> Function() leadAgentTest = () async => const LeadAgentTestResult(ok: true);
  int leadAgentTests = 0;

  /// A Claude custom connector, granted through Claude's metadata-document client id.
  bool claudeConnected;

  /// Muse signed in with the meta-muse client id.
  bool museConnected;
  bool failLoad;

  /// How often the screens asked what is connected.
  int loads = 0;

  /// Scopes on the ChatGPT grant; null leaves them off the record.
  List<String>? chatGptScopes;

  /// When set, the zkr link is held until it completes.
  Completer<void>? holdShare;

  /// When set, a new key is made at once but returned only when this completes.
  Completer<void>? holdCreate;
  final Map<String, McpApiKey> keys;
  final created = <String>[];
  final revokedKeys = <String>[];
  final revokedGrants = <String>[];

  /// The agent used [id] at [when], as the server records on its first authenticated call. [voiceInbox] is
  /// how it takes voice, once it has set that up.
  void useKey(String id, DateTime when, {Map<String, dynamic>? voiceInbox}) {
    final key = keys[id]!;
    keys[id] = McpApiKey.fromJson({
      'id': key.id,
      'name': key.name,
      'key_prefix': key.keyPrefix,
      'created_at': key.createdAt.toUtc().toIso8601String(),
      'last_used_at': when.toUtc().toIso8601String(),
      if (voiceInbox != null) 'voice_inbox': voiceInbox,
    });
    if (voiceInbox?['ready'] == true) _offerButton(id);
  }

  /// ChatGPT subscribed to the button, or Claude's routine answered its first run.
  void setUpHosted(HostedAgent agent) {
    readyHosted.add(agent);
    _offerButton(agent.id);
  }

  /// As on the server: an agent that is set up takes the button unless the person chose who has it.
  void _offerButton(String id) {
    if (leadAgentWrites.isEmpty) leadAgentId = id;
  }

  LeadAgentStatus get _leadAgent => LeadAgentStatus(
        leadAgentKeyId: leadAgentId,
        hostedAgents: [
          for (final agent in HostedAgent.values)
            HostedAgentStatus(
              id: agent.id,
              agent: agent.label,
              name: agent.displayName,
              ready: readyHosted.contains(agent),
            ),
        ],
      );

  AgentConnectService service() => AgentConnectService(
        apiBase: 'https://api.omi.me/',
        loadLeadAgent: () async {
          if (failLeadAgent) throw Exception('offline');
          return _leadAgent;
        },
        saveLeadAgent: (id) async {
          if (failLeadAgent) throw Exception('offline');
          leadAgentWrites.add(id);
          leadAgentId = id;
          return _leadAgent;
        },
        testLeadAgent: () {
          leadAgentTests++;
          return leadAgentTest();
        },
        buttonSetup: (agent) async {
          if (failSetup) throw Exception('offline');
          setups.add(agent);
          final host = agent == 'claude' ? 'claude.ai' : 'chatgpt.com';
          return ButtonAgentSetup(
              message: 'message for $agent', url: setupUrl ?? 'https://$host/setup', appUrl: setupAppUrl);
        },
        connectClaudeRoutine: (pasted) async {
          claudePastes.add(pasted);
          if (!pasted.contains('sk-ant-oat01-')) throw const ButtonAgentException('routine_token_missing');
          if (!pasted.contains('trig_')) throw const ButtonAgentException('routine_id_missing');
          if (rejectClaudeRoutine) throw const ButtonAgentException('routine_rejected');
          setUpHosted(HostedAgent.claude);
          return _leadAgent;
        },
        disconnectButton: (label) async {
          final agent = HostedAgent.values.firstWhere((agent) => agent.label == label);
          readyHosted.remove(agent);
          if (leadAgentId == agent.id) leadAgentId = null;
          return _leadAgent;
        },
        loadGrants: () async {
          loads++;
          if (failLoad) throw Exception('offline');
          return McpOauthGrants(grants: [
            if (chatGptConnected)
              {
                'id': 'grant-chatgpt',
                'status': 'active',
                'client_id': 'omi-chatgpt-prod',
                if (chatGptScopes != null) 'scopes': chatGptScopes
              },
            if (claudeConnected)
              {
                'id': 'grant-claude',
                'status': 'active',
                'client_id': 'https://claude.ai/oauth/mcp-oauth-client-metadata',
              },
            if (museConnected) {'id': 'grant-muse', 'status': 'active', 'client_id': 'meta-muse'},
          ]);
        },
        revokeGrant: (id) async {
          revokedGrants.add(id);
          if (id == 'grant-chatgpt') chatGptConnected = false;
          if (id == 'grant-claude') claudeConnected = false;
          if (id == 'grant-muse') museConnected = false;
        },
        loadKeys: () async => keys.values.toList(),
        createKey: (name, {unclaimedTtlSeconds}) async {
          created.add(name);
          final id = 'key-new-${created.length}';
          // Each new key is a minute newer than the last, as on the server.
          final createdAt = DateTime.utc(2026, 10, 16, 12, created.length).toIso8601String();
          keys[id] = McpApiKey.fromJson({
            'id': id,
            'name': name,
            'key_prefix': 'omi_mcp_ab',
            'created_at': createdAt,
          });
          await holdCreate?.future;
          return McpApiKeyCreated.fromJson({
            'id': id,
            'name': name,
            'key': 'omi_mcp_secret',
            'key_prefix': 'omi_mcp_ab',
            'created_at': '2026-10-16T12:00:00Z',
          });
        },
        deleteKey: (id) async {
          revokedKeys.add(id);
          keys.remove(id);
          if (leadAgentId == id) leadAgentId = null;
        },
        share: (_) async {
          await holdShare?.future;
          return const ZkrShare(id: 'AbCdEfGhIjKlMnOpQrStUv', agentLink: fakeAgentLink);
        },
      );
}

/// The apps on a page where only agents matter: the calendar and Apple Health, neither connected.
IntegrationProvider unconnectedApps() => IntegrationProvider(
      fetchStatus: (key) async => IntegrationResponse(appKey: key, connected: false),
      persistPref: (_, __) async {},
    );

Widget connectAgentHost(Widget home, {Brightness brightness = Brightness.dark}) {
  OmiColors.active = OmiColors.forBrightness(brightness);
  return ChangeNotifierProvider<IntegrationProvider>(
    create: (_) => unconnectedApps(),
    child: MaterialApp(
      theme: buildOmiTheme(brightness: brightness),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: home,
    ),
  );
}

/// Records what the screens put on the clipboard. They paste [pasted], or what they last copied.
List<String> captureClipboard(WidgetTester tester, {String? Function()? pasted}) {
  final copied = <String>[];
  OmiClipboard.debugSystemConfirmsCopy = false;
  addTearDown(() => OmiClipboard.debugSystemConfirmsCopy = null);
  tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
    if (call.method == 'Clipboard.setData') copied.add((call.arguments as Map)['text'] as String);
    if (call.method == 'Clipboard.getData') return {'text': pasted == null ? copied.lastOrNull : pasted()};
    return null;
  });
  addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, null));
  return copied;
}

Future<void> settle(WidgetTester tester) async {
  for (var i = 0; i < 6; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

/// A phone-width screen tall enough that every row is built and tappable.
void useTallViewport(WidgetTester tester) {
  tester.view.physicalSize = const Size(390, 1800);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

void usePhoneViewport(WidgetTester tester) {
  tester.view.physicalSize = const Size(390, 844);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

/// What the device-info plugin answers on an Android phone of version [sdk].
Map<String, Object> androidDevice(int sdk) => {
      'version': {
        'codename': 'REL',
        'incremental': '1',
        'release': '$sdk',
        'sdkInt': sdk,
      },
      for (final field in [
        'board',
        'bootloader',
        'brand',
        'device',
        'display',
        'fingerprint',
        'hardware',
        'host',
        'id',
        'manufacturer',
        'model',
        'product',
        'tags',
        'type',
        'serialNumber',
      ])
        field: 'test',
      'isPhysicalDevice': true,
      'isLowRamDevice': false,
      for (final size in ['freeDiskSize', 'totalDiskSize', 'physicalRamSize', 'availableRamSize']) size: 1,
    };
