import 'dart:async';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Quiet single-line freshness notice shown directly under the Home title when
/// Home is displaying cached conversations that failed to refresh or are stale.
///
/// Designed to never flicker on normal online opens:
/// - On a failed refresh (`loadFailed`), appears immediately so the user knows
///   why recent conversations are missing.
/// - When the cached snapshot is older than [staleThreshold] while a refresh is
///   still in flight, waits [initialLoadGrace] before appearing so fast online
///   opens stay completely quiet.
/// - Uses neutral tertiary styling (no warning/danger color: user data is safe)
///   and smoothly collapses to 0 px once fresh data lands.
class HomeFreshnessLine extends StatefulWidget {
  static const Duration staleThreshold = Duration(hours: 2);
  static const Duration initialLoadGrace = Duration(seconds: 5);

  const HomeFreshnessLine({
    super.key,
    required this.lastSyncedAt,
    required this.loadFailed,
    required this.isLoading,
    required this.onRefresh,
  });

  final DateTime? lastSyncedAt;
  final bool loadFailed;
  final bool isLoading;
  final Future<void> Function() onRefresh;

  @override
  State<HomeFreshnessLine> createState() => _HomeFreshnessLineState();
}

class _HomeFreshnessLineState extends State<HomeFreshnessLine> {
  Timer? _graceTimer;
  bool _graceElapsed = false;
  bool _retrying = false;

  bool get _isStale {
    final syncedAt = widget.lastSyncedAt;
    if (syncedAt == null) return false;
    return clock.now().difference(syncedAt) >= HomeFreshnessLine.staleThreshold;
  }

  bool get _shouldShow {
    if (widget.loadFailed) return true;
    if (!_isStale) return false;
    return !widget.isLoading || _graceElapsed;
  }

  @override
  void initState() {
    super.initState();
    _syncGraceTimer();
  }

  @override
  void didUpdateWidget(covariant HomeFreshnessLine oldWidget) {
    super.didUpdateWidget(oldWidget);
    _syncGraceTimer();
  }

  void _syncGraceTimer() {
    final waitingOnStaleLoad = !widget.loadFailed && _isStale && widget.isLoading;
    if (!waitingOnStaleLoad) {
      _graceTimer?.cancel();
      _graceTimer = null;
      _graceElapsed = false;
      return;
    }
    if (_graceElapsed || _graceTimer != null) return;
    _graceTimer = Timer(HomeFreshnessLine.initialLoadGrace, () {
      _graceTimer = null;
      if (mounted) setState(() => _graceElapsed = true);
    });
  }

  @override
  void dispose() {
    _graceTimer?.cancel();
    super.dispose();
  }

  Future<void> _handleTap() async {
    if (_retrying) return;
    OmiHaptics.selection();
    setState(() => _retrying = true);
    try {
      await widget.onRefresh();
    } finally {
      if (mounted) setState(() => _retrying = false);
    }
  }

  String _label(BuildContext context, {required bool isConnected}) {
    final syncedAt = widget.lastSyncedAt;
    final formatted = syncedAt == null ? null : OmiDateFormat.of(context).timestamp(syncedAt);
    if (widget.loadFailed) {
      if (!isConnected) {
        return formatted == null ? context.l10n.offline : context.l10n.homeOfflineUpdated(formatted);
      }
      // Without a persisted sync timestamp (e.g. legacy cache before first refresh), keep an
      // online transient failure quiet instead of showing a bare error notice over saved rows.
      return formatted == null ? '' : context.l10n.homeCouldNotRefreshUpdated(formatted);
    }
    return formatted == null ? '' : context.l10n.homeLastUpdated(formatted);
  }

  @override
  Widget build(BuildContext context) {
    final isConnected = context.select<ConnectivityProvider?, bool>((c) => c?.isConnected ?? true);
    final visible = _shouldShow;
    final label = visible ? _label(context, isConnected: isConnected) : '';
    final showRow = visible && label.isNotEmpty;
    final motion = OmiMotion.of(context);

    return AnimatedSize(
      duration: motion.quick,
      curve: OmiMotion.emphasizedCurve,
      alignment: Alignment.topLeft,
      child: AnimatedOpacity(
        duration: motion.quick,
        curve: OmiMotion.standardCurve,
        opacity: showRow ? 1.0 : 0.0,
        child: !showRow
            ? const SizedBox(width: double.infinity)
            : Semantics(
                key: const Key('home_freshness_line'),
                button: true,
                liveRegion: widget.loadFailed,
                label: label,
                onTap: _handleTap,
                excludeSemantics: true,
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  excludeFromSemantics: true,
                  onTap: _handleTap,
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(minHeight: kOmiMinTapTarget, minWidth: double.infinity),
                    child: Align(
                      alignment: AlignmentDirectional.centerStart,
                      child: Padding(
                        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.lg),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            if (_retrying) ...[
                              OmiSpinner(size: OmiSpinnerSize.small, color: OmiColors.textTertiary),
                              const SizedBox(width: 6),
                            ] else if (widget.loadFailed) ...[
                              Icon(
                                isConnected ? Icons.sync_problem_rounded : Icons.cloud_off_rounded,
                                size: 13,
                                color: OmiColors.textTertiary,
                              ),
                              const SizedBox(width: 5),
                            ],
                            Flexible(
                              child: Text(
                                label,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: OmiType.caption.copyWith(color: OmiColors.textTertiary),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
              ),
      ),
    );
  }
}
