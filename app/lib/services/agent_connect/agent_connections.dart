import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/backend/schema/connector_access.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/agent_connect/agent_prompts.dart';
import 'package:omi/services/agent_connect/zkr_share.dart';
import 'package:omi/utils/logger.dart';

/// Product name; never translated.
const chatGptBrandName = 'ChatGPT';

/// The approved ChatGPT directory listing: the one-tap ChatGPT path (same link as the macOS app's
/// `MemoryExportDestination.chatGPTDirectoryInstallURL`).
final chatGptDirectoryUrl =
    Uri.parse('https://chatgpt.com/plugins/plugin_asdk_app_6a1490df4c588191b9339ae21978c873?q=omi');

/// Opens ChatGPT with [prompt] typed in the composer.
Uri chatGptPromptUrl(String prompt) => Uri.https('chatgpt.com', '/', {'q': prompt});

/// OAuth client ids that mean "ChatGPT holds a grant". The directory listing always grants under
/// the prod id, even on a dev backend. Fallback when served metadata is absent.
const chatGptClientIds = {'omi-chatgpt-prod', 'omi-chatgpt-dev'};

/// Fallback when the backend does not serve ChatGPT required scopes. The backend
/// enforces each scope separately, so a grant missing one gets refused for that kind of question.
const chatGptRequiredScopes = {'memories.read', 'conversations.read', 'action_items.read', 'goals.read'};

/// Product name; never translated.
const claudeBrandName = 'Claude';

/// Claude's "Add custom connector" form. Claude has no one-tap listing for Omi yet, so the person
/// pastes the server URL there and approves Omi's sign-in; that sign-in is the OAuth grant.
final claudeConnectorUrl = Uri.parse('https://claude.ai/customize/connectors?modal=add-custom-connector');

/// OAuth client ids that mean "Claude holds a grant", when the backend does not serve them.
const claudeClientIds = {'omi-claude-prod', 'omi-claude-dev'};

/// Hosts whose Client ID Metadata Document URLs identify Claude. Claude registers through a URL-form
/// client id (CIMD) unless the person typed the advanced OAuth Client ID.
const _claudeClientHosts = {'claude.ai', 'claude.com', 'anthropic.com'};

/// Whether [clientId] is Claude: a registered id in [ids], or a metadata URL on a Claude host.
bool isClaudeClientId(String clientId, {Set<String> ids = claudeClientIds}) {
  if (ids.contains(clientId)) return true;
  final uri = Uri.tryParse(clientId);
  if (uri == null || uri.scheme != 'https') return false;
  return _claudeClientHosts.any((host) => uri.host == host || uri.host.endsWith('.$host'));
}

/// Agents that run on their own computer. They cannot approve Omi in the phone's browser, so each
/// gets its own MCP key, handed over through a one-time zkr link inside a copy-paste prompt.
///
/// Order is the order of the logo grid: coding agents first, then personal agents, then the
/// catch-all. Keys made before an agent had its own tile (under the catch-all) stay with it.
enum ComputerAgent {
  claudeCode('Claude Code'),
  codex('Codex'),
  cursor('Cursor'),
  openClaw('OpenClaw'),
  hermes('Hermes'),
  grokBot('Grok Bot'),
  muse('Muse'),
  instinct('Instinct'),
  other(null);

  const ComputerAgent(this.brandName);

  /// Product name; never translated. Null for the catch-all row.
  final String? brandName;

  /// The MCP key's name, which is also how the row finds its active key again. The suffix keeps a
  /// key someone named "Muse" or "Agent" on the web from being mistaken for one this screen made.
  String get keyName => '${brandName ?? 'Agent'} (Omi app)';
}

/// Mirrors the backend token check (`database/mcp_oauth.py`): only an `active`, unrevoked grant
/// whose optional expiry is still ahead lets ChatGPT call Omi.
bool isLiveGrant(Map<String, dynamic> grant, {DateTime? now}) {
  if (grant['status'] != 'active' || grant['revoked_at'] != null) return false;
  final expiresAt = grant['expires_at'];
  if (expiresAt == null) return true;
  final expiry = expiresAt is String ? DateTime.tryParse(expiresAt) : null;
  return expiry != null && expiry.isAfter(now ?? DateTime.now());
}

/// What is connected right now: live ChatGPT grants and the MCP key each computer agent holds.
@immutable
class AgentConnections {
  const AgentConnections({
    required this.chatGptGrantIds,
    required this.agentKeys,
    this.chatGptMissingScopes = const {},
    this.claudeGrantIds = const [],
  });

  final List<String> chatGptGrantIds;

  /// Live grants Claude holds (a custom connector the person approved).
  final List<String> claudeGrantIds;
  final Map<ComputerAgent, McpApiKey> agentKeys;

