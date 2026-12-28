// "Have a code?": redeem a fully prepaid Omi Pro code with no card and no checkout.
// Shown while the server offers it: its switch, or any Google Play build (UsageProvider.canRedeemPrepaidCode). No price or payment here.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/paywall/code_check_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

typedef PrepaidCodeRedeem = Future<ApiResult<PrepaidCodeRedemption>> Function(String code);

/// A Shopify order email's claim code (`OMS-XXXX-XXXX-XXXX`), typed instead of opening its link.
bool isShopifyClaimCode(String code) => code.trim().toUpperCase().startsWith('OMS-');

/// Shopify claim codes claim the order's free month; every other code is a prepaid code.
Future<ApiResult<PrepaidCodeRedemption>> redeemOrClaimCode(
  String code, {
  PrepaidCodeRedeem redeem = redeemPrepaidCode,
  PrepaidCodeRedeem claim = claimShopifyGrant,
}) =>
    isShopifyClaimCode(code) ? claim(code.trim()) : redeem(code);

/// The redeem call the entry uses; tests replace it.
@visibleForTesting
PrepaidCodeRedeem prepaidCodeRedeemer = redeemOrClaimCode;

const _lostAnswer = ApiFailure<PrepaidCodeRedemption>(ApiProblem(ApiProblemKind.transport));

/// The server may have taken the code; only the plan or the same code sent again can tell.
bool _answerLost(ApiProblem problem) =>
    const {ApiProblemKind.transport, ApiProblemKind.server, ApiProblemKind.decode}.contains(problem.kind);

/// The code was not looked at, which says nothing about an earlier try of it.
bool _notLookedAt(ApiProblem problem) => const {
      ApiProblemKind.rateLimited,
      ApiProblemKind.authTransient,
      ApiProblemKind.authTerminal
    }.contains(problem.kind);

/// Requests on their way, by account and code.
final _sending = <(UsageProvider, CodeAccount, String), Future<ApiResult<PrepaidCodeRedemption>>>{};

/// Sends [code] once however often it is asked for meanwhile. Until the server answers it is one of
/// [UsageProvider.pendingCodes].
Future<ApiResult<PrepaidCodeRedemption>> sendPrepaidCode(UsageProvider usage, String code) {
  code = code.trim();
  final key = (usage, usage.codeAccount, code);
  return _sending[key] ??= _send(usage, code).whenComplete(() {
    _sending.remove(key);
  });
}

Future<ApiResult<PrepaidCodeRedemption>> _send(UsageProvider usage, String code) async {
  final account = usage.codeAccount;
  final firstTry = usage.addPendingCode(code);
  ApiResult<PrepaidCodeRedemption> result;
  try {
    result = await prepaidCodeRedeemer(code);
  } catch (_) {
    result = _lostAnswer;
  }
  if (account != usage.codeAccount) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
  switch (result) {
    case ApiSuccess<PrepaidCodeRedemption>():
      usage.markCodeAccepted();
    case ApiFailure<PrepaidCodeRedemption>(:final problem):
      if (!_answerLost(problem) && (firstTry || !_notLookedAt(problem))) usage.removePendingCode(code);
  }
  return result;
}

/// How long one question may take before the reader can ask again.
const _recheckWait = Duration(seconds: 15);

/// Asks again about the codes without an answer: the plan first, then the code itself. To the account that sent a code
/// the server repeats its first answer, it never adds a second plan. Returns the last refusal.
Future<ApiProblem?> recheckPendingCodes(UsageProvider usage) async {
  final account = usage.codeAccount;
  Future<void> readPlan() => usage.fetchSubscription(fresh: true).timeout(_recheckWait, onTimeout: () {});
  ApiProblem? refusal;
  await readPlan();
  for (final code in usage.pendingCodes) {
    if (account != usage.codeAccount || !usage.codePending) break;
    final result = await sendPrepaidCode(usage, code).timeout(_recheckWait, onTimeout: () => _lostAnswer);
    if (account != usage.codeAccount) break;
    switch (result) {
      case ApiSuccess<PrepaidCodeRedemption>():
        await readPlan();
        return null;
      case ApiFailure<PrepaidCodeRedemption>(:final problem):
        if (!_answerLost(problem)) refusal = problem;
    }
  }
  return refusal;
}

