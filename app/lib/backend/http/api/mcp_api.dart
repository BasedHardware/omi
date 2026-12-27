import 'dart:convert';

import 'package:http/http.dart' as http;

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/backend/schema/connector_access.dart';
import 'package:omi/backend/schema/lead_agent.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/env/env.dart';

/// What a test sent to the Lead Agent came to. [error] is a code (`not_listening`, `HTTP 500`, an
/// exception name), never text to show as it is.
class LeadAgentTestResult {
  const LeadAgentTestResult({required this.ok, this.mode, this.error, this.latencyMs, this.agentName = ''});

  factory LeadAgentTestResult.fromJson(Map<String, dynamic> json) => LeadAgentTestResult(
        ok: json['ok'] == true,
        mode: json['mode'] as String?,
        error: json['error'] as String?,
        latencyMs: (json['latency_ms'] as num?)?.toInt(),
        agentName: json['agent_name'] as String? ?? '',
      );

  final bool ok;

  /// `McpVoiceInbox.webhook` or `McpVoiceInbox.longPoll`; null when voice is not set up.
  final String? mode;
  final String? error;

  /// For a webhook, how long the agent took to answer. For long poll only how long Omi took to
  /// queue the test, so it is not a round trip.
  final int? latencyMs;
  final String agentName;
}

/// Omi itself did not run the test. [statusCode] is its answer, null when there was none.
class LeadAgentTestException implements Exception {
  const LeadAgentTestException(this.statusCode);

  final int? statusCode;

  @override
  String toString() => 'LeadAgentTestException($statusCode)';
}

/// Omi did not save what the person pasted from Claude. [reason] is the server's code
/// (`routine_token_missing`, `routine_id_missing`, `routine_rejected`, `claude_unavailable`), or null.
class ButtonAgentException implements Exception {
  const ButtonAgentException(this.reason);

  final String? reason;

  @override
  String toString() => 'ButtonAgentException($reason)';
}

class McpApi {
  static String get _baseUrl => '${Env.apiBaseUrl}v1/mcp';

  /// Offline fallback for older/unavailable scope-contract endpoints.
  static const List<String> readOnlyScopes = [
    'memories.read',
    'conversations.read',
    'action_items.read',
    'goals.read',
  ];

  static Future<List<McpApiKey>> getMcpApiKeys() async {
    final response = await makeApiCall(url: '$_baseUrl/keys', headers: {}, body: '{}', method: 'GET');

    if (response != null && response.statusCode == 200) {
      final List<dynamic> body = jsonDecode(response.body);
      return body.map((dynamic item) => McpApiKey.fromJson(item as Map<String, dynamic>)).toList();
    } else {
      throw Exception('Failed to load API keys: ${response?.body}');
    }
  }

  static Future<McpApiKeyCreated> createMcpApiKey(
    String name, {
    List<String>? scopes,
  }) async {
    final response = await makeApiCall(
      url: '$_baseUrl/keys',
      headers: {},
      body: jsonEncode({'name': name, 'scopes': scopes ?? await _defaultKeyScopes()}),
      method: 'POST',
    );

    if (response != null && response.statusCode == 200) {
      return McpApiKeyCreated.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    } else {
      throw Exception('Failed to create API key: ${response?.body}');
    }
  }

  static Future<List<String>> _defaultKeyScopes() async {
    try {
      final response = await makeApiCall(
        url: '$_baseUrl/keys/scopes',
        headers: {},
        body: '',
        method: 'GET',
        timeout: const Duration(seconds: 5),
        retries: 0,
      );
      final contract = response?.statusCode == 200 ? ConnectorAccess.fromJson(jsonDecode(response!.body)) : null;
      if (contract != null && contract.defaultScopes.isNotEmpty) return contract.defaultScopes;
    } catch (_) {
      // Older/offline backends retain the existing explicit read-only request.
    }
    Logger.debug('MCP scope contract unavailable; using read-only fallback');
    return readOnlyScopes;
  }

  /// OAuth grants live on the identity plane, which stays production even when mobile Beta serves
  /// product traffic from the development API (`Env.authApiBaseUrl`); ChatGPT's directory app
  /// grants there.
  static String get _grantsUrl => '${Env.authApiBaseUrl}v1/mcp/oauth/grants';

