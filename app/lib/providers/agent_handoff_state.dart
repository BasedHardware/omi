// The part of the chat that follows requests passed on to an agent:
// their newest delivery state, Try Again, and the later checks of a queued one.

import 'dart:async';

import 'package:collection/collection.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/agent_delivery.dart';
import 'package:omi/backend/schema/chat_content_block.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/providers/chat_history_state.dart';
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
  bool _handoffsDisposed = false;

  @visibleForTesting
  Future<AgentDelivery?> Function(String messageId)? handoffRetrier;

  /// Where the person's message [messageId] stands with its agent. Null when it is not known here: a typed message
  /// has the server's id only once the chat was loaded again.
  AgentDelivery? deliveryOf(String messageId) {
    final loaded = messages.firstWhereOrNull((message) => message.id == messageId)?.delivery;
    if (loaded?.state == AgentDeliveryState.delivered) return loaded;
    return _deliveries[messageId] ?? loaded;
  }

  /// Whether a card in this chat already says where the request in [messageId] went.
  bool hasHandoffCard(String messageId) => messages.any((message) => _isCardFor(message, messageId));

  static bool _isCardFor(ServerMessage message, String messageId) =>
      message.typedContentBlocks.any((block) => block is AgentHandoffContentBlock && block.messageId == messageId);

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

  /// Looks again until the request in [messageId] arrived or failed and the chat says so, for about two minutes.
  void followHandoff(String messageId) {
    if (_handoffsDisposed || _checks.containsKey(messageId)) return;
    _checkLater(messageId, 0);
  }

  void _checkLater(String messageId, int attempt) {
    _checks[messageId] = Timer(_checkAfter[attempt], () async {
      await _check(messageId);
      if (_handoffsDisposed) return;
      final state = deliveryOf(messageId)?.state;
      final settled = state != null && state != AgentDeliveryState.queued && hasHandoffCard(messageId);
      if (settled || attempt + 1 == _checkAfter.length) {
        _checks.remove(messageId);
      } else {
        _checkLater(messageId, attempt + 1);
      }
    });
  }

  /// Reads the newest messages and takes from them only what is about [messageId], so the chat on screen keeps its
  /// older pages and its place.
  Future<void> _check(String messageId) async {
    final List<ServerMessage>? loaded;
    try {
      loaded = await readNewestMessages();
    } catch (error) {
      Logger.debug('Checking an agent request failed: ${error.runtimeType}');
      return;
    }
    if (loaded == null || _handoffsDisposed) return;
    recordDelivery(messageId, loaded.firstWhereOrNull((message) => message.id == messageId)?.delivery);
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