  /// Required scopes no live ChatGPT grant carries. Empty when the grants do not list scopes, so
  /// an older grant record is never mistaken for a partial one.
  final Set<String> chatGptMissingScopes;

  bool get chatGptConnected => chatGptGrantIds.isNotEmpty;

  bool get claudeConnected => claudeGrantIds.isNotEmpty;

  /// ChatGPT is connected but was approved without access the screens rely on; connecting again
  /// asks for it.
  bool get chatGptNeedsReconnect => chatGptConnected && chatGptMissingScopes.isNotEmpty;

  /// ChatGPT can look up a conversation for "Ask About This Conversation".
  bool get chatGptCanReadConversations => chatGptConnected && !chatGptMissingScopes.contains('conversations.read');

  AgentConnections withoutChatGpt() =>
      AgentConnections(chatGptGrantIds: const [], agentKeys: agentKeys, claudeGrantIds: claudeGrantIds);

  AgentConnections withoutClaude() => AgentConnections(
        chatGptGrantIds: chatGptGrantIds,
        agentKeys: agentKeys,
        chatGptMissingScopes: chatGptMissingScopes,
      );

  AgentConnections withoutAgentKey(ComputerAgent agent) => AgentConnections(
        chatGptGrantIds: chatGptGrantIds,
        agentKeys: {...agentKeys}..remove(agent),
        chatGptMissingScopes: chatGptMissingScopes,
        claudeGrantIds: claudeGrantIds,
      );

  static AgentConnections from({
    required List<Map<String, dynamic>> grants,
    required List<McpApiKey> keys,
    ConnectorAccess? chatGptAccess,
    ConnectorAccess? claudeAccess,
  }) {
    final clientIds = chatGptAccess?.clientIds ?? chatGptClientIds;
    final claudeIds = claudeAccess?.clientIds ?? claudeClientIds;
    final requiredScopes = chatGptAccess?.requiredScopes ?? chatGptRequiredScopes;
    final live = [
      for (final grant in grants)
        if (clientIds.contains(grant['client_id']) && isLiveGrant(grant) && grant['id'] is String) grant,
    ];
    final chatGpt = [for (final grant in live) grant['id'] as String];
    final claude = [
      for (final grant in grants)
        if (grant['client_id'] is String &&
            isClaudeClientId(grant['client_id'] as String, ids: claudeIds) &&
            isLiveGrant(grant) &&
            grant['id'] is String)
          grant['id'] as String,
    ];
    final scopes = <String>{
      for (final grant in live)
        if (grant['scopes'] is List) ...(grant['scopes'] as List).whereType<String>(),
    };
    final agentKeys = <ComputerAgent, McpApiKey>{};
    for (final agent in ComputerAgent.values) {
      final matches = keys.where((key) => key.name == agent.keyName).toList();
      if (matches.isNotEmpty) agentKeys[agent] = matches.first;
    }
    return AgentConnections(
      chatGptGrantIds: chatGpt,
      agentKeys: agentKeys,
      chatGptMissingScopes: scopes.isEmpty ? const {} : requiredScopes.difference(scopes),
      claudeGrantIds: claude,
    );
  }
}

/// The calls the Connect an Agent screens make. Fields are seams for tests.
class AgentConnectService {
  AgentConnectService({
    Future<McpOauthGrants> Function()? loadGrants,
    Future<void> Function(String grantId)? revokeGrant,
    Future<List<McpApiKey>> Function()? loadKeys,
    Future<McpApiKeyCreated> Function(String name)? createKey,
    Future<void> Function(String keyId)? deleteKey,
    Future<ZkrShare> Function(String secret)? share,
    String? apiBase,
  })  : _loadGrants = loadGrants ?? McpApi.getOauthGrants,
        _revokeGrant = revokeGrant ?? McpApi.revokeOauthGrant,
        _loadKeys = loadKeys ?? McpApi.getMcpApiKeys,
        _createKey = createKey ?? McpApi.createMcpApiKey,
        _deleteKey = deleteKey ?? McpApi.deleteMcpApiKey,
        _share = share ?? ((secret) => createZkrShare(secret, name: 'omi-mcp-key.txt')),
        _apiBase = apiBase;

  final Future<McpOauthGrants> Function() _loadGrants;
  final Future<void> Function(String grantId) _revokeGrant;
  final Future<List<McpApiKey>> Function() _loadKeys;
  final Future<McpApiKeyCreated> Function(String name) _createKey;
  final Future<void> Function(String keyId) _deleteKey;
  final Future<ZkrShare> Function(String secret) _share;
  final String? _apiBase;