/// The entry row. [style] lets a page with its own type (the trial paywall) keep its look.
/// [onRedeemed] runs after the sheet closes on a redeemed code, once this page is on top; [onDiscountCode] takes a
/// valid code that is a discount rather than prepaid, for the caller's existing promo-code field.
class PrepaidCodeEntry extends StatelessWidget {
  const PrepaidCodeEntry({
    super.key,
    this.style,
    this.center = false,
    this.onRedeemed,
    this.onDiscountCode,
    this.redeem,
    this.prepaidOnly = false,
  });

  final TextStyle? style;
  final bool center;
  final VoidCallback? onRedeemed;
  final ValueChanged<String>? onDiscountCode;
  final Future<ApiResult<PrepaidCodeRedemption>> Function(String, PrepaidCodeRedeem)? redeem;

  /// Scope the copy to prepaid redemption when the caller has no discount checkout.
  final bool prepaidOnly;

  /// [done] usually pops the page, so it waits while another page (a call) covers it, and never runs once the page has
  /// left or another account signed in. The entry itself may be gone: it hides as soon as the plan is Pro.
  static VoidCallback _whenOnTop(BuildContext context, VoidCallback done) {
    final usage = context.read<UsageProvider>();
    final account = usage.codeAccount;
    final page = ModalRoute.of(context);
    return () async {
      while (account == usage.codeAccount && page != null && page.isActive && !page.isCurrent) {
        await Future<void>.delayed(const Duration(milliseconds: 300));
      }
      if (page?.isActive != false && account == usage.codeAccount) done();
    };
  }

  /// "Checking…" over the page of the entry, which is an offer: left without an answer, the page closes too.
  static VoidCallback _checkCode(BuildContext context, VoidCallback? redeemed) {
    final usage = context.read<UsageProvider>();
    final navigator = Navigator.of(context);
    final page = ModalRoute.of(context);
    return _whenOnTop(context, () async {
      final result = await CodeCheckPage.open(navigator.context, usage);
      if (result == CodeCheckResult.pro) redeemed?.call();
      if (result == CodeCheckResult.left && navigator.mounted && page?.isCurrent == true) navigator.pop();
    });
  }

