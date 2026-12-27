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
  String? _failedId;

  Future<bool> allMissing() async => (await _read()).reason == MergeRefreshReason.sourcesGone;

  Future<_SourceState> _read() => _flight ??= _inspect().whenComplete(() => _flight = null);

  Future<_SourceState> _inspect() async {
    const unknown = (reason: MergeRefreshReason.inconclusive, merging: false, released: <String, ServerConversation>{});
    final released = <String, ServerConversation>{};
    // Retry a failed source first. A successful retry still needs a fresh
    // answer for every other original, since a merge may have rolled back.
    final retry = _failedId;
    for (final id in [if (retry != null) retry, ...ids.where((id) => id != retry)]) {
      _failedId = id;
      final result = await fetch(id);
      if (!current()) return unknown;
      if (result is ApiFailure<ServerConversation> && result.problem.kind == ApiProblemKind.notFound) {
        _failedId = null;
        continue;
      }
      if (result is! ApiSuccess<ServerConversation> || result.data.id != id) return unknown;
      _failedId = null;
      if (!result.data.statusKnown) return unknown;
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
  bool _retryTarget = false;
  int _failures = 0;
  int _skipTicks = 0;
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

  bool _unreachable(ApiResult<ServerConversation> result) =>
      result is ApiFailure<ServerConversation> &&
      (result.problem.kind == ApiProblemKind.server || result.problem.kind == ApiProblemKind.transport);

  Future<void> probe() async {
    if (_cancelled || _probing || !isCurrent()) return;
    if (_skipTicks > 0) {
      _skipTicks--;
      return;
    }
    _probing = true;
    var failed = false;
    try {
      // After a transient target error, try that endpoint first. Even a
      // successful retry still needs a new round of source confirmations.
      ApiResult<ServerConversation>? retry;
      if (_retryTarget) {
        retry = await fetch(targetId!);
        if (_cancelled || !isCurrent()) return;
        _retryTarget = _unreachable(retry);
        if (_retryTarget) {
          failed = true;
          return;
        }
      }
      final state = await sources._read();
      if (_cancelled || !isCurrent()) return;
      failed = sources._failedId != null;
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
      final target = retry ?? await fetch(targetId!);
      if (_cancelled || !isCurrent()) return;
      _retryTarget = _unreachable(target);
      failed = target is ApiFailure<ServerConversation>;
      if (target case ApiSuccess<ServerConversation>(:final data)
          when data.id == targetId && data.status == ConversationStatus.completed && !data.isLocked) {
        await onCompleted(data);
      }
    } catch (_) {
      failed = true;
    } finally {
      // Space out repeated failures up to eight ticks. A pull or a push
      // can still check immediately and share an in-flight source read.
      _failures = failed ? (_failures + 1).clamp(0, 3) : 0;
      _skipTicks = (1 << _failures) - 1;
      _probing = false;
    }
  }
}