  Future<AgentConnections> load() async {
    final results = await Future.wait([_loadGrants(), _loadKeys()]);
    return AgentConnections.from(
      grants: (results[0] as McpOauthGrants).grants,
      chatGptAccess: (results[0] as McpOauthGrants).chatGptAccess,
      claudeAccess: (results[0] as McpOauthGrants).claudeAccess,
      keys: results[1] as List<McpApiKey>,
    );
  }

  /// Whether anything at all reaches Omi over MCP: a live OAuth grant from any app, or any MCP key
  /// (including keys made on the web or desktop). Throws when either list cannot load, so a caller
  /// never mistakes "offline" for "nothing connected".
  Future<bool> hasAnyConnection() async {
    final results = await Future.wait([_loadGrants(), _loadKeys()]);
    final grants = (results[0] as McpOauthGrants).grants;
    final keys = results[1] as List<McpApiKey>;
    return keys.isNotEmpty || grants.any(isLiveGrant);
  }

  /// Whether ChatGPT can look up a conversation; grants only, for surfaces that do not show keys.
  Future<bool> chatGptCanReadConversations() async {
    final response = await _loadGrants();
    return AgentConnections.from(
      grants: response.grants,
      keys: const [],
      chatGptAccess: response.chatGptAccess,
    ).chatGptCanReadConversations;
  }

  Future<void> disconnectChatGpt(AgentConnections connections) =>
      Future.wait(connections.chatGptGrantIds.map(_revokeGrant));

  Future<void> disconnectClaude(AgentConnections connections) =>
      Future.wait(connections.claudeGrantIds.map(_revokeGrant));

  /// The hosted MCP server URL a custom connector (Claude) is pointed at.
  String get mcpServerUrl => hostedMcpUrl(_base);

  /// The prompt [agent] receives, with a placeholder where the one-time link goes. Shown before
  /// any key exists, so opening the sheet never creates one.
  String previewPrompt() => buildMcpKeyPrompt(_base, '<one-time secure link — made when you copy>');

  /// Creates a key named for [agent], seals it in a one-time link, and returns the prompt that
  /// carries the link. If the link cannot be made, the new key is deleted again. Older keys are left
  /// alone here; [retireOlderKeys] replaces them once the new prompt has been handed over.
  Future<PreparedAgentPrompt> preparePrompt(ComputerAgent agent) async {
    final created = await _createKey(agent.keyName);
    try {
      final share = await _share(created.key);
      return PreparedAgentPrompt(prompt: buildMcpKeyPrompt(_base, share.agentLink), keyId: created.id);
    } catch (_) {
      await _deleteKey(created.id).catchError((_) {});
      rethrow;
    }
  }

  /// One live key per agent: revokes every key with [agent]'s name except [keepKeyId]. Called only
  /// after the new prompt was copied, so an abandoned or failed attempt never cuts off a working
  /// agent, and a list that missed a key (a failed reload) cannot leave a forgotten one behind.
  /// Best effort: the next link for this agent retries.
  Future<void> retireOlderKeys(ComputerAgent agent, String keepKeyId) async {
    try {
      final older = (await _loadKeys()).where((key) => key.name == agent.keyName && key.id != keepKeyId);
      await Future.wait(older.map((key) => _deleteKey(key.id)));
    } catch (e) {
      // Still best effort, but no longer silent: revokeAgent sweeps any key left behind.
      Logger.debug('retireOlderKeys failed for ${agent.keyName}: $e');
    }
  }

  String get _base => _apiBase ?? Env.apiBaseUrl ?? 'https://api.omi.me/';

  Future<void> revokeKey(String keyId) => _deleteKey(keyId);

  /// Revokes every key [agent] holds, not only the one on screen: a failed [retireOlderKeys] can
  /// leave an older key alive under the same name. Reloads the list first, so a stale screen cannot
  /// miss one, and throws if any delete fails so the agent is never shown gone while a key works.
  ///
  /// If the list itself cannot load, the shown key is still revoked and the call throws, so the
  /// sheet says it failed and a retry (with a working list) sweeps the rest. A key the list no
  /// longer has is already gone and is not deleted twice.
  Future<void> revokeAgent(ComputerAgent agent, {required String shownKeyId}) async {
    final List<McpApiKey> listed;
    try {
      listed = await _loadKeys();
    } catch (_) {
      await _deleteKey(shownKeyId);
      rethrow;
    }
    final ids = [
      for (final key in listed)
        if (key.name == agent.keyName) key.id
    ];
    await Future.wait(ids.map(_deleteKey));
  }
}

@immutable
class PreparedAgentPrompt {
  const PreparedAgentPrompt({required this.prompt, required this.keyId});

  /// The copy-paste prompt, carrying the one-time link.
  final String prompt;

  /// The key the link holds, so a fresh link can replace it.
  final String keyId;
}
