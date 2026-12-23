// EXP-005 uses the last free prompt slot under Today. Both arms wait for a
// visible opportunity before recording enrollment or starting any cooldown.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/conversations/home/home_row_render_observer.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/settings/device_settings.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/experiments/pendant_reconnect_nudge.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';

class PendantReconnectNudgeRow extends StatefulWidget {
  const PendantReconnectNudgeRow({
    super.key,
    required this.uid,
    required this.createdAt,
    required this.paying,
    required this.homeSelected,
    required this.pendantConnected,
    this.readFlag = PendantReconnectNudge.readFlag,
    this.emit,
    this.devicePage = const DeviceSettings(),
  });

  final String? uid;
  final DateTime? createdAt;
  final bool? paying;
  final bool homeSelected;
  final bool pendantConnected;
  final Future<bool?> Function(String uid) readFlag;
  final void Function(RegisteredEvent event)? emit;
  final Widget devicePage;

  @override
  State<PendantReconnectNudgeRow> createState() => _PendantReconnectNudgeRowState();
}

class _PendantReconnectNudgeRowState extends State<PendantReconnectNudgeRow> with WidgetsBindingObserver {
  static const _flagRetryDelay = Duration(seconds: 1);
  static const _flagRefreshInterval = Duration(seconds: 30);

  final _preferences = SharedPreferencesUtil();
  late final StreamSubscription<void> _deviceChanges;
  Timer? _flagRetry;
  DateTime? _nextFlagReadAt;
  bool _scheduled = false;
  bool _checking = false;
  bool _evaluated = false;
  bool _routeCurrent = true;
  bool _retried = false;
  bool _recheck = false;
  int? _offlineSince;
  bool _presented = false;

  int _generation = 0;
  PendantReconnectNudgeEligible? _row;

