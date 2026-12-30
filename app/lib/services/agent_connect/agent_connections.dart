import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/backend/schema/connector_access.dart';
import 'package:omi/backend/schema/lead_agent.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/agent_connect/agent_prompts.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/services/agent_connect/zkr_share.dart';
import 'package:omi/services/auth/signed_in_account.dart';
import 'package:omi/utils/logger.dart';

/// Product name; never translated.
const chatGptBrandName = 'ChatGPT';

/// The approved ChatGPT directory listing: the one-tap ChatGPT path (same link as the macOS app's
/// `MemoryExportDestination.chatGPTDirectoryInstallURL`).
final chatGptDirectoryUrl =
    Uri.parse('https://chatgpt.com/plugins/plugin_asdk_app_6a1490df4c588191b9339ae21978c873?q=omi');

/// OpenAI Dots inside ChatGPT, where the person pastes Omi's subscribe message into their Dot instead of opening a
/// blank Work chat.
final chatGptDotsUrl = Uri.parse('https://chatgpt.com/dots');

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

/// Anything a person connects as an agent: one that Omi calls ([HostedAgent]) or one with a key of its
/// own ([KeyAgent]).
sealed class ConnectableAgent {
  /// What the person sees; never translated.
  String get displayName;

  /// The agent's name in analytics.
  String get label;
}

/// How far an agent is connected.
enum AgentLink {
  none,

  /// It was given a key and has not used it.
  waiting,

  /// Connected, without some of the access the screens rely on.
  needsReconnect,
  connected,
}

/// Agents that take the pendant button without a key, because Omi calls them: ChatGPT in a chat that
/// subscribed to the button, Claude through a routine. Where a key agent has its key's id, the server
/// calls these `agent:<label>` (`button_agent_id` in `backend/config/mcp_agents.py`).
enum HostedAgent implements ConnectableAgent {
  chatGpt('chatgpt', chatGptBrandName, 'chatgpt.com'),
  claude('claude', claudeBrandName, 'claude.ai');

  const HostedAgent(this.label, this.displayName, this.host);

  @override
  final String label;

  @override
  final String displayName;

  /// The only site its setup may open.
  final String host;

  String get id => 'agent:$label';

  /// Where the person reads its answers. Claude answers the button in a session of its own, listed under Code.
  Uri get answersUrl => Uri.https(host, this == claude ? '/code' : '/');

  /// [link] when it is a plain https page of [host]; throws a [FormatException] for anything else.
  Uri setupPage(String link) {
    final page = Uri.tryParse(link);
    if (page == null || !page.isScheme('https') || page.host != host || page.port != 443 || page.userInfo.isNotEmpty) {
      throw const FormatException('Unexpected setup link');
    }
    return page;
  }

  static HostedAgent? byId(String? id) => values.where((agent) => agent.id == id).firstOrNull;
}

/// An agent that lives inside a hosted one and reaches Omi through that app's connection.
enum GuestAgent {
  dot('Dot', HostedAgent.chatGpt),
  duet('Duet', HostedAgent.claude);

  const GuestAgent(this.displayName, this.host);

  /// Product name; never translated.
  final String displayName;
  final HostedAgent host;
}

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
/// The backend maps the same names to analytics labels in `backend/config/mcp_agents.py`; a name added here
/// must be added there.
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
class KeyAgent implements ConnectableAgent {
  const KeyAgent._(this.name, this.listed, {this.manualKeyId});

  KeyAgent.listed(ComputerAgent agent) : this._(agent.brandName, agent);

  /// Muse reads Omi through its sign-in. Its script that waits for the button cannot use that sign-in,
  /// so the button has a key of its own.
  static const muse = KeyAgent._(museBrandName, null);

