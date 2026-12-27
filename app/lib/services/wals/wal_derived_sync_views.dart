import 'package:flutter/foundation.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';

/// Derived sync views computed from a provider's raw [allWals], for SyncProvider
/// stand-ins (hermetic journeys, visual audits, perf scenarios, widget tests):
/// they exercise the same pending selection as the production provider.
mixin WalDerivedSyncViews on ChangeNotifier implements SyncProvider {
  @override
  List<Wal> get allWals;
  WalDerivedViews? _views;
  List<Wal>? _source;
  int _length = -1;
  @override
  WalDerivedViews get derivedWals {
    final rows = allWals;
    if (_views == null) {
      _views = WalDerivedViews(rows);
    } else if (!identical(rows, _source) || rows.length != _length) {
      _views!.sync(rows);
    }
    _source = rows;
    _length = rows.length;
    _views!.refresh();
    return _views!;
  }

  @override
  bool get hasPhoneOnlyPending => derivedWals.hasPhoneOnlyPending;
  @override
  int get phoneOnlyPendingSeconds => derivedWals.phoneOnlyPendingSeconds;
  @override
  bool get canReviewPhoneRecordings => false;
  @override
  List<Wal> get uploadedWals => derivedWals.uploaded;
  @override
  List<Wal> get pendingSyncWals => derivedWals.syncing;
  @override
  List<Wal> get attentionWals => derivedWals.attention;
  @override
  List<Wal> get refusedWals => derivedWals.refused;
  @override
  List<Wal> get pendingWorkWals => derivedWals.pendingWork;
  @override
  int get needsAttentionWalsCount => attentionWals.length;
  @override
  int get terminallyFailedWalsCount => derivedWals.displayCounts[WalSyncDisplayState.uploadRejected] ?? 0;

  /// Stand-ins have no upload gate; one that models a refusal that is due again overrides this.
  @override
  List<Wal> get dueRefusals => const [];
  @override
  WalRefusalSummary get refusalSummary => derivedWals.refusalSummary();

  /// Stand-ins transfer from the pendant exactly when their sync state says so; a stand-in that
  /// models a ring or SD download overrides this.
  @override
  bool get isPendantTransferActive => syncState.phase == SyncPhase.downloadingFromDevice;

  /// Stand-ins upload cleanly unless they model a failure.
  @override
  bool get uploadsFailing => false;

  /// Stand-ins hold no announced ring backlog unless they model one.
  @override
  int get readyRingSeconds => 0;
  @override
  void dispose() {
    _views?.dispose();
    super.dispose();
  }
}