  bool get _foreground => WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed;
  bool get _homeVisible => widget.homeSelected && _routeCurrent;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _deviceChanges = _preferences.accountBtDeviceChanges.listen((_) {
      setState(() {
        if (!_stillOffline) _row = null;
        _resetEvaluation();
      });
    });
  }

  @override
  void didUpdateWidget(PendantReconnectNudgeRow oldWidget) {
    super.didUpdateWidget(oldWidget);
    final uidChanged = oldWidget.uid != widget.uid;
    if (uidChanged) _nextFlagReadAt = null;
    if (uidChanged || widget.pendantConnected) _row = null;
    if (uidChanged ||
        oldWidget.pendantConnected != widget.pendantConnected ||
        (!oldWidget.homeSelected && widget.homeSelected)) {
      _resetEvaluation();
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final routeCurrent = ModalRoute.isCurrentOf(context) ?? true;
    if (!_routeCurrent && routeCurrent) _resetEvaluation();
    _routeCurrent = routeCurrent;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    setState(() {
      _recheck = _row != null;
      _resetEvaluation();
    });
  }

  void _resetEvaluation() {
    if (_row != null && !_recheck) return;
    _flagRetry?.cancel();
    _flagRetry = null;
    _generation++;
    _evaluated = false;
    _retried = false;
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    unawaited(_deviceChanges.cancel());
    _flagRetry?.cancel();
    super.dispose();
  }

  bool _canEvaluate(String uid) =>
      mounted && _foreground && _homeVisible && widget.uid == uid && _preferences.uid == uid;

  void _emit(RegisteredEvent event) => (widget.emit ?? const TypedEvents().emit)(event);

  bool get _stillOffline =>
      widget.uid == _preferences.uid &&
      !widget.pendantConnected &&
      PendantAbsence.isPendant(_preferences.btDevice) &&
      _offlineSince == _preferences.pendantOfflineSince;

  bool _canRestore(DateTime now) =>
      _stillOffline &&
      (!_presented
          ? _eligibleGap(now) != null
          : PendantReconnectNudge.localDay(now) == _preferences.pendantDropoffSurfaceLastDay &&
              _preferences.lastSyncAlertTimestamp < _preferences.pendantReconnectNudgeLastShownAt);

  Duration? _eligibleGap(DateTime now) => PendantReconnectNudge.eligibleGap(
        hasPairedPendant: PendantAbsence.isPendant(_preferences.btDevice),
        now: now,
        lastConnectedAt: _preferences.pendantOfflineSince,
        lastShownAt: _preferences.pendantReconnectNudgeLastShownAt,
        lastEnrolledAt: _preferences.pendantReconnectNudgeLastEnrolledAt,
        lastDropoffSurfaceDay: _preferences.pendantDropoffSurfaceLastDay,
        lastSyncAlertAt: _preferences.lastSyncAlertTimestamp,
      );

  Future<void> _evaluate(String uid) async {
    if (!_canEvaluate(uid) || widget.pendantConnected) return;
    final nextFlagReadAt = _nextFlagReadAt;
    final beforeRead = DateTime.now();
    if (nextFlagReadAt != null && beforeRead.isBefore(nextFlagReadAt)) return;
    if (_row != null && !_canRestore(beforeRead)) _row = null;
    if (_row == null && _eligibleGap(beforeRead) == null) return;

    _checking = true;
    final generation = _generation;
    bool? enabled;
    try {
      enabled = await widget.readFlag(uid).timeout(const Duration(seconds: 3));
    } catch (_) {
      enabled = null;
    }
    _checking = false;
    if (!mounted) return;
    if (generation != _generation) {
      setState(() {});
      return;
    }
    if (!_canEvaluate(uid)) return;
    if (enabled == null && !_retried) {
      _retried = true;
      _flagRetry = Timer(_flagRetryDelay, () => setState(() => _flagRetry = null));
      return;
    }

    _evaluated = true;
    if (enabled != true) {
      // Throttle definitive off answers and exhausted retries. Never reuse a true answer.
      _row = null;
      _nextFlagReadAt = DateTime.now().add(_flagRefreshInterval);
      return;
    }

    final now = DateTime.now();
    if (_row != null) {
      setState(() {
        if (!_canRestore(now)) _row = null;
        _recheck = false;
      });
      return;
    }
    final gap = widget.pendantConnected ? null : _eligibleGap(now);
    if (gap == null) {
      _evaluated = false;
      return;
    }
    final enrollment = PendantReconnectNudge.enrollment(
      uid: uid,
      now: now,
      gap: gap,
      createdAt: widget.createdAt,
      paying: widget.paying,
    );
    setState(() {
      _offlineSince = _preferences.pendantOfflineSince;
      _presented = false;
      _recheck = false;
      _row = enrollment;
    });
  }

  // Slivers can be built offscreen, or replaced by a higher-priority prompt
  // while the flag is in flight. Neither case is an opportunity in either arm.
  void _onVisible(String uid, PendantReconnectNudgeEligible row) {
    final now = DateTime.now();
    if (_presented || _recheck || !_canEvaluate(uid) || !identical(_row, row) || !_canRestore(now)) return;
    _presented = true;
    _preferences.pendantReconnectNudgeLastEnrolledAt = now.millisecondsSinceEpoch;
    _emit(row);
    if (row.arm == PendantReconnectNudgeEligibleArm.holdout || !PendantAbsence.instance.claimSurfaceToday()) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && identical(_row, row)) setState(() => _row = null);
      });
      return;
    }
    _preferences.pendantReconnectNudgeLastShownAt = now.millisecondsSinceEpoch;
    _emit(row.shown);
  }

  bool _clearRow(PendantReconnectNudgeEligible row) {
    final uid = widget.uid;
    if (!_presented || !_canRestore(DateTime.now()) || !identical(_row, row) || uid == null || !_canEvaluate(uid)) {
      return false;
    }
    setState(() => _row = null);
    return true;
  }

  @override
  Widget build(BuildContext context) {
    final uid = widget.uid;
    if (uid != null &&
        _foreground &&
        _homeVisible &&
        (_row == null || _recheck) &&
        !_evaluated &&
        !_scheduled &&
        !_checking &&
        _flagRetry == null) {
      _scheduled = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        _scheduled = false;
        if (mounted && widget.uid != null) unawaited(_evaluate(widget.uid!));
      });
    }

    final row = _row;
    if (uid == null || row == null || _recheck || !_homeVisible || !_foreground || !_canRestore(DateTime.now())) {
      return const SizedBox.shrink();
    }
    void dismiss() {
      if (_clearRow(row)) _emit(row.dismissed);
    }

    final l10n = context.l10n;
    final since = DateTime.fromMillisecondsSinceEpoch(_offlineSince!);
    final dates = OmiDateFormat.of(context);
    final date = since.year == DateTime.now().year ? dates.monthDay(since) : dates.date(since);
    return HomeRowRenderObserver(
      shouldObserve: () => !_presented,
      onComposited: () => _onVisible(uid, row),
      // A holdout measures the same slot without drawing a reminder.
      child: row.arm == PendantReconnectNudgeEligibleArm.holdout
          ? const SizedBox.square(dimension: 1)
          : HomeRowShell(
              key: const ValueKey('pendant_reconnect_nudge'),
              tile: HomeRowTile(child: Icon(Icons.bluetooth_searching_rounded, size: 20, color: OmiColors.textPrimary)),
              title: l10n.firstCaptureConnectTitle,
              titleMaxLines: null,
              subtitle: l10n.deviceLinkNotConnectedSince(date),
              semanticsHint: l10n.reconnect,
              subtitleMaxLines: null,
              actionTrailing: true,
              onDismiss: dismiss,
              trailing: OmiIconButton(
                key: const ValueKey('pendant_reconnect_nudge_dismiss'),
                label: MaterialLocalizations.of(context).closeButtonTooltip,
                icon: const Icon(Icons.close_rounded, size: 18),
                color: OmiColors.textTertiary,
                onPressed: dismiss,
              ),
              onTap: () {
                if (!_clearRow(row)) return;
                _emit(row.tapped);
                final device = context.read<DeviceProvider>();
                unawaited(device.reconnectSavedDeviceFromUser('pendant_reconnect_nudge').catchError((Object error) {
                  Logger.warning('Home pendant reconnect failed: ${error.runtimeType}');
                }));
                unawaited(routeToPage(context, widget.devicePage));
              },
            ),
    );
  }
}

class HomePendantReconnectNudge extends StatelessWidget {
  const HomePendantReconnectNudge({super.key, required this.homeSelected});

  final bool homeSelected;

  @override
  Widget build(BuildContext context) {
    final (uid, createdAt) = context.select<AuthenticationProvider?, (String?, DateTime?)>((auth) {
      if (auth == null || auth.requiresReauthentication) return (null, null);
      final user = auth.user;
      if (user == null || user.isAnonymous) return (null, null);
      return (user.uid, user.metadata.creationTime);
    });
    final paying = context.select<UsageProvider?, bool?>((usage) => usage?.subscription?.subscription.plan.isPaid);
    final pendantConnected = context.select<DeviceProvider?, bool>(
      (device) => device == null || device.isConnected || PendantAbsence.isPendant(device.connectedDevice),
    );
    return PendantReconnectNudgeRow(
      uid: uid,
      createdAt: createdAt,
      paying: paying,
      homeSelected: homeSelected,
      pendantConnected: pendantConnected,
    );
  }
}
