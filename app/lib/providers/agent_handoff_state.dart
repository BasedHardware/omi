// The part of the chat that follows requests passed on to an agent:
// their newest delivery state, Try Again, and the later checks of a queued one.

import 'dart:async';

import 'package:collection/collection.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/agent_delivery.dart';
import 'package:omi/backend/schema/chat_content_block.dart';
import 'package:omi/backend/schema/lead_agent.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/providers/chat_history_state.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/services/auth/signed_in_account.dart';
import 'package:omi/utils/logger.dart';

/// What became of the requests in this chat that went to an agent.
mixin AgentHandoffState on ChatHistoryState {
  /// Nothing tells the phone when an agent takes a request, so it looks again a few times.
  static const _checkAfter = [
    Duration(seconds: 3),
    Duration(seconds: 5),
    Duration(seconds: 10),
    Duration(seconds: 20),
    Duration(seconds: 40),
    Duration(seconds: 60),
  ];

  /// Newer than what the loaded messages say.
  final Map<String, AgentDelivery> _deliveries = {};
  final Map<String, Timer> _checks = {};
  final Set<String> _declined = {};
  final Set<String> _included = {};
  bool _handoffsDisposed = false;

  @visibleForTesting
  Future<AgentDelivery?> Function(String messageId)? handoffRetrier;

  @visibleForTesting
  Future<HandoffAnswer> Function(String messageId, {required String agentId, required bool send})? handoffAnswerer;

  @visibleForTesting
  Future<LeadAgentStatus> Function(String? agentId)? buttonSaver;

  /// Where the person's message [messageId] stands with its agent. Null when it is not known here: a typed message
  /// has the server's id only once the chat was loaded again.
  AgentDelivery? deliveryOf(String messageId) {
    final loaded = messages.firstWhereOrNull((message) => message.id == messageId)?.delivery;
    if (loaded?.state == AgentDeliveryState.delivered) return loaded;
    return _deliveries[messageId] ?? loaded;
  }

  /// Whether the person said no to passing the request in [messageId] on.
  bool declinedHandoff(String messageId) =>
      _declined.contains(messageId) || messages.any((message) => message.id == messageId && message.declinedHandoff);

  /// Whether the request in [messageId] went to the agent as part of a later one, so there is nothing left to answer.
  bool includedHandoff(String messageId) =>
      _included.contains(messageId) || messages.any((message) => message.id == messageId && message.includedHandoff);

  /// Whether a card in this chat already says where the request in [messageId] went.
  bool hasHandoffCard(String messageId) => messages.any((message) => _isCardFor(message, messageId));

  /// The question "Send this to ChatGPT?" turns into that card.
  static bool _isCardFor(ServerMessage message, String messageId) => message.typedContentBlocks.any((block) =>
      (block is AgentHandoffContentBlock && block.messageId == messageId) ||
      (block is AskAgentContentBlock && block.messageId == messageId));

  void recordDelivery(String messageId, AgentDelivery? delivery) {
    if (delivery == null || _handoffsDisposed) return;
    _deliveries[messageId] = delivery;
    notifyListeners();
  }

  /// Sends a request that did not arrive again. False when no agent is connected to take it. Throws when Omi could
  /// not be reached.
  Future<bool> retryHandoff(String messageId) async {
    final delivery = await (handoffRetrier ?? McpApi.retryHandoff)(messageId);
    if (delivery == null) {
      // It may have arrived meanwhile.
      await _check(messageId);
      return !(deliveryOf(messageId)?.state.isUndelivered ?? true);
    }
    recordDelivery(messageId, delivery);
    if (delivery.state == AgentDeliveryState.queued) followHandoff(messageId);
    return true;
  }

  /// The person's answer to [question]. Resolves whether the agent got the pendant button that Omi had. Throws when
  /// it did not reach Omi, or when there is nothing to send any more. The chat then says what became of the request.
  Future<bool> answerHandoff(AskAgentContentBlock question, {required bool send}) async {
    final messageId = question.messageId;
    final account = SignedInAccount();
    final HandoffAnswer answer;
    try {
      answer = await (handoffAnswerer ?? McpApi.answerHandoff)(messageId, agentId: question.agentId, send: send);
    } on HandoffNotSentException {
      await _check(messageId);
      rethrow;
    }
    // The next press asks the phone who has the button.
    if (answer.tookButton) LeadAgentState.instance.record(question.agentId, uid: account.uid);
    if (_handoffsDisposed) return answer.tookButton;
    if (!send) {
      _declined.add(messageId);
      notifyListeners();
      return false;
    }
    recordDelivery(messageId, answer.delivery);
    if (answer.delivery?.state == AgentDeliveryState.queued) {
      followHandoff(messageId);
    } else if (question.earlierMessages) {
      unawaited(_check(messageId)); // Requests that went along are closed now.
    }
    return answer.tookButton;
  }

  /// Gives the pendant button to the agent [id] names, or back to Omi.
  Future<void> savePendantButton(String? id) => AgentConnectService(saveLeadAgent: buttonSaver).setLeadAgent(id);

  /// Looks again until the request in [messageId] arrived or failed and the chat says so, for about two minutes.
  /// A pendant question may never get a card: with [untilCard] false its label is enough.
  void followHandoff(String messageId, {bool untilCard = true}) {
    if (_handoffsDisposed || _checks.containsKey(messageId)) return;
    _checkLater(messageId, 0, untilCard);
  }

  void _checkLater(String messageId, int attempt, bool untilCard) {
    bool settled() {
      final state = deliveryOf(messageId)?.state;
      return state != null && state != AgentDeliveryState.queued && (!untilCard || hasHandoffCard(messageId));
    }

    late final Timer check;
    check = _checks[messageId] = Timer(_checkAfter[attempt], () async {
      // The look for another request may have answered for this one.
      if (!settled()) await _check(messageId);
      // Gone after a sign-out. Another message moves [historyEpoch] on too, and must not end this.
      if (_handoffsDisposed || !identical(_checks[messageId], check)) return;
      if (settled() || attempt + 1 == _checkAfter.length) {
        _checks.remove(messageId);
      } else {
        _checkLater(messageId, attempt + 1, untilCard);
      }
    });
  }

  /// Sign-out: cancel pending handoff polls and discard account-scoped handoff state.
  @protected
  void clearHandoffs() {
    for (final check in _checks.values) {
      check.cancel();
    }
    _checks.clear();
    _deliveries.clear();
    _declined.clear();
    _included.clear();
  }

  /// Reads the newest messages and takes from them only what is about [messageId] and which requests are closed, so
  /// the chat on screen keeps its older pages and its place.
  Future<void> _check(String messageId) async {
    final List<ServerMessage>? loaded;
    try {
      loaded = await readNewestMessages();
    } catch (error) {
      Logger.debug('Checking an agent request failed: ${error.runtimeType}');
      return;
    }
    if (loaded == null || _handoffsDisposed) return;
    _declined.addAll(loaded.where((message) => message.declinedHandoff).map((message) => message.id));
    _included.addAll(loaded.where((message) => message.includedHandoff).map((message) => message.id));
    notifyListeners();
    for (final message in loaded) {
      if (message.id == messageId || _checks.containsKey(message.id)) recordDelivery(message.id, message.delivery);
    }
    // A turn in flight holds the last row for its answer.
    if (chatMutationInProgress || hasHandoffCard(messageId)) return;
    final line = loaded.firstWhereOrNull((message) => _isCardFor(message, messageId));
    if (line == null || messages.any((message) => message.id == line.id)) return;
    messages.add(line);
    notifyListeners();
  }

  @override
  void dispose() {
    _handoffsDisposed = true;
    for (final check in _checks.values) {
      check.cancel();
    }
    super.dispose();
  }
}