  /// The agent a person typed; the name of Muse or a listed agent becomes that agent.
  factory KeyAgent.named(String name) {
    final trimmed = name.trim();
    if (trimmed.toLowerCase() == museBrandName.toLowerCase()) return muse;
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

  final String name;

  @override
  String get displayName => name;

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

  /// The listed agent's, `muse`, or `custom`. The name a person typed never leaves the
  /// device; the backend labels well-known names (Codex, Cursor, ...) from the key name itself.
  @override
  String get label => listed?.label ?? (this == muse ? 'muse' : 'custom');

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
    this.leadAgentId,
    this.readyHosted = const {},
  });

  final List<String> chatGptGrantIds;

  /// Who pendant voice questions go to: the id of a key, or of a [HostedAgent]. Null when Omi answers them.
  final String? leadAgentId;

  /// Hosted agents that can take the button now.
  final Set<HostedAgent> readyHosted;

  /// Every MCP key on the account, wherever it was made.
  final List<McpApiKey> keys;

  /// The key [leadAgentId] names, voice-ready or not. Null for a hosted agent.
  McpApiKey? get leadAgentKey => keys.where((key) => key.id == leadAgentId).firstOrNull;

  /// The agent that holds [leadAgentKey].
  KeyAgent? get leadAgent => switch (leadAgentKey) { final key? => KeyAgent.forKey(key), null => null };

  /// What the person calls the agent that has the button, or null when Omi has it.
  String? get leadAgentName => HostedAgent.byId(leadAgentId)?.displayName ?? leadAgent?.name;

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

  /// The key Muse takes the button with, whether or not it has used it.
  McpApiKey? get museKey => agentKeys[KeyAgent.muse];

  bool get museConnected => museGrantIds.isNotEmpty || museKey?.lastUsedAt != null;

  /// ChatGPT is connected but was approved without access the screens rely on; connecting again
  /// asks for it.
  bool get chatGptNeedsReconnect => chatGptConnected && chatGptMissingScopes.isNotEmpty;

  /// Agents the person named themselves, and keys made elsewhere that take voice, alphabetically. Muse has its
  /// own row, whichever way it connected.
  List<KeyAgent> get customAgents => agentKeys.keys.where((agent) => agent.isCustom && agent != KeyAgent.muse).toList()
    ..sort((a, b) => a.name.toLowerCase().compareTo(b.name.toLowerCase()));

  /// The key [agent] is reached with: the one that has the button if it holds that one, else its row's key.
  McpApiKey? keyFor(KeyAgent agent) => leadAgent == agent ? leadAgentKey : agentKeys[agent];

  AgentLink linkOf(ConnectableAgent agent) => switch (agent) {
        HostedAgent.chatGpt when chatGptNeedsReconnect => AgentLink.needsReconnect,
        HostedAgent.chatGpt => chatGptConnected ? AgentLink.connected : AgentLink.none,
        HostedAgent.claude => claudeConnected || readyHosted.contains(agent) ? AgentLink.connected : AgentLink.none,
        KeyAgent() when agent == KeyAgent.muse && museConnected => AgentLink.connected,
        KeyAgent() => switch (keyFor(agent)) {
            null => AgentLink.none,
            McpApiKey(lastUsedAt: null) => AgentLink.waiting,
            _ => AgentLink.connected,
          },
      };

  /// Every agent with something connected or on its way, in the order the screens show them.
  List<ConnectableAgent> get linkedAgents => [
        for (final agent in <ConnectableAgent>[
          ...HostedAgent.values,
          KeyAgent.muse,
          ...ComputerAgent.values.map(KeyAgent.listed),
          ...customAgents,
        ])
          if (linkOf(agent) != AgentLink.none) agent,
      ];

  /// What the server calls [agent] when it has the pendant button. Null for an agent without a key.
  String? buttonIdOf(ConnectableAgent agent) => switch (agent) {
        HostedAgent(:final id) => id,
        KeyAgent() => keyFor(agent)?.id,
      };

  /// Whether [agent] can take the pendant button now.
  bool takesButton(ConnectableAgent agent) => switch (agent) {
        HostedAgent() => readyHosted.contains(agent),
        KeyAgent() => switch (keyFor(agent)) { final key? => isVoiceReady(key), null => false },
      };

  /// Whether the pendant button is set to [agent].
  bool hasButton(ConnectableAgent agent) => leadAgentId != null && leadAgentId == buttonIdOf(agent);

  AgentConnections _copy({
    List<String>? chatGptGrantIds,
    Set<String>? chatGptMissingScopes,
    List<String>? claudeGrantIds,
    List<String>? museGrantIds,
    Map<KeyAgent, McpApiKey>? agentKeys,
    List<McpApiKey>? keys,
    Set<HostedAgent>? readyHosted,
  }) =>
      AgentConnections(
        chatGptGrantIds: chatGptGrantIds ?? this.chatGptGrantIds,
        chatGptMissingScopes: chatGptMissingScopes ?? this.chatGptMissingScopes,
        claudeGrantIds: claudeGrantIds ?? this.claudeGrantIds,
        museGrantIds: museGrantIds ?? this.museGrantIds,
        agentKeys: agentKeys ?? this.agentKeys,
        keys: keys ?? this.keys,
        leadAgentId: leadAgentId,
        readyHosted: readyHosted ?? this.readyHosted,
      );

  /// The same connections once [agent] is disconnected.
  AgentConnections without(ConnectableAgent agent) => switch (agent) {
        HostedAgent.chatGpt =>
          _copy(chatGptGrantIds: const [], chatGptMissingScopes: const {})._withoutHosted(HostedAgent.chatGpt),
        HostedAgent.claude => _copy(claudeGrantIds: const [])._withoutHosted(HostedAgent.claude),
        KeyAgent() => (agent == KeyAgent.muse ? _copy(museGrantIds: const []) : this)._withoutKeys(agent),
      };

  AgentConnections _withoutHosted(HostedAgent agent) {
    final rest = _copy(readyHosted: {...readyHosted}..remove(agent));
    return leadAgentId == agent.id ? rest.withLeadAgent(null) : rest;
  }

  AgentConnections _withoutKeys(KeyAgent agent) {
    final rest = _copy(
      agentKeys: {...agentKeys}..remove(agent),
      keys: [
        for (final key in keys)
          if (KeyAgent.forKey(key) != agent) key,
      ],
    );
    return leadAgent == agent ? rest.withLeadAgent(null) : rest;
  }

  /// The same connections with the pendant button pointed at [id], or at Omi when null.
  AgentConnections withLeadAgent(String? id) => AgentConnections(
        chatGptGrantIds: chatGptGrantIds,
        chatGptMissingScopes: chatGptMissingScopes,
        claudeGrantIds: claudeGrantIds,
        museGrantIds: museGrantIds,
        agentKeys: agentKeys,
        keys: keys,
        leadAgentId: id,
        readyHosted: readyHosted,
      );

  /// Keys made outside these screens are listed only when they set up pendant voice or have the button, so an
  /// agent that configured its own key can be chosen.
  static AgentConnections from({
    required List<Map<String, dynamic>> grants,
    required List<McpApiKey> keys,
    ConnectorAccess? chatGptAccess,
    ConnectorAccess? claudeAccess,
    ConnectorAccess? museAccess,
    String? leadAgentId,
    Set<HostedAgent> readyHosted = const {},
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
    final byAgent = <KeyAgent, List<McpApiKey>>{};
    for (final key in keys) {
      final showManual = key.voiceInbox != null || key.id == leadAgentId;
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
      museGrantIds: [
        for (final grant in live)
          if (museIds.contains(grant['client_id'])) grant['id'] as String,
      ],
      keys: keys,
      leadAgentId: leadAgentId,
      readyHosted: readyHosted,
    );
  }
}

