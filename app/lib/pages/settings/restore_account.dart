import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/auth/put_off_deletion.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/utils/auth/settle_deleted_account.dart';
import 'package:omi/utils/auth/deletion_answer.dart';

class RestoreAccount extends StatefulWidget {
  const RestoreAccount({
    super.key,
    required this.status,
    required this.onRestored,
    required this.onFinished,
    this.askAgain,
    this.restore,
    this.finish,
    this.phone,
  });

  final AccountDeletionStatus status;
  final VoidCallback onRestored;
  final VoidCallback onFinished;

  /// Asks the server again while a deletion waits for it. The answer may only change the page while it is `idle`.
  final Future<void> Function(bool Function() idle)? askAgain;
  final Future<ApiResult<bool>> Function()? restore;
  final Future<ApiResult<bool>> Function()? finish;
  @visibleForTesting
  final LocalWalSync? phone;

  @override
  State<RestoreAccount> createState() => _RestoreAccountState();
}

class _RestoreAccountState extends State<RestoreAccount> {
  bool _busy = false;
  bool? _restoring; // Which of the two is under way.
  bool _left = false;
  bool _confirmFinish = false;
  bool _notUploaded = false;

  /// Nothing the person asked for is under way or done, and no question to them is open.
  bool _idle() => mounted && !_busy && !_left && (ModalRoute.of(context)?.isCurrent ?? true);

  Future<void> _askAgain() async {
    if (_idle()) await widget.askAgain?.call(_idle);
  }

