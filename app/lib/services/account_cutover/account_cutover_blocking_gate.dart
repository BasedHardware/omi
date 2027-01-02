/// Fail-closed force-upgrade / migration-maintenance surface for account cutover.
/// Does not construct product children while blocked.
///
/// LIFECYCLE: permanent
library;

import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/services/account_cutover/account_cutover_gate.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/services/connectivity_service.dart';
import 'package:omi/startup/launch_shell.dart';
import 'package:omi/startup_auth.dart';
import 'package:omi/utils/l10n_extensions.dart';

class AccountCutoverBlockingGate extends StatefulWidget {
  const AccountCutoverBlockingGate({super.key, this.productBuilder, this.child, this.connectionChanges})
      : assert(productBuilder != null || child != null, 'productBuilder or child is required');

  /// Preferred: built only while product traffic is allowed.
  final WidgetBuilder? productBuilder;

  /// Legacy child slot; still only mounted while product traffic is allowed.
  final Widget? child;
  final Stream<bool>? connectionChanges;

  static final Uri _appStoreUrl = Uri.parse('https://apps.apple.com/app/id6502156163');
  static final Uri _playStoreUrl = Uri.parse('https://play.google.com/store/apps/details?id=com.friend.ios');

  @override
  State<AccountCutoverBlockingGate> createState() => _AccountCutoverBlockingGateState();
}

class _AccountCutoverBlockingGateState extends State<AccountCutoverBlockingGate> {
  late StreamSubscription<bool> _connectionSubscription;

  // While a fence is on screen, nothing else in the app re-fetches the cutover
  // control (product traffic is blocked). Poll even without a connectivity
  // or lifecycle event so a fence caused by
  // a transient control-plane outage lifts on its own — and a real migration
  // fence lifts as soon as the migration completes.
  Timer? _fenceRefreshTimer;
  bool _refreshInFlight = false;
  bool _pendingReconnectRefresh = false;

  static const _fenceRefreshInterval = Duration(seconds: 30);

  Future<void> _refreshFence() async {
    if (_refreshInFlight) {
      _pendingReconnectRefresh = true;
      return;
    }
    _refreshInFlight = true;
    try {
      await AccountCutoverRuntime.instance.refresh();
    } finally {
      _refreshInFlight = false;
      if (_pendingReconnectRefresh) {
        _pendingReconnectRefresh = false;
        if (mounted && AccountCutoverRuntime.instance.decision != AccountCutoverGateDecision.allowProductTraffic) {
          unawaited(_refreshFence());
        }
      }
    }
  }

  void _syncFenceRefreshTimer(bool fenceVisible) {
    if (fenceVisible && _fenceRefreshTimer == null) {
      _fenceRefreshTimer = Timer.periodic(_fenceRefreshInterval, (_) => unawaited(_refreshFence()));
    } else if (!fenceVisible && _fenceRefreshTimer != null) {
      _fenceRefreshTimer!.cancel();
      _fenceRefreshTimer = null;
    }
  }

  @override
  void initState() {
    super.initState();
    AccountCutoverRuntime.instance.addListener(_uncoverConfirmedFence);
    _listenForReconnect();
  }

  @override
  void didUpdateWidget(AccountCutoverBlockingGate oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.connectionChanges != oldWidget.connectionChanges) {
      unawaited(_connectionSubscription.cancel());
      _listenForReconnect();
    }
  }

  void _listenForReconnect() {
    _connectionSubscription =
        (widget.connectionChanges ?? ConnectivityService().onConnectionChange).listen((connected) {
      if (connected && AccountCutoverRuntime.instance.decision != AccountCutoverGateDecision.allowProductTraffic) {
        unawaited(_refreshFence());
      }
    });
  }

  /// A page opened over the product would cover the server's own fence. One this client made up for a
  /// lost answer clears by itself, so what the reader has open stays.
  void _uncoverConfirmedFence() {
    final reason = AccountCutoverRuntime.instance.blockingReason;
    if (reason == AccountCutoverBlockingReason.confirmedMigration ||
        reason == AccountCutoverBlockingReason.forceUpgrade) {
      Navigator.maybeOf(context)?.popUntil((route) => route.isFirst);
    }
  }

  @override
  void dispose() {
    unawaited(_connectionSubscription.cancel());
    AccountCutoverRuntime.instance.removeListener(_uncoverConfirmedFence);
    _fenceRefreshTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: AccountCutoverRuntime.instance,
      builder: (context, _) {
        final runtime = AccountCutoverRuntime.instance;
        final decision = runtime.decision;
        final fenceVisible = decision != AccountCutoverGateDecision.allowProductTraffic;
        _syncFenceRefreshTimer(fenceVisible);
        if (!fenceVisible) {
          return widget.productBuilder?.call(context) ?? widget.child!;
        }

        if (runtime.blockingReason == AccountCutoverBlockingReason.checkingStatus) {
          // Asks anew even while an earlier question is still out: the newest answer decides. It replaces
          // that question, so it needs the same limit.
          return LaunchWaiting(
            onRetry: () => unawaited(AccountCutoverRuntime.instance.refresh(waitAtMost: startupAuthTimeout)),
          );
        }

        return AccountCutoverBlockingView(
          blockingReason: runtime.blockingReason,
          strandedNewData: runtime.control.strandedNewData,
          appStoreUrl: AccountCutoverBlockingGate._appStoreUrl,
          playStoreUrl: AccountCutoverBlockingGate._playStoreUrl,
          onRetry: () => unawaited(_refreshFence()),
          // An unconfirmed fence after the server had allowed the owner keeps
          // a manual way back to that last authoritative projection. A fence
          // the server itself decided — or one with no server allow to return
          // to — does not.
          onSkipUnresolvedFence: runtime.canSkipUnresolvedFence ? runtime.skipUnresolvedFence : null,
        );
      },
    );
  }
}