/// What the person sends to a hosted agent so that it answers the button, and where: [page] for a browser,
/// [appPage] for the agent's own app.
typedef HostedAgentSetup = ({String message, Uri page, Uri? appPage});

/// How long a key minted for a one-time zkr link stays claimable before expiring unused:
/// the 1-hour zkr link TTL plus a 1-hour grace window for the agent to finish setup and
/// make its first authenticated call. Raw keys ("Copy Key Instead") omit this TTL.
const linkKeyUnclaimedTtlSeconds = zkrShareTtlSeconds * 2;

/// The calls the agent screens in Integrations make. Fields are seams for tests.
class AgentConnectService {
  AgentConnectService({
    Future<McpOauthGrants> Function()? loadGrants,
    Future<void> Function(String grantId)? revokeGrant,
    Future<List<McpApiKey>> Function()? loadKeys,
    Future<McpApiKeyCreated> Function(String name, {int? unclaimedTtlSeconds})? createKey,
    Future<void> Function(String keyId)? deleteKey,
    Future<ZkrShare> Function(String secret)? share,
    Future<LeadAgentStatus> Function()? loadLeadAgent,
    Future<LeadAgentStatus> Function(String? id)? saveLeadAgent,
    Future<LeadAgentTestResult> Function()? testLeadAgent,
    Future<ButtonAgentSetup> Function(String agent)? buttonSetup,
    Future<LeadAgentStatus> Function(String pasted)? connectClaudeRoutine,
    Future<LeadAgentStatus> Function(String agent)? disconnectButton,
    String? apiBase,
  })  : _loadGrants = loadGrants ?? McpApi.getOauthGrants,
        _revokeGrant = revokeGrant ?? McpApi.revokeOauthGrant,
        _loadKeys = loadKeys ?? McpApi.getMcpApiKeys,
        _createKey = createKey ?? McpApi.createMcpApiKey,
        _deleteKey = deleteKey ?? McpApi.deleteMcpApiKey,
        _share = share ?? ((secret) => createZkrShare(secret, name: 'omi-mcp-key.txt')),
        _loadLeadAgent = loadLeadAgent ?? McpApi.getLeadAgent,
        _saveLeadAgent = saveLeadAgent ?? McpApi.setLeadAgent,
        _testLeadAgent = testLeadAgent ?? McpApi.testLeadAgent,
        _buttonSetup = buttonSetup ?? McpApi.getButtonAgentSetup,
        _connectClaudeRoutine = connectClaudeRoutine ?? McpApi.connectClaudeRoutine,
        _disconnectButton = disconnectButton ?? McpApi.disconnectButtonAgent,
        _apiBase = apiBase;

