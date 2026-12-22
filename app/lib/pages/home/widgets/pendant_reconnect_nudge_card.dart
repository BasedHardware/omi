// Owns the EXP-005 Home card and its foreground evaluation. A foreground
// opportunity can claim the card once, only after an authenticated flag read.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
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
import 'package:omi/utils/other/temp.dart';

class PendantReconnectNudgeCard extends StatefulWidget {
  const PendantReconnectNudgeCard({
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
  State<PendantReconnectNudgeCard> createState() => _PendantReconnectNudgeCardState();
}

class _PendantReconnectNudgeCardState extends State<PendantReconnectNudgeCard> with WidgetsBindingObserver {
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
  int? _shownForGap;

  int _generation = 0;
  PendantReconnectNudgeEligible? _card;

  bool get _foreground => WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed;
  bool get _homeVisible => widget.homeSelected && _routeCurrent;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _deviceChanges = _preferences.accountBtDeviceChanges.listen((_) {
      setState(() {
        if (!_stillOffline) _card = null;
        _resetEvaluation();
      });
    });
  }

  @override
  void didUpdateWidget(PendantReconnectNudgeCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    final uidChanged = oldWidget.uid != widget.uid;
    if (uidChanged) _nextFlagReadAt = null;
    if (uidChanged || widget.pendantConnected) _card = null;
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
      _recheck = _card != null;
      _resetEvaluation();
    });
  }

  void _resetEvaluation() {
    if (_card != null && !_recheck) return;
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
      _shownForGap == _preferences.pendantOfflineSince;

  bool _canRestore(DateTime now) =>
      _stillOffline &&
      PendantReconnectNudge.localDay(now) == _preferences.pendantDropoffSurfaceLastDay &&
      _preferences.lastSyncAlertTimestamp < _preferences.pendantReconnectNudgeLastShownAt;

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
    if (_card != null && !_canRestore(beforeRead)) _card = null;
    if (_card == null && _eligibleGap(beforeRead) == null) return;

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
      _card = null;
      _nextFlagReadAt = DateTime.now().add(_flagRefreshInterval);
      return;
    }

    final now = DateTime.now();
    if (_card != null) {
      setState(() {
        if (!_canRestore(now)) _card = null;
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
    _preferences.pendantReconnectNudgeLastEnrolledAt = now.millisecondsSinceEpoch;
    _emit(enrollment);
    if (enrollment.arm == PendantReconnectNudgeEligibleArm.holdout) return;

    if (!PendantAbsence.instance.claimSurfaceToday()) return;
    _shownForGap = _preferences.pendantOfflineSince;
    _recheck = false;
    _preferences.pendantReconnectNudgeLastShownAt = now.millisecondsSinceEpoch;
    setState(() => _card = enrollment);
    _emit(enrollment.shown);
  }

  bool _clearCard(PendantReconnectNudgeEligible card) {
    final uid = widget.uid;
    if (!_canRestore(DateTime.now()) || !identical(_card, card) || uid == null || !_canEvaluate(uid)) return false;
    setState(() => _card = null);
    return true;
  }

  @override
  Widget build(BuildContext context) {
    final uid = widget.uid;
    if (uid != null &&
        _foreground &&
        _homeVisible &&
        (_card == null || _recheck) &&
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

    final card = _card;
    if (card == null || _recheck || !_homeVisible || !_foreground || !_canRestore(DateTime.now())) {
      return const SizedBox.shrink();
    }
    final l10n = context.l10n;
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, OmiSpacing.sm),
      child: DecoratedBox(
        key: const ValueKey('pendant_reconnect_nudge'),
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
        child: Padding(
          padding: const EdgeInsetsDirectional.fromSTEB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.xs, OmiSpacing.sm),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const SizedBox(height: OmiSpacing.sm),
                    Text(l10n.pendantReconnectNudgeTitle, style: OmiType.headline),
                    const SizedBox(height: OmiSpacing.xs),
                    Text(l10n.pendantReconnectNudgeBody,
                        style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                    const SizedBox(height: OmiSpacing.xs),
                    OmiButton(
                      key: const ValueKey('pendant_reconnect_nudge_action'),
                      label: l10n.pendantReconnectNudgeAction,
                      size: OmiButtonSize.compact,
                      maxLines: 2,
                      onPressed: () {
                        if (!_clearCard(card)) return;
                        _emit(card.tapped);
                        unawaited(routeToPage(context, widget.devicePage));
                      },
                    ),
                  ],
                ),
              ),
              IconButton(
                key: const ValueKey('pendant_reconnect_nudge_dismiss'),
                tooltip: l10n.dismiss,
                color: OmiColors.textSecondary,
                icon: const Icon(Icons.close, size: 20),
                onPressed: () {
                  if (_clearCard(card)) _emit(card.dismissed);
                },
              ),
            ],
          ),
        ),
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
    return PendantReconnectNudgeCard(
      uid: uid,
      createdAt: createdAt,
      paying: paying,
      homeSelected: homeSelected,
      pendantConnected: pendantConnected,
    );
  }
}