  /// The OAuth grants apps such as ChatGPT hold on this account, newest first. Each is a raw map
  /// (`id`, `client_id`, `scopes`, `revoked_at`, `status`, ...), revoked ones included.
  static Future<McpOauthGrants> getOauthGrants() async {
    final response = await makeApiCall(url: _grantsUrl, headers: {}, body: '', method: 'GET');

    if (response != null && response.statusCode == 200) {
      return McpOauthGrants.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
    } else {
      throw Exception('Failed to load OAuth grants: ${response?.statusCode}');
    }
  }

  static Future<void> revokeOauthGrant(String grantId) async {
    final response = await makeApiCall(url: '$_grantsUrl/$grantId', headers: {}, body: '', method: 'DELETE');

    if (response == null || response.statusCode != 204) {
      throw Exception('Failed to revoke OAuth grant: ${response?.statusCode}');
    }
  }

  static String get _leadAgentUrl => '${Env.apiBaseUrl}v1/users/lead-agent';

  /// Who receives pendant voice questions, and which hosted agents could.
  static Future<LeadAgentStatus> getLeadAgent() async =>
      _leadAgent(await makeApiCall(url: _leadAgentUrl, headers: {}, body: '', method: 'GET'));

  /// Sets the Lead Agent (null gives the button back to Omi) and returns what the server kept.
  static Future<LeadAgentStatus> setLeadAgent(String? id) async =>
      _leadAgent(await makeApiCall(url: _leadAgentUrl, headers: {}, body: jsonEncode({'key_id': id}), method: 'PUT'));

  static LeadAgentStatus _leadAgent(http.Response? response) {
    if (response == null || response.statusCode != 200) {
      throw Exception('Lead Agent request failed: ${response?.statusCode}');
    }
    return LeadAgentStatus.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  }

  /// What the person sends to a hosted agent ([agent] is `chatgpt` or `claude`) so that it answers the button.
  static Future<ButtonAgentSetup> getButtonAgentSetup(String agent) async {
    final url = '${Env.apiBaseUrl}v1/users/button-agents/$agent/setup';
    final response = await makeApiCall(url: url, headers: {}, body: '', method: 'GET');
    if (response == null || response.statusCode != 200) {
      throw Exception('Button setup request failed: ${response?.statusCode}');
    }
    return ButtonAgentSetup.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  }

  /// Saves the person's Claude routine from whatever they copied in Claude. Never retried: the server runs the
  /// routine once to check it. Throws [ButtonAgentException] when it could not be saved.
  static Future<LeadAgentStatus> connectClaudeRoutine(String pasted) async {
    final response = await makeApiCall(
      url: '${Env.apiBaseUrl}v1/users/button-agents/claude',
      headers: {},
      body: jsonEncode({'pasted': pasted}),
      method: 'PUT',
      timeout: const Duration(seconds: 30),
      retries: 0,
    );
    if (response != null && response.statusCode == 200) return _leadAgent(response);
    throw ButtonAgentException(_errorDetail(response?.body));
  }

  static String? _errorDetail(String? body) {
    try {
      final detail = (jsonDecode(body ?? '') as Map<String, dynamic>)['detail'];
      return detail is String ? detail : null;
    } catch (_) {
      return null;
    }
  }

  /// Stops sending the button to [agent]. The agent keeps what it can read.
  static Future<LeadAgentStatus> disconnectButtonAgent(String agent) async {
    final url = '${Env.apiBaseUrl}v1/users/button-agents/$agent';
    return _leadAgent(await makeApiCall(url: url, headers: {}, body: '', method: 'DELETE'));
  }

  /// Sends one test prompt to the Lead Agent. Never retried: each request is a real test.
  static Future<LeadAgentTestResult> testLeadAgent() async {
    final response = await makeApiCall(
      url: '$_leadAgentUrl/test',
      headers: {},
      body: '',
      method: 'POST',
      timeout: const Duration(seconds: 20),
      retries: 0,
    );
    if (response == null || response.statusCode != 200) throw LeadAgentTestException(response?.statusCode);
    return LeadAgentTestResult.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  }

  static Future<void> deleteMcpApiKey(String keyId) async {
    final response = await makeApiCall(url: '$_baseUrl/keys/$keyId', headers: {}, body: '{}', method: 'DELETE');

    if (response == null || response.statusCode != 204) {
      throw Exception('Failed to delete API key: ${response?.statusCode}');
    }
  }
}