  final Future<McpOauthGrants> Function() _loadGrants;
  final Future<void> Function(String grantId) _revokeGrant;
  final Future<List<McpApiKey>> Function() _loadKeys;
  final Future<McpApiKeyCreated> Function(String name, {int? unclaimedTtlSeconds}) _createKey;
  final Future<void> Function(String keyId) _deleteKey;
  final Future<ZkrShare> Function(String secret) _share;
  final Future<LeadAgentStatus> Function() _loadLeadAgent;
  final Future<LeadAgentStatus> Function(String? id) _saveLeadAgent;
  final Future<LeadAgentTestResult> Function() _testLeadAgent;
  final Future<ButtonAgentSetup> Function(String agent) _buttonSetup;
  final Future<LeadAgentStatus> Function(String pasted) _connectClaudeRoutine;
  final Future<LeadAgentStatus> Function(String agent) _disconnectButton;
  final String? _apiBase;

  /// Loads what is connected. Keys an agent has replaced by using a newer one
  /// ([supersededAgentKeys]) are revoked on the way, best effort: the list already describes each
  /// agent by its newest used key, and the next load retries a delete that failed.
  ///
  /// Throws [AccountChangedException] when another account signs in meanwhile.
  Future<AgentConnections> load() async {
    final account = SignedInAccount();
    final results = await Future.wait([_loadGrants(), _loadKeys(), _readLeadAgent()]);
    account.ensureCurrent();
    final grants = results[0] as McpOauthGrants;
    final keys = results[1] as List<McpApiKey>;
    final status = results[2] as LeadAgentStatus?;
    bool exists(String? id) => HostedAgent.byId(id) != null || keys.any((key) => key.id == id);
    var leadId = exists(status?.leadAgentKeyId) ? status!.leadAgentKeyId : null;
    var superseded = supersededAgentKeys(keys);
    final replacedLead = superseded.where((key) => key.id == leadId).firstOrNull;
    if (replacedLead != null) {
      // The Lead Agent moved to a newer key: it stays the Lead Agent. Until that is saved, its old
      // key stays too, and the next load tries again.
      final agent = KeyAgent.fromKeyName(replacedLead.name);
      final current = currentAgentKey([
        for (final key in keys)
          if (KeyAgent.fromKeyName(key.name) == agent) key,
      ]);
      try {
        leadId = (await _saveLeadAgent(current.id)).leadAgentKeyId;
      } catch (e) {
        Logger.debug('Moving the Lead Agent to its new key failed: $e');
        superseded = [
          for (final key in superseded)
            if (key.id != replacedLead.id) key,
        ];
      }
      account.ensureCurrent();
    }
    var readyHosted = {
      for (final agent in HostedAgent.values)
        if (status?.hostedAgents.any((hosted) => hosted.id == agent.id && hosted.ready) ?? false) agent,
    };
    if (status != null) {
      LeadAgentState.instance.record(leadId, uid: account.uid);
    } else {
      // Never revoke what was last known to be the Lead Agent's key without moving it first.
      final lastKnown = LeadAgentState.instance.keyIdFor(account.uid);
      superseded = [
        for (final key in superseded)
          if (key.id != lastKnown) key,
      ];
      // The pendant still follows this answer, so the screen must not say Omi has the button.
      leadId = exists(lastKnown) ? lastKnown : null;
      readyHosted = {if (HostedAgent.byId(leadId) case final agent?) agent};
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
      leadAgentId: leadId,
      readyHosted: readyHosted,
    );
  }

