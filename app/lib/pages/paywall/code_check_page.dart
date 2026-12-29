// Owns the "Checking…" page shown in place of an offer while a sent Omi Pro code has no answer.
// It never shows a price or starts a purchase, and it can always be left.
import 'dart:async';

import 'package:flutter/cupertino.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// [pro]: the code worked. [refused]: the server said no, so offers go on as usual. [left]: still not known.
enum CodeCheckResult { pro, refused, left }

/// "Checking…" in place of an offer while a sent code has no answer ([UsageProvider.codePending]): a purchase could
/// otherwise be made on top of the plan the code is about to bring. It asks by itself, can be asked again and can always
/// be left.
class CodeCheckPage extends StatefulWidget {
  const CodeCheckPage({super.key, required this.usage});
  final UsageProvider usage;

  static Future<CodeCheckResult> open(BuildContext context, UsageProvider usage, {bool overSuperwall = false}) async {
    final page = CodeCheckPage(usage: usage);
    final result = await (overSuperwall && defaultTargetPlatform == TargetPlatform.iOS
        ? Navigator.of(context).push(_OverSuperwallRoute(page))
        : routeToPage(context, page));
    return result is CodeCheckResult ? result : CodeCheckResult.left;
  }

  /// For a reader who asked for a plan: true when none may open now. The check opens in its place.
  static Future<bool> holdsOffer(BuildContext context) async {
    final usage = context.read<UsageProvider>();
    return usage.codePending && await open(context, usage) != CodeCheckResult.refused;
  }

  @override
  State<CodeCheckPage> createState() => _CodeCheckPageState();
}

/// Keeps the Superwall page below on stage. The plugin reloads its view when an opaque route covers it: the reader's
/// place in it is lost and the SDK counts another presentation.
class _OverSuperwallRoute extends PageRoute<Object?> with CupertinoRouteTransitionMixin<Object?> {
  _OverSuperwallRoute(this.page);
  final Widget page;

  @override
  String? get title => null;

  @override
  bool get maintainState => true;

  @override
  bool get opaque => false;

  @override
  Widget buildContent(BuildContext context) => page;
}

class _CodeCheckPageState extends State<CodeCheckPage> {
  late final UsageProvider _usage = widget.usage;
  late final CodeAccount _account = _usage.codeAccount;
  bool _checking = true;
  bool _closed = false;

  @override
  void initState() {
    super.initState();
    _usage.addListener(_planChanged);
    WidgetsBinding.instance.addPostFrameCallback((_) => _check());
  }

  @override
  void dispose() {
    _usage.removeListener(_planChanged);
    super.dispose();
  }

  /// Another account, or a plan that is Pro, ends the check whatever the server said to the code.
  bool _settled() {
    if (_account != _usage.codeAccount) {
      _close(CodeCheckResult.left);
    } else if (_usage.hasActivePlan || _usage.codeAccepted) {
      _close(CodeCheckResult.pro);
    } else {
      return false;
    }
    return true;
  }

  /// The plan can also arrive by itself, and the account can change under this page.
  void _planChanged() {
    if (_settled()) return;
    if (!_checking && !_usage.codePending) _close(CodeCheckResult.refused);
  }

  Future<void> _check() async {
    if (!mounted || _closed || _settled()) return;
    if (!_checking) setState(() => _checking = true);
    final refusal = await recheckPendingCodes(_usage);
    if (!mounted || _closed || _settled()) return;
    if (!_usage.codePending) {
      if (refusal != null) OmiFeedback.error(context, context.l10n.prepaidCodeResult(prepaidCodeReason(refusal)));
      return _close(CodeCheckResult.refused);
    }
    setState(() => _checking = false);
  }

  /// Closes this page and never one that opened over it (a call).
  void _close(CodeCheckResult result) {
    final route = ModalRoute.of(context);
    if (_closed || route == null || !route.isActive) return;
    _closed = true;
    route.isCurrent ? Navigator.of(context).pop(result) : Navigator.of(context).removeRoute(route, result);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Scaffold(
      key: const ValueKey('code_check'),
      backgroundColor: OmiColors.surface0,
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(OmiSpacing.lg),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Text(l10n.prepaidCodeTitle, style: OmiType.headline, textAlign: TextAlign.center),
              const SizedBox(height: OmiSpacing.lg),
              if (_checking)
                OmiSpinner(label: l10n.pairingDeviceChecking)
              else
                Text(
                  l10n.prepaidCodeResult('other'),
                  style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                  textAlign: TextAlign.center,
                ),
              const SizedBox(height: OmiSpacing.lg),
              if (!_checking) ...[
                OmiButton(
                  key: const ValueKey('code_check_retry'),
                  label: l10n.tryAgain,
                  expand: true,
                  onPressed: () => unawaited(_check()),
                ),
                const SizedBox(height: OmiSpacing.sm),
              ],
              OmiButton(
                key: const ValueKey('code_check_leave'),
                label: l10n.notNow,
                variant: OmiButtonVariant.tertiary,
                expand: true,
                onPressed: () => _close(CodeCheckResult.left),
              ),
            ]),
          ),
        ),
      ),
    );
  }
}
