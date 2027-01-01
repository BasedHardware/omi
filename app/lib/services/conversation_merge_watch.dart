import 'dart:async';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/utils/logger.dart';

typedef MergeConversationFetcher = Future<ApiResult<ServerConversation>> Function(String id);

enum MergeRefreshReason { inconclusive, sourcesGone, sourcesReleased }

/// Observes server completion; absence is proved only by 404, never by a
/// network, decode, permission or subscription failure. The provider owns all
/// list/cache mutations and supplies the account/backend generation fence.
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

  /// The complete set of point reads that proved the originals were released.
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

  void _recordProbe(MergeRefreshReason reason, Map<String, ServerConversation> released) {
    _reason = reason;
    _releasedSources = released;
  }

  Future<void> probe() async {
    if (_cancelled || _probing || !isCurrent()) return;
    _probing = true;
    try {
      final completed = <String, ServerConversation>{};
      for (final id in sourceIds) {
        final result = await fetch(id);
        if (_cancelled || !isCurrent()) return;
        // Manual merge allocates a NEW ID. A remaining original is never
        // inferred to be the merged result, even if it is completed.
        if (result is ApiSuccess<ServerConversation>) {
          if (result.data.id != id) return _recordProbe(MergeRefreshReason.inconclusive, const {});
          if (result.data.status == ConversationStatus.merging) {
            _sawMerging = true;
            return _recordProbe(MergeRefreshReason.inconclusive, const {});
          }
          if (result.data.status != ConversationStatus.completed) {
            return _recordProbe(MergeRefreshReason.inconclusive, const {});
          }
          completed[id] = result.data;
          continue;
        }
        if (result is! ApiFailure<ServerConversation> || result.problem.kind != ApiProblemKind.notFound) {
          return _recordProbe(MergeRefreshReason.inconclusive, const {});
        }
      }
      if (completed.isNotEmpty) {
        if (completed.length != sourceIds.length) return _recordProbe(MergeRefreshReason.inconclusive, const {});
        // Admission marks every source merging before returning the target ID.
        // Without admission evidence, allow a lost response the full fast window.
        _recordProbe(MergeRefreshReason.sourcesReleased, completed);
        if (targetId != null || _sawMerging) _stopAndRefresh();
        return;
      }
      _recordProbe(MergeRefreshReason.sourcesGone, const {});
      if (targetId == null) {
        // Compatibility with an older server that does not return a target.
        // All sources are authoritatively gone; reconcile the server list.
        cancel();
        await onRefresh(_reason);
        return;
      }
      final target = await fetch(targetId!);
      if (_cancelled || !isCurrent()) return;
      if (target case ApiSuccess<ServerConversation>(:final data)
          when data.id == targetId && data.status == ConversationStatus.completed && !data.isLocked) {
        await onCompleted(data);
        cancel();
      }
    } catch (_) {
      // Inconclusive reads retain both the pending journal and visible rows.
      // The next bounded probe or a later refresh can recover.
    } finally {
      _probing = false;
    }
  }
}