  /// Who has the button. Null when the request failed, which leaves the phone's last answer alone and
  /// never costs the list of connections.
  Future<LeadAgentStatus?> _readLeadAgent() async {
    try {
      return await _loadLeadAgent();
    } catch (e) {
      Logger.debug('Loading the Lead Agent failed: $e');
      return null;
    }
  }

  /// Sends pendant voice questions to the agent [id] names; null gives them back to Omi.
  Future<void> setLeadAgent(String? id) => _record(() => _saveLeadAgent(id));

  /// The words that make a hosted agent answer the button, and the page to send them from. Throws when a link
  /// of the server's leads anywhere else than to [agent]'s own site.
  Future<HostedAgentSetup> buttonSetup(HostedAgent agent) async {
    final setup = await _buttonSetup(agent.label);
    final appUrl = setup.appUrl;
    return (
      message: setup.message,
      page: agent.setupPage(setup.url),
      appPage: appUrl == null ? null : agent.setupPage(appUrl),
    );
  }

  /// Saves the person's Claude routine: its token and its id. Throws [ButtonAgentException].
  Future<void> connectClaudeRoutine(String pasted) => _record(() => _connectClaudeRoutine(pasted));

  /// Keeps the server's answer to [ask] for the next pendant tap. Throws when the account that asked is gone.
  Future<void> _record(Future<LeadAgentStatus> Function() ask) async {
    final account = SignedInAccount();
    final status = await ask();
    account.ensureCurrent();
    LeadAgentState.instance.record(status.leadAgentKeyId, uid: account.uid);
  }

  /// Sends one test to the saved Lead Agent. Throws [LeadAgentTestException] when Omi could not run it.
  Future<LeadAgentTestResult> testLeadAgent() => _testLeadAgent();

  /// For an agent that already has a key but has not set up voice. [keyPrefix] names that key, so an
  /// agent holding several sets up the one the person is choosing.
  String voiceSetupPrompt(KeyAgent agent, {String? keyPrefix}) =>
      buildVoiceControlAddonPrompt(mcpServerUrl, agentName: agent.name, keyPrefix: keyPrefix);

