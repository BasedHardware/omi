// The generated wire DTOs own the key's fields. McpApiKey adds the optional `voice_inbox` status.
import 'package:omi/backend/schema/gen/api_keys_wire.g.dart' as wire;

typedef McpApiKeyCreated = wire.GeneratedMcpApiKeyCreated;

/// How an agent receives what its person says to the pendant.
class McpVoiceInbox {
  const McpVoiceInbox({this.mode, this.ready = false, this.listening = false, this.lastSeenAt});

  static const webhook = 'webhook';
  static const longPoll = 'long_poll';

  /// [webhook], [longPoll], or null when the agent has not set one up.
  final String? mode;
  final bool ready;
  final bool listening;
  final DateTime? lastSeenAt;

  /// Null when absent or malformed: a status line must never cost the key list.
  static McpVoiceInbox? tryFromJson(Object? json) {
    if (json is! Map) return null;
    final mode = json['mode'];
    final lastSeenAt = json['last_seen_at'];
    return McpVoiceInbox(
      mode: mode is String ? mode : null,
      ready: json['ready'] == true,
      listening: json['listening'] == true,
      lastSeenAt: lastSeenAt is String ? DateTime.tryParse(lastSeenAt) : null,
    );
  }

  Map<String, dynamic> toJson() => {
        'mode': mode,
        'ready': ready,
        'listening': listening,
        'last_seen_at': lastSeenAt?.toUtc().toIso8601String(),
      };
}

class McpApiKey {
  const McpApiKey({
    required this.createdAt,
    required this.id,
    required this.keyPrefix,
    required this.name,
    this.appId,
    this.lastUsedAt,
    this.scopes,
    this.voiceInbox,
  });

  factory McpApiKey.fromJson(Map<String, dynamic> json) {
    final key = wire.GeneratedMcpApiKey.fromJson({...json}..remove('voice_inbox'));
    return McpApiKey(
      createdAt: key.createdAt,
      id: key.id,
      keyPrefix: key.keyPrefix,
      name: key.name,
      appId: key.appId,
      lastUsedAt: key.lastUsedAt,
      scopes: key.scopes,
      voiceInbox: McpVoiceInbox.tryFromJson(json['voice_inbox']),
    );
  }

  final DateTime createdAt;
  final String id;
  final String keyPrefix;
  final String name;
  final String? appId;
  final DateTime? lastUsedAt;
  final List<String>? scopes;
  final McpVoiceInbox? voiceInbox;

  Map<String, dynamic> toJson() => {
        'app_id': appId,
        'created_at': createdAt.toUtc().toIso8601String(),
        'id': id,
        'key_prefix': keyPrefix,
        'last_used_at': lastUsedAt?.toUtc().toIso8601String(),
        'name': name,
        'scopes': scopes,
        if (voiceInbox != null) 'voice_inbox': voiceInbox!.toJson(),
      };
}
