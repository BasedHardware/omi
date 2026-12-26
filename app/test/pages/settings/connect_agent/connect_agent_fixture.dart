import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/backend/schema/connector_access.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/agent_connect/zkr_share.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/app_channel.dart';

const fakeAgentLink = 'https://zkr.scalingforever.com/a/AbCdEfGhIjKlMnOpQrStUv#v1.KEYKEYKEY.TOKENTOKEN';

/// An in-memory backend for the Connect an Agent screens: grants, keys, and a zkr link that never
/// leaves the process.
class FakeAgentBackend {
  FakeAgentBackend({
    this.chatGptConnected = false,
    this.claudeConnected = false,
    this.museConnected = false,
    Map<String, DateTime?> keys = const {},
    Set<String> manualKeys = const {},
    this.failLoad = false,
    this.chatGptScopes,
    this.channel = AppChannel.store,
    this.leadKeyId,
    Map<String, Map<String, dynamic>> voiceInbox = const {},
  }) : keys = {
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

  /// The build the screens run in; TestFlight ([AppChannel.beta]) shows the Lead Agent.
  final AppChannel channel;
  String? leadKeyId;
  bool failLeadAgent = false;
  int leadAgentReads = 0;
  final leadAgentWrites = <String?>[];

  /// Answers Send Test; each call is counted in [leadAgentTests].
  Future<LeadAgentTestResult> Function() leadAgentTest = () async => const LeadAgentTestResult(ok: true);
  int leadAgentTests = 0;

  /// A Claude custom connector, granted through Claude's metadata-document client id.
  bool claudeConnected;

  /// Muse signed in with the meta-muse client id.
  bool museConnected;
  bool failLoad;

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

  /// The agent used [id] at [when], as the server records on its first authenticated call.
  void useKey(String id, DateTime when) {
    final key = keys[id]!;
    keys[id] = McpApiKey.fromJson({
      'id': key.id,
      'name': key.name,
      'key_prefix': key.keyPrefix,
      'created_at': key.createdAt.toUtc().toIso8601String(),
      'last_used_at': when.toUtc().toIso8601String(),
    });
  }

  AgentConnectService service() => AgentConnectService(
        apiBase: 'https://api.omi.me/',
        channel: () => channel,
        loadLeadAgent: () async {
          leadAgentReads++;
          if (failLeadAgent) throw Exception('offline');
          return leadKeyId;
        },
        saveLeadAgent: (keyId) async {
          if (failLeadAgent) throw Exception('offline');
          leadAgentWrites.add(keyId);
          return leadKeyId = keyId;
        },
        testLeadAgent: () {
          leadAgentTests++;
          return leadAgentTest();
        },
        loadGrants: () async {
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
        createKey: (name) async {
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
        },
        share: (_) async {
          await holdShare?.future;
          return const ZkrShare(id: 'AbCdEfGhIjKlMnOpQrStUv', agentLink: fakeAgentLink);
        },
      );
}

Widget connectAgentHost(Widget home, {Brightness brightness = Brightness.dark}) {
  OmiColors.active = OmiColors.forBrightness(brightness);
  return MaterialApp(
    theme: buildOmiTheme(brightness: brightness),
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    home: home,
  );
}

/// Records what the screens put on the clipboard.
List<String> captureClipboard(WidgetTester tester) {
  final copied = <String>[];
  OmiClipboard.debugSystemConfirmsCopy = false;
  addTearDown(() => OmiClipboard.debugSystemConfirmsCopy = null);
  tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
    if (call.method == 'Clipboard.setData') copied.add((call.arguments as Map)['text'] as String);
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

/// A phone-width screen tall enough that every row of Connect an Agent is built and tappable.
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