  /// Whether anything at all reaches Omi over MCP: a live OAuth grant from any app, or an MCP key that was
  /// used (including keys made on the web or desktop). A key nobody used is a setup that stopped halfway.
  /// Throws when either list cannot load, so a caller never mistakes "offline" for "nothing connected".
  Future<bool> hasAnyConnection() async {
    final results = await Future.wait([_loadGrants(), _loadKeys()]);
    final grants = (results[0] as McpOauthGrants).grants;
    final keys = results[1] as List<McpApiKey>;
    return keys.any((key) => key.lastUsedAt != null) || grants.any(isLiveGrant);
  }

  /// Takes back everything [agent] was given: what it can read, its keys, and the pendant button. The
  /// button goes first, so a retry after a failure still finds what is left to revoke.
  Future<void> disconnect(ConnectableAgent agent, AgentConnections connections) async {
    final account = SignedInAccount();
    switch (agent) {
      case HostedAgent():
        if (connections.readyHosted.contains(agent)) await _record(() => _disconnectButton(agent.label));
        final grants = switch (agent) {
          HostedAgent.chatGpt => connections.chatGptGrantIds,
          HostedAgent.claude => connections.claudeGrantIds,
        };
        await Future.wait(grants.map(_revokeGrant));
      case KeyAgent():
        if (agent == KeyAgent.muse) await Future.wait(connections.museGrantIds.map(_revokeGrant));
        account.ensureCurrent();
        if (connections.keyFor(agent) case final key?) await revokeAgent(agent, shownKeyId: key.id);
    }
  }

  /// The hosted MCP server URL a custom connector (Claude, Muse) is pointed at.
  String get mcpServerUrl => hostedMcpUrl(_base);

  /// What [agent] is told, with its key behind [agentLink]. [signedIn] is for Muse, which reads Omi through
  /// a sign-in and may have done that already.
  String _prompt(KeyAgent agent, String agentLink, {required bool signedIn}) => agent == KeyAgent.muse
      ? buildMusePrompt(mcpServerUrl, agentLink, clientId: museClientId, signedIn: signedIn)
      : buildMcpKeyPrompt(_base, agentLink, includeVoiceControl: agent.supportsLeadAgent);

  /// The prompt [agent] receives, with a placeholder where the one-time link goes. Shown before
  /// any key exists, so opening the sheet never creates one.
  String previewPrompt(KeyAgent agent, {bool signedIn = false}) =>
      _prompt(agent, '<one-time secure link — made when you copy>', signedIn: signedIn);

  /// Creates a key named for [agent] with an unclaimed TTL matching the one-time link plus
  /// setup grace, seals it in a one-time link, and returns the prompt that carries the link.
  /// If the link cannot be made, the new key is deleted again. Older keys stay until the
  /// agent uses the new one (retired on first use by the backend, with [load] as fallback).
  Future<PreparedAgentPrompt> preparePrompt(KeyAgent agent, {bool signedIn = false}) async {
    final created = await _createKey(agent.keyName, unclaimedTtlSeconds: linkKeyUnclaimedTtlSeconds);
    try {
      final share = await _share(created.key);
      return PreparedAgentPrompt(
        prompt: _prompt(agent, share.agentLink, signedIn: signedIn),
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
  ///
  /// The list belongs to whoever is signed in by then, so nothing is revoked once that is another account.
  Future<void> revokeAgent(KeyAgent agent, {required String shownKeyId}) async {
    if (agent.isManual) return _deleteKey(shownKeyId);
    final account = SignedInAccount();
    final List<McpApiKey> listed;
    try {
      listed = await _loadKeys();
    } catch (_) {
      account.ensureCurrent();
      await _deleteKey(shownKeyId);
      rethrow;
    }
    account.ensureCurrent();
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
