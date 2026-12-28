// The delivery state of a request that Omi passed on to the person's agent.
// Read from a chat message, a chat card and the answer to a retry.

/// Where a chat request to a connected agent stands.
enum AgentDeliveryState {
  delivered,

  /// The agent takes it when it is online.
  queued,

  /// Omi's access to the agent ended.
  notConnected,

  /// The agent's own usage limit is used up.
  atLimit,

  /// It was sent, but no answer came back. The agent may have it, so nothing offers to send it again.
  unconfirmed,
  failed;

  bool get isUndelivered => this == notConnected || this == atLimit || this == failed;
}

/// The agent is not connected any more, or the request was answered on another device.
class HandoffNotSentException implements Exception {
  const HandoffNotSentException();
}

/// Which agent has a chat request, and whether it arrived.
class AgentDelivery {
  const AgentDelivery({required this.agentId, required this.agentName, required this.state});

  /// The id of the agent's key, or `agent:chatgpt` / `agent:claude`.
  final String agentId;

  /// What the person calls the agent; never translated.
  final String agentName;
  final AgentDeliveryState state;

  /// [status] and [error] as the server writes them. Null when no agent is named.
  static AgentDelivery? from({String? agentId, String? agentName, String? status, String? error}) {
    if (agentId == null || agentName == null) return null;
    return AgentDelivery(
      agentId: agentId,
      agentName: agentName,
      state: switch (error) {
        'not_connected' => AgentDeliveryState.notConnected,
        'limit' => AgentDeliveryState.atLimit,
        'unconfirmed' => AgentDeliveryState.unconfirmed,
        // A reason this version does not know is still a failure.
        final String _ => AgentDeliveryState.failed,
        null => status == 'delivered' ? AgentDeliveryState.delivered : AgentDeliveryState.queued,
      },
    );
  }

  /// Reads the fields as they are on a chat message and in the answer to a retry.
  static AgentDelivery? fromMessageJson(Map<String, dynamic> json) {
    String? text(String key) => json[key] is String && (json[key] as String).isNotEmpty ? json[key] as String : null;
    return from(
      agentId: text('routed_to_agent_key_id'),
      agentName: text('routed_to_agent_name'),
      status: text('delivery_status'),
      error: text('delivery_error'),
    );
  }
}

/// What came of a tap under "Send this to ChatGPT?", and whether the agent got the pendant button that Omi had.
typedef HandoffAnswer = ({AgentDelivery? delivery, bool tookButton});

/// Reads the server's answer to that tap; it is null after a no.
HandoffAnswer handoffAnswerFromJson(Object? json) => json is Map<String, dynamic>
    ? (delivery: AgentDelivery.fromMessageJson(json), tookButton: json['took_button'] == true)
    : (delivery: null, tookButton: false);
