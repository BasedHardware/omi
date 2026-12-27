import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/backend/schema/connector_access.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/agent_connect/agent_prompts.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/services/agent_connect/zkr_share.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/app_channel.dart';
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

/// Product name; never translated.
const museBrandName = 'Muse';

/// Muse (Meta's personal agent) connects through Omi's sign-in, not a key: the person types this
/// client ID into Muse, Muse opens Omi's consent page, and the approval is an OAuth grant. Fallback
/// when the backend does not serve Muse's client ids.
const museClientId = 'meta-muse';
const museClientIds = {museClientId};

/// The suffix on every key this screen makes. It keeps a key someone named "Instinct" on the web
/// from being mistaken for one this screen made, and lets the backend label the agent for analytics
/// (`backend/config/mcp_agents.py`).
const appKeySuffix = ' (Omi app)';

/// The longest name a person can give their own agent.
const maxAgentNameLength = 40;

/// Agents listed by name that run on their own computer. They cannot approve Omi in the phone's
/// browser, so each gets its own MCP key, handed over through a one-time zkr link inside a
/// copy-paste prompt. Any other agent is added by name ([KeyAgent.named]).
///
/// Order is the order on screen. The backend maps the same names to analytics labels in
/// `backend/config/mcp_agents.py`; a name added here must be added there.
enum ComputerAgent {
  grokBot('Grok Bot', 'grok_bot'),
  instinct('Instinct', 'instinct'),
  hermes('Hermes', 'hermes'),
  openClaw('OpenClaw', 'openclaw');

  const ComputerAgent(this.brandName, this.label);

  /// Product name; never translated.
  final String brandName;

  /// Analytics label, the same one the backend reports for this agent's key.
  final String label;

  /// Whether this agent can receive pendant voice: it must keep a listener running or take a
  /// webhook. Instinct's hosted sandbox does neither. The backend refuses the same agents
  /// (`VOICE_INBOX_UNSUPPORTED_AGENTS` in `backend/config/mcp_agents.py`).
  bool get supportsLeadAgent => switch (this) {
        instinct => false,
        grokBot || hermes || openClaw => true,
      };

  /// The listed agent called [name], ignoring case and surrounding space.
  static ComputerAgent? byName(String name) {
    final wanted = name.trim().toLowerCase();
    for (final agent in values) {
      if (agent.brandName.toLowerCase() == wanted) return agent;
    }
    return null;
  }
}

/// An agent that reaches Omi with its own MCP key: a listed [ComputerAgent], or one the person
/// named. Two agents are the same agent when their names match ignoring case, because the key
/// name is the only record of which agent holds a key. A key made anywhere else is its own agent
/// ([KeyAgent.manual]).
@immutable
class KeyAgent {
  const KeyAgent._(this.name, this.listed, {this.manualKeyId});

  KeyAgent.listed(ComputerAgent agent) : this._(agent.brandName, agent);

  /// The agent a person typed; a listed agent's name becomes that agent.
  factory KeyAgent.named(String name) {
    final trimmed = name.trim();
    final listed = ComputerAgent.byName(trimmed);
    return listed == null ? KeyAgent._(trimmed, null) : KeyAgent.listed(listed);
  }

  /// The agent holding a key this screen did not make (Settings, web, desktop). It keeps the key's
  /// exact name, and never joins another agent's keys, whatever either is called.
  KeyAgent.manual(McpApiKey key) : this._(key.name, null, manualKeyId: key.id);

  /// The agent a key made by this screen belongs to, or null for a key named anywhere else.
  static KeyAgent? fromKeyName(String keyName) {
    if (!keyName.endsWith(appKeySuffix)) return null;
    final name = keyName.substring(0, keyName.length - appKeySuffix.length).trim();
    return name.isEmpty ? null : KeyAgent.named(name);
  }

  /// The agent holding [key], wherever the key was made.
  factory KeyAgent.forKey(McpApiKey key) => fromKeyName(key.name) ?? KeyAgent.manual(key);

  /// What the person sees; never translated.
  final String name;

  /// Null for an agent the person named.
  final ComputerAgent? listed;

