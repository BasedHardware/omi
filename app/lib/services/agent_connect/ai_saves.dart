import 'dart:convert';

import 'package:omi/backend/http/api/memories.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';

enum AiSaveState { saved, waiting, undone }

/// The name and icon of an AI from the server's label ([agent]) and, for a key, its own name.
class AiIdentity {
  const AiIdentity(this.agent, [this.name]);

  final String agent;
  final String? name;

  String label(AppLocalizations l10n) => switch (agent) {
        'chatgpt' => chatGptBrandName,
        'claude' => claudeBrandName,
        'claude_code' => 'Claude Code',
        'codex' => 'Codex',
        'muse' => museBrandName,
        _ => name ?? _listed?.brandName ?? l10n.aiSavesYourAi,
      };

  String? get logo => switch (agent) {
        'chatgpt' || 'codex' => AgentLogos.chatGpt,
        'claude' || 'claude_code' => AgentLogos.claude,
        'muse' => AgentLogos.muse,
        _ => _listed == null ? null : AgentLogos.forAgent(KeyAgent.listed(_listed!)),
      };

  ComputerAgent? get _listed => ComputerAgent.values.where((value) => value.label == agent).firstOrNull;

  /// Opens this AI with [prompt] typed in; null for an AI that has no such link.
  Uri? promptUrl(String prompt) => switch (agent) {
        'chatgpt' => chatGptPromptUrl(prompt),
        'claude' => Uri.https('claude.ai', '/new', {'q': prompt}),
        _ => null,
      };
}

/// One fact or decision a connected AI sent to Omi.
class AiSave {
  const AiSave({
    required this.id,
    required this.ai,
    required this.text,
    required this.state,
    required this.createdAt,
    this.memoryId,
    this.quote,
    this.topic,
    this.canChange = true,
  });

  factory AiSave.fromJson(Map<String, dynamic> json) => AiSave(
        id: json['id'] as String,
        memoryId: json['memory_id'] as String?,
        ai: AiIdentity(json['agent'] as String),
        text: json['text'] as String,
        quote: json['quote'] as String?,
        topic: json['chat_topic'] as String?,
        state: AiSaveState.values.asNameMap()[json['state']] ?? AiSaveState.saved,
        canChange: json['can_change'] as bool,
        createdAt: DateTime.parse(json['created_at'] as String).toLocal(),
      );

  final String id;

  /// Null while the save waits: it is not a memory yet.
  final String? memoryId;
  final AiIdentity ai;
  final String text;
  final String? quote;
  final String? topic;
  final AiSaveState state;

  /// False when Omi knew this before the AI sent it, or has merged it since.
  final bool canChange;
  final DateTime createdAt;
}

/// An AI that can reach this account.
class AiConnection {
  const AiConnection({required this.id, required this.ai, required this.canRead, required this.canSave, this.lastRead});

  factory AiConnection.fromJson(Map<String, dynamic> json) => AiConnection(
        id: json['id'] as String,
        ai: AiIdentity(json['agent'] as String, json['name'] as String?),
        canRead: json['can_read'] as bool,
        canSave: json['can_save'] as bool,
        lastRead: DateTime.tryParse(json['last_read_at'] as String? ?? ''),
      );

  final String id;
  final AiIdentity ai;
  final bool canRead;
  final bool canSave;

  /// The last time it got an answer from Omi, kept for a day.
  final DateTime? lastRead;
}

/// The server side of what connected AIs save. Every call throws when it did not happen.
class AiSavesService {
  const AiSavesService();

  Future<({List<AiSave> saves, String? next})> load({String? cursor}) async {
    final page = await _call('ai-saves${cursor == null ? '' : '?cursor=${Uri.encodeQueryComponent(cursor)}'}', 'GET');
    return (
      saves: [for (final row in page['saves'] as List) AiSave.fromJson(row as Map<String, dynamic>)],
      next: page['next_cursor'] as String?,
    );
  }

  Future<AiSave> undo(AiSave save) => _act(save, 'undo');

  Future<AiSave> restore(AiSave save) => _act(save, 'restore');

  /// Keeps a waiting save, as [text] when the person changed it.
  Future<AiSave> keep(AiSave save, {String? text}) => _act(save, 'approve', {if (text != null) 'text': text});

  Future<void> edit(AiSave save, String text) async {
    final result = await editMemoryServer(save.memoryId!, text);
    if (!result.persisted) throw Exception('Edit failed');
  }

  Future<List<AiConnection>> connections() async => _connections(await _call('ai-connections', 'GET'));

  Future<List<AiConnection>> setCanSave(String connectionId, bool canSave) async =>
      _connections(await _call('ai-connections/$connectionId', 'PUT', {'can_save': canSave}));

  /// Saves something the person typed, as their own memory.
  Future<void> remember(String text) async {
    if (await createMemoryServer(text, 'private', 'manual') == null) throw Exception('Memory not saved');
  }

  static List<AiConnection> _connections(Map<String, dynamic> body) =>
      [for (final row in body['connections'] as List) AiConnection.fromJson(row as Map<String, dynamic>)];

  Future<AiSave> _act(AiSave save, String verb, [Map<String, dynamic> body = const {}]) async =>
      AiSave.fromJson(await _call('ai-saves/${save.id}/$verb', 'POST', body));

  static Future<Map<String, dynamic>> _call(String path, String method, [Map<String, dynamic>? body]) async {
    final response = await makeApiCall(
      url: '${Env.apiBaseUrl}v1/$path',
      headers: {},
      body: body == null ? '' : jsonEncode(body),
      method: method,
    );
    if (response?.statusCode != 200) throw Exception('$method $path failed: ${response?.statusCode}');
    return jsonDecode(response!.body) as Map<String, dynamic>;
  }
}
