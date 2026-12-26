import 'dart:async';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/utils/logger.dart';

typedef MergeConversationFetcher = Future<ApiResult<ServerConversation>> Function(String id);

enum MergeRefreshReason { inconclusive, sourcesGone, sourcesReleased }

typedef _SourceState = ({MergeRefreshReason reason, bool merging, Map<String, ServerConversation> released});

/// One round of point reads, shared by the timer, list refresh and completion
/// event. Never reuse a result after the round finishes.
class MergeSourceCheck {
  MergeSourceCheck(this.ids, this.fetch, this.current);
  final List<String> ids;
  final MergeConversationFetcher fetch;
  final bool Function() current;
  Future<_SourceState>? _flight;

  Future<bool> allMissing() async => (await _read()).reason == MergeRefreshReason.sourcesGone;

  Future<_SourceState> _read() => _flight ??= _inspect().whenComplete(() => _flight = null);

  Future<_SourceState> _inspect() async {
    const unknown = (reason: MergeRefreshReason.inconclusive, merging: false, released: <String, ServerConversation>{});
    final released = <String, ServerConversation>{};
    for (final id in ids) {
      final result = await fetch(id);
      if (!current()) return unknown;
      if (result is ApiFailure<ServerConversation> && result.problem.kind == ApiProblemKind.notFound) continue;
      if (result is! ApiSuccess<ServerConversation> || result.data.id != id) return unknown;
      if (result.data.status == ConversationStatus.merging) {
        return (reason: MergeRefreshReason.inconclusive, merging: true, released: const <String, ServerConversation>{});
      }
      if (result.data.status != ConversationStatus.completed) return unknown;
      released[id] = result.data;
    }
    final reason = released.isEmpty
        ? MergeRefreshReason.sourcesGone
        : released.length == ids.length
            ? MergeRefreshReason.sourcesReleased
            : MergeRefreshReason.inconclusive;
    return (reason: reason, merging: false, released: released);
  }
}

class ConversationMergeWatch {
  ConversationMergeWatch({
    required this.sourceIds,
    required this.targetId,
    required this.fetch,
    required this.isCurrent,
    required this.onCompleted,
    required this.onRefresh,
    required Duration interval,
    required Duration limit,
    this.onRecoveryRefresh,
    this.recoveryInterval = const Duration(seconds: 30),
    this.recoveryLimit = const Duration(hours: 1),
  }) {
    _timer = Timer.periodic(interval, (_) => unawaited(probe()));
    _deadline = Timer(limit, () {
      if (_cancelled || !isCurrent()) return cancel();
      if (_sawMerging && _reason != MergeRefreshReason.sourcesGone) {
        // A durable cleanup retry may take longer than the initial fast window.
        // Keep observing at a bounded lower rate; no push/resume is required.
        _timer.cancel();
        _timer = Timer.periodic(recoveryInterval, (_) => unawaited(probe()));
        _deadline = Timer(recoveryLimit, _stopAndRefresh);
        unawaited(_refreshRecovery());
      } else {
        _stopAndRefresh();
      }
    });
  }

  final List<String> sourceIds;
  final String? targetId;
  final MergeConversationFetcher fetch;
  final bool Function() isCurrent;
  final Future<void> Function(ServerConversation) onCompleted;
  final Future<void> Function(MergeRefreshReason reason) onRefresh;
  final Future<void> Function()? onRecoveryRefresh;
  final Duration recoveryInterval;
  final Duration recoveryLimit;
  late Timer _timer;
  late Timer _deadline;
  bool _cancelled = false;
  bool _probing = false;
  MergeRefreshReason _reason = MergeRefreshReason.inconclusive;
  bool _sawMerging = false;
  Map<String, ServerConversation> _releasedSources = const {};

  /// Each successful point read can restore its own original after rollback.
  Map<String, ServerConversation> get releasedSources => _releasedSources;

  Future<void> _refreshRecovery() async {
    try {
      await onRecoveryRefresh?.call();
    } catch (_) {
      Logger.debug('Merge recovery refresh failed; observer remains active');
    }
  }

  void _stopAndRefresh() {
    if (_cancelled || !isCurrent()) return cancel();
    cancel();
    unawaited(onRefresh(_reason).catchError((Object _) {
      Logger.debug('Merge observation refresh failed; pending journal remains retryable');
    }));
  }

  void cancel() {
    _cancelled = true;
    _timer.cancel();
    _deadline.cancel();
  }

  late final sources = MergeSourceCheck(sourceIds, fetch, () => !_cancelled && isCurrent());

  Future<void> probe() async {
    if (_cancelled || _probing || !isCurrent()) return;
    _probing = true;
    try {
      final state = await sources._read();
      if (_cancelled || !isCurrent()) return;
      _reason = state.reason;
      _releasedSources = state.released;
      _sawMerging |= state.merging;
      if (_reason == MergeRefreshReason.sourcesReleased && (targetId != null || _sawMerging)) {
        _stopAndRefresh();
        return;
      }
      if (_reason != MergeRefreshReason.sourcesGone) return;
      if (targetId == null) {
        // Compatibility with an older server that does not return a target.
        cancel();
        await onRefresh(_reason);
        return;
      }
      final target = await fetch(targetId!);
      if (_cancelled || !isCurrent()) return;
      if (target case ApiSuccess<ServerConversation>(:final data)
          when data.id == targetId && data.status == ConversationStatus.completed && !data.isLocked) {
        await onCompleted(data);
      }
    } catch (_) {
      // Inconclusive reads retain both the pending journal and visible rows.
      // The next bounded probe or a later refresh can recover.
    } finally {
      _probing = false;
    }
  }
}