  Future<void> _act(bool restoring) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _restoring = restoring;
    });
    AccountToDelete asked = (uid: '', signIn: 0);
    // The page speaks only to the account that asked, and that one can be gone when the answer comes.
    bool stillHere() => mounted && !accountToDeleteReplaced(asked);
    try {
      asked = accountToDelete();
      final token = restoring ? '' : await tokenToDelete();
      if (accountToDelete().uid != asked.uid) return;
      asked = accountToDelete(); // Getting the token can be what makes this sign-in known.
      // From here the server's word decides about recordings, also if the app closes before it has used the answer.
      if (restoring) {
        await chooseToRestore();
        await endUnfinishedDeletion(asked.uid);
      }
      final result = restoring
          ? await (widget.restore ?? const AccountDeletionApi().restore)()
          : await (widget.finish ?? const AccountDeletionApi().finishDeleting)();
      if (!mounted) return;
      if (result case ApiSuccess<bool>(data: true)) {
        if (restoring) {
          // An answer to an earlier sign-in must not end what the current one has asked for.
          if (accountToDelete() != asked) return;
          AuthService.instance.accountReturned(asked.uid);
          final restored = accountToDelete();
          await settleDeletedAccount(asked.uid, AccountStanding.active, phone: widget.phone);
          if (mounted && accountToDelete() == restored) {
            _left = true;
            widget.onRestored();
          }
        } else {
          await clearFinishedDeletion(context, asked, token: token);
          if (stillHere()) {
            _left = true;
            widget.onFinished();
          }
        }
      } else if (mounted && stillHere()) {
        OmiFeedback.error(context, restoring ? context.l10n.somethingWentWrong : context.l10n.deleteAccountFailed);
      }
    } catch (_) {
      if (mounted && stillHere()) {
        OmiFeedback.error(context, restoring ? context.l10n.somethingWentWrong : context.l10n.deleteAccountFailed);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _signOut() async {
    setState(() {
      _busy = true;
      _restoring = null;
    });
    try {
      await confirmAndSignOut(context);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _offerToFinish() async {
    try {
      _notUploaded = await hasRecordingsNotUploaded();
      if (mounted) setState(() => _confirmFinish = true);
    } catch (_) {
      // Erasing is not offered to somebody who can't be told what it loses.
      if (!mounted) return;
      OmiFeedback.error(
        context,
        context.l10n.somethingWentWrong,
        actionLabel: context.l10n.tryAgain,
        onAction: _offerToFinish,
      );
    }
  }

  void _confirmFinishDeleting() {
    final label = context.l10n.deleteFinishNowButton;
    _showFinishConfirmation().catchError((Object error, StackTrace stack) {
      OmiButton.reportOnPressedError(error, stack, label: label);
    });
  }

  Future<void> _showFinishConfirmation() async {
    if (_busy) return;
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.deleteFinishNowTitle,
      message: [
        l10n.deleteFinishNowWarning,
        if (_notUploaded) '${l10n.storageNotUploadedTitle}\n${l10n.storageNotUploadedWarning}',
      ].join('\n\n'),
      confirmLabel: context.l10n.deleteFinishNowButton,
      destructive: true,
    );
    if (confirmed && mounted) await _act(false);
  }

  @override
  Widget build(BuildContext context) {
    final remaining = widget.status.restoreDaysRemainingAt(DateTime.now());
    final page = Scaffold(
      backgroundColor: OmiColors.surface0,
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(OmiSpacing.xl),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // All text scrolls, so large text can't push the buttons off a small screen.
              Expanded(
                child: ListView(
                  children: [
                    const SizedBox(height: OmiSpacing.xl),
                    Text(context.l10n.deleteRestoreTitle, style: OmiType.title2),
                    const SizedBox(height: OmiSpacing.sm),
                    Text(context.l10n.deleteRestoreSubtitle,
                        style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
                    const SizedBox(height: OmiSpacing.lg),
                    OmiSettingsGroup(children: [
                      OmiSettingsRow(title: context.l10n.deleteRestoreKeepData),
                      OmiSettingsRow(title: context.l10n.deleteRestoreBillingNotice),
                    ]),
                    const SizedBox(height: OmiSpacing.md),
                    if (remaining.available) ...[
                      Text(
                        remaining.days == 0
                            ? context.l10n.deleteRestoreLessThanDayRemaining
                            : context.l10n.deleteRestoreDaysRemaining(remaining.days),
                        style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                      ),
                    ],
                  ],
                ),
              ),
              OmiButton(
                key: const Key('restore_my_account'),
                label: context.l10n.deleteRestoreButton,
                maxLines: 3,
                expand: true,
                isLoading: _busy && _restoring == true,
                onPressed: _busy ? null : () => _act(true),
              ),
              const SizedBox(height: OmiSpacing.xs),
              if (_confirmFinish)
                OmiButton.destructive(
                  key: const Key('finish_deleting_confirm'),
                  isLoading: _busy && _restoring == false,
                  label: context.l10n.deleteFinishNowButton,
                  maxLines: 3,
                  expand: true,
                  onPressed: _busy ? null : _confirmFinishDeleting,
                )
              else
                OmiButton.secondary(
                  key: const Key('finish_deleting'),
                  label: context.l10n.deleteFinishButton,
                  maxLines: 3,
                  expand: true,
                  onPressed: _busy ? null : _offerToFinish,
                ),
              // The server can refuse both, for example while it holds the deletion.
              if (widget.status.standing != AccountStanding.deleting) ...[
                const SizedBox(height: OmiSpacing.xs),
                OmiButton.tertiary(
                  key: const Key('restore_page_sign_out'),
                  label: context.l10n.signOut,
                  expand: true,
                  onPressed: _busy ? null : _signOut,
                ),
              ],
            ],
          ),
        ),
      ),
    );
    return AskAboutPutOffDeletion(ask: _askAgain, child: page);
  }
}

/// Construct product widgets only after status is known. Older endpoints are
/// supported, while network failures remain retryable rather than masquerading as active accounts.
class AccountDeletionGate extends StatefulWidget {
  const AccountDeletionGate(
      {super.key,
      required this.check,
      required this.productBuilder,
      required this.onFinished,
      required this.onRestored});
  final Future<ApiResult<AccountDeletionStatus>> Function({bool refresh}) check;
  final WidgetBuilder productBuilder;
  final VoidCallback onFinished;
  final VoidCallback onRestored;

  @override
  State<AccountDeletionGate> createState() => _AccountDeletionGateState();
}