class AccountCutoverBlockingView extends StatelessWidget {
  const AccountCutoverBlockingView({
    super.key,
    required this.blockingReason,
    required this.strandedNewData,
    required this.appStoreUrl,
    required this.playStoreUrl,
    this.onRetry,
    this.onSkipUnresolvedFence,
  });

  final AccountCutoverBlockingReason blockingReason;
  final bool strandedNewData;
  final Uri appStoreUrl;
  final Uri playStoreUrl;
  final VoidCallback? onRetry;

  /// Non-null only while this client synthesized the fence and the server had
  /// authoritatively allowed the owner. Pressing it returns to that last
  /// authoritative projection for this session.
  final VoidCallback? onSkipUnresolvedFence;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final forceUpgrade = blockingReason == AccountCutoverBlockingReason.forceUpgrade;
    final retryable = blockingReason == AccountCutoverBlockingReason.connectionUnavailable ||
        blockingReason == AccountCutoverBlockingReason.controlUnavailable;
    final (title, message, icon) = switch (blockingReason) {
      AccountCutoverBlockingReason.forceUpgrade => (
          l10n.accountCutoverUpdateRequiredTitle,
          l10n.accountCutoverUpdateRequiredMessage,
          Icons.system_update,
        ),
      AccountCutoverBlockingReason.confirmedMigration => (
          l10n.accountCutoverMigrationInProgressTitle,
          strandedNewData ? l10n.accountCutoverMigrationRollbackMessage : l10n.accountCutoverMigrationInProgressMessage,
          Icons.hourglass_top,
        ),
      AccountCutoverBlockingReason.checkingStatus => (l10n.loading, l10n.pleaseWait, Icons.sync),
      AccountCutoverBlockingReason.connectionUnavailable => (
          l10n.noInternetConnection,
          l10n.pleaseCheckInternetConnectionAndTryAgain,
          Icons.cloud_off_outlined,
        ),
      AccountCutoverBlockingReason.controlUnavailable || AccountCutoverBlockingReason.none => (
          l10n.connectionError,
          l10n.somethingWentWrong,
          Icons.sync_problem_outlined,
        ),
    };

    return Semantics(
      container: true,
      explicitChildNodes: true,
      label: '$title. $message',
      child: Material(
        color: Colors.black,
        child: SafeArea(
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 360),
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(icon, color: Colors.white, size: 36),
                    const SizedBox(height: 16),
                    Text(
                      title,
                      textAlign: TextAlign.center,
                      style: const TextStyle(color: Colors.white, fontSize: 22, fontWeight: FontWeight.w600),
                    ),
                    const SizedBox(height: 12),
                    Text(
                      message,
                      textAlign: TextAlign.center,
                      style: TextStyle(color: Colors.white.withValues(alpha: 0.72), fontSize: 15, height: 1.35),
                    ),
                    if (forceUpgrade) ...[
                      const SizedBox(height: 20),
                      FilledButton(
                        onPressed: () async {
                          final url = Platform.isIOS ? appStoreUrl : playStoreUrl;
                          await launchUrl(url, mode: LaunchMode.externalApplication);
                        },
                        child: Text(l10n.accountCutoverOpenStore),
                      ),
                    ] else if (retryable) ...[
                      const SizedBox(height: 20),
                      FilledButton(onPressed: onRetry, child: Text(l10n.retry)),
                    ],
                    if (!forceUpgrade && onSkipUnresolvedFence != null) ...[
                      const SizedBox(height: 20),
                      TextButton(
                        onPressed: onSkipUnresolvedFence,
                        child: Text(l10n.continueAction, style: const TextStyle(color: Colors.white70)),
                      ),
                    ],
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