  /// The one key of an agent this screen did not connect; null for every other agent.
  final String? manualKeyId;

  bool get isManual => manualKeyId != null;

  bool get isCustom => listed == null;

  /// See [ComputerAgent.supportsLeadAgent]. An agent the person named may lead.
  bool get supportsLeadAgent => listed?.supportsLeadAgent ?? true;

  /// The key's name, which is also how this agent finds its keys again.
  String get keyName => '$name$appKeySuffix';

  /// Analytics label: the listed agent's, or `custom`. The name a person typed never leaves the
  /// device; the backend labels well-known names (Codex, Cursor, ...) from the key name itself.
  String get label => listed?.label ?? 'custom';

  Object get _identity => manualKeyId == null ? name.toLowerCase() : (manualKeyId,);

  @override
  bool operator ==(Object other) => other is KeyAgent && other._identity == _identity;

  @override
  int get hashCode => _identity.hashCode;

  @override
  String toString() => 'KeyAgent($name)';
}

/// Why a typed agent name cannot be used, or null when it can.
enum AgentNameProblem { empty, tooLong, reserved }

AgentNameProblem? agentNameProblem(String name) {
  final trimmed = name.trim();
  if (trimmed.isEmpty) return AgentNameProblem.empty;
  if (trimmed.length > maxAgentNameLength) return AgentNameProblem.tooLong;
  // The suffix would make the key name ambiguous.
  if (trimmed.toLowerCase().contains(appKeySuffix.trim().toLowerCase())) return AgentNameProblem.reserved;
  return null;
}

/// The key an agent's row describes among the keys it holds: the newest one the agent has used,
/// else the newest one (a link it has not run yet).
McpApiKey currentAgentKey(List<McpApiKey> keys) {
  final used = keys.where((key) => key.lastUsedAt != null).toList();
  final pool = used.isEmpty ? keys : used;
  return pool.reduce((a, b) => b.createdAt.isAfter(a.createdAt) ? b : a);
}

/// Whether the agent holding [key] can receive what its person says to the pendant now.
bool isVoiceReady(McpApiKey key) => (key.voiceInbox?.ready ?? false) && KeyAgent.forKey(key).supportsLeadAgent;