class _AccountDeletionGateState extends State<AccountDeletionGate> {
  late Future<ApiResult<AccountDeletionStatus>> _status;
  Future<ApiResult<AccountDeletionStatus>>? _following;
  final _restorePage = GlobalKey<_RestoreAccountState>();

  /// The last check on this screen kept the product closed, so the shell behind it never finished starting.
  bool _blocked = false;

  /// Whether the person is doing something on the restore page. An answer that comes meanwhile must not replace it:
  /// it would finish the deletion while the account is being restored.
  bool get _restorePageInUse => !(_restorePage.currentState?._idle() ?? true);

  @override
  void initState() {
    super.initState();
    _show(widget.check());
  }

  @override
  void didUpdateWidget(AccountDeletionGate oldWidget) {
    super.didUpdateWidget(oldWidget);
    unawaited(_followLatest());
  }

  void _show(Future<ApiResult<AccountDeletionStatus>> status) {
    _status = status;
    _following = null;
    unawaited(status.then((result) {
      if (identical(status, _status)) _blocked = !_admits(result);
    }));
  }

  static bool _admits(ApiResult<AccountDeletionStatus> result) =>
      result is ApiSuccess<AccountDeletionStatus> && opensAccount(result.data);

  /// This account may have been checked again while the screen was open. The later answer replaces the one
  /// shown; a later check without an answer changes nothing.
  Future<void> _followLatest() async {
    final latest = widget.check();
    if (identical(latest, _status) || identical(latest, _following)) return;
    _following = latest;
    final result = await latest;
    if (!mounted || !identical(latest, _following)) return;
    if (result is! ApiSuccess<AccountDeletionStatus> || _restorePageInUse) {
      _following = null;
      return;
    }
    final restart = _blocked && _admits(result);
    // A page opened over the product would cover the restore screen.
    if (!_admits(result) && !_blocked) Navigator.of(context).popUntil((route) => route.isFirst);
    setState(() => _show(latest));
    if (restart) widget.onRestored();
  }

  /// Unlike [_retry] it leaves the page as it is when there is no answer.
  Future<void> _askAgain(bool Function() idle) async {
    final next = widget.check(refresh: true);
    final result = await next;
    // [_followLatest] can have shown this answer already.
    if (!mounted || identical(next, _status) || !idle() || result is! ApiSuccess<AccountDeletionStatus>) return;
    setState(() => _show(next));
    if (_admits(result)) widget.onRestored();
  }

  Future<void> _retry() async {
    final next = widget.check(refresh: true);
    setState(() => _show(next));
    final result = await next;
    if (!mounted) return;
    // Restart shell initialization too: its first attempt may have stopped
    // behind the unavailable status, before loading any product providers.
    if (result case ApiSuccess<AccountDeletionStatus>(data: final status) when opensAccount(status)) {
      widget.onRestored();
    }
  }

  @override
  Widget build(BuildContext context) => FutureBuilder<ApiResult<AccountDeletionStatus>>(
        future: _status,
        builder: (context, snapshot) {
          final result = snapshot.data;
          if (result case ApiSuccess<AccountDeletionStatus>(:final data)) {
            // Asked here too: "Restore my account" can be tapped before this answer is drawn.
            if (confirmsPutOffDeletion(data) && !_restorePageInUse) {
              return FinishPutOffDeletion(checkAgain: _retry, onFinished: widget.onFinished);
            }
            if (opensAccount(data)) return widget.productBuilder(context);
            return RestoreAccount(
              key: _restorePage,
              status: data,
              onRestored: () {
                _show(widget.check(refresh: true));
                widget.onRestored();
              },
              onFinished: widget.onFinished,
              askAgain: _askAgain,
            );
          }
          return Scaffold(
            backgroundColor: OmiColors.surface0,
            body: snapshot.connectionState != ConnectionState.done
                ? const OmiLoadingState()
                : AskAboutPutOffDeletion(
                    ask: _retry,
                    child: OmiErrorState(
                      key: const Key('deletion_status_retry'),
                      message: context.l10n.somethingWentWrong,
                      onRetry: _retry,
                    ),
                  ),
          );
        },
      );
}