  @override
  Widget build(BuildContext context) {
    final textStyle = style ?? OmiType.subhead.copyWith(color: OmiColors.textSecondary);
    return Semantics(
      button: true,
      child: InkWell(
        key: const ValueKey('prepaid_code_entry'),
        onTap: () {
          final guardedRedeem = redeem;
          final done = onRedeemed;
          final usage = context.read<UsageProvider>();
          final redeemed = done == null ? null : _whenOnTop(context, done);
          final check = _checkCode(context, redeemed);
          unawaited(() async {
            final unknown = await showPrepaidCodeSheet(
              context,
              onRedeemed: redeemed,
              onDiscountCode: onDiscountCode,
              prepaidOnly: prepaidOnly,
              redeem:
                  guardedRedeem == null ? null : (code) => guardedRedeem(code, (code) => sendPrepaidCode(usage, code)),
            );
            if (unknown) check();
          }());
        },
        borderRadius: OmiRadius.smAll,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 44),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            mainAxisAlignment: center ? MainAxisAlignment.center : MainAxisAlignment.start,
            children: [
              ExcludeSemantics(child: Icon(Icons.redeem_outlined, color: textStyle.color, size: 18)),
              const SizedBox(width: OmiSpacing.xs),
              Flexible(
                child: Text(prepaidOnly ? context.l10n.prepaidCodeOnlyEntry : context.l10n.prepaidCodeEntry,
                    style: textStyle),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Opens the code sheet. [onRedeemed] runs once, after the sheet has closed, when a code sent from it was accepted,
/// however late, and only while the account that sent it is signed in. The opener may be covered or gone by then.
/// [onUnanswered] runs each time the answer to a sent code is lost while the sheet is still open.
///
/// Returns when the sheet is closed. True: a code was sent and it is not known whether it worked (no answer yet, or the
/// connection was lost), so the opener shows [CodeCheckPage].
Future<bool> showPrepaidCodeSheet(
  BuildContext context, {
  VoidCallback? onRedeemed,
  VoidCallback? onUnanswered,
  ValueChanged<String>? onDiscountCode,
  PrepaidCodeRedeem? redeem,
  bool prepaidOnly = false,
}) async {
  final usage = context.read<UsageProvider>();
  final account = usage.codeAccount;
  var closed = false;
  var redeemed = false;
  String? discountCode;

  void tell() {
    if (closed && redeemed && account == usage.codeAccount) onRedeemed?.call();
  }

  Future<ApiResult<PrepaidCodeRedemption>> send(String code) async {
    if (account != usage.codeAccount) {
      return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    }
    final result = await (redeem == null ? sendPrepaidCode(usage, code) : redeem(code));
    if (account != usage.codeAccount) {
      return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    }
    switch (result) {
      case ApiSuccess<PrepaidCodeRedemption>():
        redeemed = true;
        // The payment webhook can finish after the sheet closes.
        unawaited(usage.fetchSubscription(fresh: true));
        Future.delayed(const Duration(seconds: 4), () {
          if (account == usage.codeAccount) unawaited(usage.fetchSubscription(fresh: true));
        });
        tell();
      case ApiFailure<PrepaidCodeRedemption>(:final problem):
        if (_answerLost(problem) && !closed) onUnanswered?.call();
    }
    return result;
  }

  await showOmiSheet<void>(
    context: context,
    title: prepaidOnly ? context.l10n.prepaidCodeOnlyEntry : context.l10n.prepaidCodeTitle,
    builder: (sheetContext) => PrepaidCodeSheet(
      prepaidOnly: prepaidOnly,
      redeem: send,
      onDiscountCode: onDiscountCode == null
          ? null
          : (code) {
              discountCode = code;
              Navigator.of(sheetContext).pop();
            },
    ),
  );
  closed = true;
  tell();
  if (account != usage.codeAccount) return false; // The code and its answer belong to another account.
  final handOff = discountCode;
  if (handOff != null) onDiscountCode?.call(handOff);
  return !redeemed && usage.codePending;
}

/// The refusal as a name for [prepaidCodeText].
String prepaidCodeReason(ApiProblem problem) {
  if (problem.statusCode == 429) return 'rateLimited';
  return switch (problem.detail) {
    'invalid_code' || 'invalid_token' || 'grant_revoked' => 'invalid',
    'code_used' || 'already_claimed' => 'used',
    'code_expired' => 'expired',
    'monthly_only' => 'monthlyOnly',
    'has_plan' => 'hasPlan',
    'not_prepaid' => 'notPrepaid',
    'not_eligible' => 'notEligible',
    _ => 'other',
  };
}

/// What the reader is told for a [prepaidCodeReason].
String prepaidCodeText(AppLocalizations l10n, String reason) =>
    reason == 'monthlyOnly' ? l10n.monthlyProCodeOnly : l10n.prepaidCodeResult(reason);

class PrepaidCodeSheet extends StatefulWidget {
  const PrepaidCodeSheet({
    super.key,
    required this.redeem,
    this.onRedeemed,
    this.onDiscountCode,
    this.prepaidOnly = false,
  });

  final PrepaidCodeRedeem redeem;
  final VoidCallback? onRedeemed;

  /// Set where a discount code has somewhere to go (the plans sheet's promo field) instead of a dead end.
  final ValueChanged<String>? onDiscountCode;
  final bool prepaidOnly;

  @override
  State<PrepaidCodeSheet> createState() => _PrepaidCodeSheetState();
}

class _PrepaidCodeSheetState extends State<PrepaidCodeSheet> {
  final _controller = TextEditingController();
  bool _busy = false;
  String? _errorReason;
  PrepaidCodeRedemption? _redeemed;
  String _text = '';

  @override
  void initState() {
    super.initState();
    // Paste, autofill and programmatic input skip onChanged; the button and error follow the text itself.
    _controller.addListener(() {
      if (_controller.text == _text) return;
      setState(() {
        _text = _controller.text;
        _errorReason = null;
      });
    });
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final code = _controller.text.trim();
    if (_busy || code.isEmpty) return;
    setState(() {
      _busy = true;
      _errorReason = null;
    });
    ApiResult<PrepaidCodeRedemption> result;
    try {
      result = await widget.redeem(code);
    } catch (_) {
      result = const ApiFailure(ApiProblem(ApiProblemKind.transport));
    }
    if (!mounted) return;
    switch (result) {
      case ApiSuccess<PrepaidCodeRedemption>(:final data):
        OmiHaptics.success();
        setState(() {
          _busy = false;
          _redeemed = data;
        });
        widget.onRedeemed?.call();
      case ApiFailure<PrepaidCodeRedemption>(:final problem):
        final reason = prepaidCodeReason(problem);
        final handOff = widget.onDiscountCode;
        if (reason == 'notPrepaid' && handOff != null) {
          handOff(code);
          return;
        }
        setState(() {
          _busy = false;
          _errorReason = reason;
        });
    }
  }

  @override
  Widget build(BuildContext context) => SingleChildScrollView(child: _content(context));

  Widget _content(BuildContext context) {
    final l10n = context.l10n;
    final redeemed = _redeemed;
    if (redeemed != null) {
      final date = OmiDateFormat.of(context).date(redeemed.endsAt);
      return Padding(
        key: const ValueKey('prepaid_code_success'),
        padding: const EdgeInsets.only(bottom: OmiSpacing.lg),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const SizedBox(height: OmiSpacing.sm),
          ExcludeSemantics(child: Icon(Icons.check_circle_outline, color: OmiColors.success, size: 40)),
          const SizedBox(height: OmiSpacing.sm),
          Semantics(
            liveRegion: true,
            child: Text(l10n.prepaidCodeRedeemed, style: OmiType.headline, textAlign: TextAlign.center),
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            l10n.yourPlanEndsOn(redeemed.plan, date),
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: OmiSpacing.lg),
          OmiButton(
            key: const ValueKey('prepaid_code_done'),
            label: l10n.done,
            expand: true,
            onPressed: () => Navigator.of(context).maybePop(),
          ),
        ]),
      );
    }
    OutlineInputBorder border(Color color) =>
        OutlineInputBorder(borderRadius: OmiRadius.mdAll, borderSide: BorderSide(color: color));
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.lg),
      child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        TextField(
          key: const ValueKey('prepaid_code_field'),
          controller: _controller,
          autofocus: true,
          enabled: !_busy,
          autocorrect: false,
          enableSuggestions: false,
          textCapitalization: TextCapitalization.characters,
          textInputAction: TextInputAction.done,
          onSubmitted: (_) => _submit(),
          style: OmiType.callout,
          decoration: InputDecoration(
            hintText: l10n.prepaidCodeFieldHint,
            hintStyle: OmiType.subhead.copyWith(color: OmiColors.textTertiary),
            filled: true,
            fillColor: OmiColors.surface2,
            border: border(OmiColors.border),
            enabledBorder: border(OmiColors.border),
            focusedBorder: border(OmiColors.accent),
            errorBorder: border(OmiColors.danger),
            focusedErrorBorder: border(OmiColors.danger),
            errorText: switch (_errorReason) {
              null => null,
              'notPrepaid' when widget.prepaidOnly => l10n.prepaidCodeOnlyDiscountError,
              final reason => prepaidCodeText(l10n, reason),
            },
            errorMaxLines: 4,
            contentPadding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: 14),
          ),
        ),
        const SizedBox(height: OmiSpacing.md),
        OmiButton(
          key: const ValueKey('prepaid_code_redeem'),
          label: l10n.prepaidCodeRedeem,
          expand: true,
          isLoading: _busy,
          onPressed: _busy || _controller.text.trim().isEmpty ? null : _submit,
        ),
      ]),
    );
  }
}