/// Keys an agent no longer needs: every key made before the newest key it has used. A new link
/// replaces the old key only once the agent has actually used the new one, so copying a fresh
/// prompt (or abandoning it) never cuts off an agent that works.
List<McpApiKey> supersededAgentKeys(List<McpApiKey> keys) {
  final byAgent = <KeyAgent, List<McpApiKey>>{};
  for (final key in keys) {
    final agent = KeyAgent.fromKeyName(key.name);
    if (agent != null) byAgent.putIfAbsent(agent, () => []).add(key);
  }
  return [
    for (final group in byAgent.values)
      if (group.any((key) => key.lastUsedAt != null))
        ...() {
          final newestUsed = currentAgentKey(group);
          return group.where((key) => key.createdAt.isBefore(newestUsed.createdAt));
        }(),
  ];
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

/// What is connected right now: live OAuth grants (ChatGPT, Claude, Muse) and the MCP key each
/// key agent holds.
@immutable
class AgentConnections {
  const AgentConnections({
    required this.chatGptGrantIds,
    required this.agentKeys,
    this.chatGptMissingScopes = const {},
    this.claudeGrantIds = const [],
    this.museGrantIds = const [],
    this.keys = const [],
    this.leadAgentKeyId,
  });

  final List<String> chatGptGrantIds;

  /// The key pendant voice questions go to, or null when Omi answers them.
  final String? leadAgentKeyId;

  /// Every MCP key on the account, wherever it was made.
  final List<McpApiKey> keys;

  /// The key [leadAgentKeyId] names, voice-ready or not.
  McpApiKey? get leadAgentKey => keys.where((key) => key.id == leadAgentKeyId).firstOrNull;

  /// The agent that holds [leadAgentKey].
  KeyAgent? get leadAgent => switch (leadAgentKey) { final key? => KeyAgent.forKey(key), null => null };

  /// Every key that can answer the pendant button now, most recently active first.
  List<McpApiKey> get voiceReadyKeys {
    DateTime active(McpApiKey key) => key.voiceInbox?.lastSeenAt ?? key.lastUsedAt ?? key.createdAt;
    String name(McpApiKey key) => KeyAgent.forKey(key).name.toLowerCase();
    return keys.where(isVoiceReady).toList()
      ..sort((a, b) {
        final byActivity = active(b).compareTo(active(a));
        return byActivity != 0 ? byActivity : name(a).compareTo(name(b));
      });
  }

  /// Live grants Claude holds (a custom connector the person approved).
  final List<String> claudeGrantIds;

  /// Live grants Muse holds.
  final List<String> museGrantIds;

  /// The key each agent's row describes ([currentAgentKey]).
  final Map<KeyAgent, McpApiKey> agentKeys;

  /// Required scopes no live ChatGPT grant carries. Empty when the grants do not list scopes, so
  /// an older grant record is never mistaken for a partial one.
  final Set<String> chatGptMissingScopes;

  bool get chatGptConnected => chatGptGrantIds.isNotEmpty;

  bool get claudeConnected => claudeGrantIds.isNotEmpty;

  bool get museConnected => museGrantIds.isNotEmpty;

  /// ChatGPT is connected but was approved without access the screens rely on; connecting again
  /// asks for it.
  bool get chatGptNeedsReconnect => chatGptConnected && chatGptMissingScopes.isNotEmpty;

  /// Agents the person named themselves, and keys made elsewhere that take voice, alphabetically.
  List<KeyAgent> get customAgents => agentKeys.keys.where((agent) => agent.isCustom).toList()
    ..sort((a, b) => a.name.toLowerCase().compareTo(b.name.toLowerCase()));

  McpApiKey? keyFor(KeyAgent agent) => agentKeys[agent];

  AgentConnections _copy({
    List<String>? chatGptGrantIds,
    Set<String>? chatGptMissingScopes,
    List<String>? claudeGrantIds,
    List<String>? museGrantIds,
    Map<KeyAgent, McpApiKey>? agentKeys,
    List<McpApiKey>? keys,
  }) =>
      AgentConnections(
        chatGptGrantIds: chatGptGrantIds ?? this.chatGptGrantIds,
        chatGptMissingScopes: chatGptMissingScopes ?? this.chatGptMissingScopes,
        claudeGrantIds: claudeGrantIds ?? this.claudeGrantIds,
        museGrantIds: museGrantIds ?? this.museGrantIds,
        agentKeys: agentKeys ?? this.agentKeys,
        keys: keys ?? this.keys,
        leadAgentKeyId: leadAgentKeyId,
      );

  AgentConnections withoutChatGpt() => _copy(chatGptGrantIds: const [], chatGptMissingScopes: const {});

  AgentConnections withoutClaude() => _copy(claudeGrantIds: const []);

  AgentConnections withoutMuse() => _copy(museGrantIds: const []);

  AgentConnections withoutAgentKey(KeyAgent agent) => _copy(
        agentKeys: {...agentKeys}..remove(agent),
        keys: [
          for (final key in keys)
            if (KeyAgent.forKey(key) != agent) key,
        ],
      );

  /// The same connections with the pendant button pointed at [keyId], or at Omi when null.
  AgentConnections withLeadAgent(String? keyId) => AgentConnections(
        chatGptGrantIds: chatGptGrantIds,
        chatGptMissingScopes: chatGptMissingScopes,
        claudeGrantIds: claudeGrantIds,
        museGrantIds: museGrantIds,
        agentKeys: agentKeys,
        keys: keys,
        leadAgentKeyId: keyId,
      );

  /// [includeManualVoiceKeys] also lists keys made outside this screen that set up pendant voice or
  /// lead, so an agent that configured its own key can be chosen. Other such keys stay hidden, and so
  /// does a Muse key left over from before Muse signed in. TestFlight only, like pendant voice.
  static AgentConnections from({
    required List<Map<String, dynamic>> grants,
    required List<McpApiKey> keys,
    ConnectorAccess? chatGptAccess,
    ConnectorAccess? claudeAccess,
    ConnectorAccess? museAccess,
    String? leadAgentKeyId,
    bool includeManualVoiceKeys = false,
  }) {
    final clientIds = chatGptAccess?.clientIds ?? chatGptClientIds;
    final claudeIds = claudeAccess?.clientIds ?? claudeClientIds;
    final museIds = museAccess?.clientIds ?? museClientIds;
    final requiredScopes = chatGptAccess?.requiredScopes ?? chatGptRequiredScopes;
    final live = [
      for (final grant in grants)
        if (grant['client_id'] is String && isLiveGrant(grant) && grant['id'] is String) grant,
    ];
    final chatGptLive = [
      for (final grant in live)
        if (clientIds.contains(grant['client_id'])) grant,
    ];
    final scopes = <String>{
      for (final grant in chatGptLive)
        if (grant['scopes'] is List) ...(grant['scopes'] as List).whereType<String>(),
    };
    final museGrants = [
      for (final grant in live)
        if (museIds.contains(grant['client_id'])) grant['id'] as String,
    ];
    final byAgent = <KeyAgent, List<McpApiKey>>{};
    for (final key in keys) {
      // Muse signs in now. A key left over from before that would show as a second Muse, so it is
      // hidden unless it does something the sign-in cannot: take pendant voice.
      if (includeManualVoiceKeys &&
          museGrants.isNotEmpty &&
          KeyAgent.forKey(key).name.toLowerCase() == museBrandName.toLowerCase() &&
          !isVoiceReady(key) &&
          key.id != leadAgentKeyId) {
        continue;
      }
      final showManual = includeManualVoiceKeys && (key.voiceInbox != null || key.id == leadAgentKeyId);
      final agent = KeyAgent.fromKeyName(key.name) ?? (showManual ? KeyAgent.manual(key) : null);
      if (agent != null) byAgent.putIfAbsent(agent, () => []).add(key);
    }
    return AgentConnections(
      chatGptGrantIds: [for (final grant in chatGptLive) grant['id'] as String],
      agentKeys: {for (final entry in byAgent.entries) entry.key: currentAgentKey(entry.value)},
      chatGptMissingScopes: scopes.isEmpty ? const {} : requiredScopes.difference(scopes),
      claudeGrantIds: [
        for (final grant in live)
          if (isClaudeClientId(grant['client_id'] as String, ids: claudeIds)) grant['id'] as String,
      ],
      museGrantIds: museGrants,
      keys: keys,
      leadAgentKeyId: leadAgentKeyId,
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
    Future<String?> Function()? loadLeadAgent,
    Future<String?> Function(String? keyId)? saveLeadAgent,
    Future<LeadAgentTestResult> Function()? testLeadAgent,
    AppChannel Function() channel = currentAppChannel,
    String? apiBase,
  })  : _loadGrants = loadGrants ?? McpApi.getOauthGrants,
        _revokeGrant = revokeGrant ?? McpApi.revokeOauthGrant,
        _loadKeys = loadKeys ?? McpApi.getMcpApiKeys,
        _createKey = createKey ?? McpApi.createMcpApiKey,
        _deleteKey = deleteKey ?? McpApi.deleteMcpApiKey,
        _share = share ?? ((secret) => createZkrShare(secret, name: 'omi-mcp-key.txt')),
        _loadLeadAgent = loadLeadAgent ?? McpApi.getLeadAgentKeyId,
        _saveLeadAgent = saveLeadAgent ?? McpApi.setLeadAgentKeyId,
        _testLeadAgent = testLeadAgent ?? McpApi.testLeadAgent,
        _channel = channel,
        _apiBase = apiBase;

  final Future<McpOauthGrants> Function() _loadGrants;
  final Future<void> Function(String grantId) _revokeGrant;
  final Future<List<McpApiKey>> Function() _loadKeys;
  final Future<McpApiKeyCreated> Function(String name) _createKey;
  final Future<void> Function(String keyId) _deleteKey;
  final Future<ZkrShare> Function(String secret) _share;
  final Future<String?> Function() _loadLeadAgent;
  final Future<String?> Function(String? keyId) _saveLeadAgent;
  final Future<LeadAgentTestResult> Function() _testLeadAgent;
  final AppChannel Function() _channel;
  final String? _apiBase;

  /// Pendant voice for agents is on TestFlight only; the App Store build shows none of it.
  bool get leadAgentEnabled => _channel() == AppChannel.beta;

  /// Loads what is connected. Keys an agent has replaced by using a newer one
  /// ([supersededAgentKeys]) are revoked on the way, best effort: the list already describes each
  /// agent by its newest used key, and the next load retries a delete that failed.
  Future<AgentConnections> load() async {
    final uid = leadAgentEnabled ? SharedPreferencesUtil().uid : '';
    final results = await Future.wait([_loadGrants(), _loadKeys(), _readLeadAgent()]);
    final grants = results[0] as McpOauthGrants;
    final keys = results[1] as List<McpApiKey>;
    final lead = results[2] as ({bool known, String? keyId});
    var leadKeyId = keys.any((key) => key.id == lead.keyId) ? lead.keyId : null;
    var superseded = supersededAgentKeys(keys);
    final replacedLead = superseded.where((key) => key.id == leadKeyId).firstOrNull;
    if (replacedLead != null) {
      // The Lead Agent moved to a newer key: it stays the Lead Agent. Until that is saved, its old
      // key stays too, and the next load tries again.
      final agent = KeyAgent.fromKeyName(replacedLead.name);
      final current = currentAgentKey([
        for (final key in keys)
          if (KeyAgent.fromKeyName(key.name) == agent) key,
      ]);
      try {
        leadKeyId = await _saveLeadAgent(current.id);
      } catch (e) {
        Logger.debug('Moving the Lead Agent to its new key failed: $e');
        superseded = [
          for (final key in superseded)
            if (key.id != replacedLead.id) key,
        ];
      }
    }
    if (lead.known) {
      LeadAgentState.instance.record(leadKeyId, uid: uid);
    } else if (leadAgentEnabled) {
      // Never revoke what was last known to be the Lead Agent's key without moving it first.
      final lastKnown = LeadAgentState.instance.keyIdFor(uid);
      superseded = [
        for (final key in superseded)
          if (key.id != lastKnown) key,
      ];
      // The pendant still follows this answer, so the screen must not say Omi has the button.
      leadKeyId = keys.any((key) => key.id == lastKnown) ? lastKnown : null;
    }
    if (superseded.isNotEmpty) {
      await Future.wait(superseded.map((key) => _deleteKey(key.id).catchError((Object e) {
            Logger.debug('Revoking a replaced agent key failed: $e');
          })));
    }
    final gone = {for (final key in superseded) key.id};
    return AgentConnections.from(
      grants: grants.grants,
      chatGptAccess: grants.chatGptAccess,
      claudeAccess: grants.claudeAccess,
      museAccess: grants.museAccess,
      keys: [
        for (final key in keys)
          if (!gone.contains(key.id)) key
      ],
      leadAgentKeyId: leadKeyId,
      includeManualVoiceKeys: leadAgentEnabled,
    );
  }

  /// The server's Lead Agent. Unknown (App Store build, or the request failed) leaves the phone's
  /// last answer alone and never costs the list of connections.
  Future<({bool known, String? keyId})> _readLeadAgent() async {
    if (!leadAgentEnabled) return (known: false, keyId: null);
    try {
      return (known: true, keyId: await _loadLeadAgent());
    } catch (e) {
      Logger.debug('Loading the Lead Agent failed: $e');
      return (known: false, keyId: null);
    }
  }

  /// Sends pendant voice questions to the agent holding [keyId]; null gives them back to Omi.
  Future<void> setLeadAgent(String? keyId) async {
    if (!leadAgentEnabled) return;
    final uid = SharedPreferencesUtil().uid;
    LeadAgentState.instance.record(await _saveLeadAgent(keyId), uid: uid);
  }

  /// Sends one test to the saved Lead Agent. Throws [LeadAgentTestException] when Omi could not run it.
  Future<LeadAgentTestResult> testLeadAgent() => _testLeadAgent();

  /// For an agent that already has a key but has not set up voice. [keyPrefix] names that key, so an
  /// agent holding several sets up the one the person is choosing.
  String voiceSetupPrompt(KeyAgent agent, {String? keyPrefix}) =>
      buildVoiceControlAddonPrompt(mcpServerUrl, agentName: agent.name, keyPrefix: keyPrefix);

  /// Whether anything at all reaches Omi over MCP: a live OAuth grant from any app, or any MCP key
  /// (including keys made on the web or desktop). Throws when either list cannot load, so a caller
  /// never mistakes "offline" for "nothing connected".
  Future<bool> hasAnyConnection() async {
    final results = await Future.wait([_loadGrants(), _loadKeys()]);
    final grants = (results[0] as McpOauthGrants).grants;
    final keys = results[1] as List<McpApiKey>;
    return keys.isNotEmpty || grants.any(isLiveGrant);
  }

  Future<void> disconnectChatGpt(AgentConnections connections) =>
      Future.wait(connections.chatGptGrantIds.map(_revokeGrant));

  Future<void> disconnectClaude(AgentConnections connections) =>
      Future.wait(connections.claudeGrantIds.map(_revokeGrant));

  Future<void> disconnectMuse(AgentConnections connections) => Future.wait(connections.museGrantIds.map(_revokeGrant));

  /// The hosted MCP server URL a custom connector (Claude, Muse) is pointed at.
  String get mcpServerUrl => hostedMcpUrl(_base);

  bool _includesVoice(KeyAgent agent) => leadAgentEnabled && agent.supportsLeadAgent;

  /// The prompt [agent] receives, with a placeholder where the one-time link goes. Shown before
  /// any key exists, so opening the sheet never creates one.
  String previewPrompt(KeyAgent agent) => buildMcpKeyPrompt(_base, '<one-time secure link — made when you copy>',
      includeVoiceControl: _includesVoice(agent));

  /// Creates a key named for [agent], seals it in a one-time link, and returns the prompt that
  /// carries the link. If the link cannot be made, the new key is deleted again. Older keys stay:
  /// [load] retires them once the agent has used the new one.
  Future<PreparedAgentPrompt> preparePrompt(KeyAgent agent) async {
    final created = await _createKey(agent.keyName);
    try {
      final share = await _share(created.key);
      return PreparedAgentPrompt(
        prompt: buildMcpKeyPrompt(_base, share.agentLink, includeVoiceControl: _includesVoice(agent)),
        keyId: created.id,
      );
    } catch (_) {
      await _deleteKey(created.id).catchError((_) {});
      rethrow;
    }
  }

  /// Creates a key named for [agent] and returns its secret, for an agent that keeps secrets only
  /// in a vault the person fills in by hand and cannot open a zkr link. Like [preparePrompt], older
  /// keys stay until the agent uses this one.
  Future<McpApiKeyCreated> createRawKey(KeyAgent agent) => _createKey(agent.keyName);

  String get _base => _apiBase ?? Env.apiBaseUrl ?? 'https://api.omi.me/';

  Future<void> revokeKey(String keyId) => _deleteKey(keyId);

  /// Revokes every key [agent] holds, not only the one on screen: an unused newer link, or an older
  /// key not yet retired, works too. Reloads the list first, so a stale screen cannot miss one, and
  /// throws if any delete fails so the agent is never shown gone while a key works.
  ///
  /// If the list itself cannot load, the shown key is still revoked and the call throws, so the
  /// sheet says it failed and a retry (with a working list) sweeps the rest.
  Future<void> revokeAgent(KeyAgent agent, {required String shownKeyId}) async {
    if (agent.isManual) return _deleteKey(shownKeyId);
    final List<McpApiKey> listed;
    try {
      listed = await _loadKeys();
    } catch (_) {
      await _deleteKey(shownKeyId);
      rethrow;
    }
    final ids = [
      for (final key in listed)
        if (KeyAgent.fromKeyName(key.name) == agent) key.id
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
