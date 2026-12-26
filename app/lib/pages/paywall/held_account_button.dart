import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/delete_account.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// "Account", in the corner of a paywall that holds its reader (`PaywallHold`). Settings is behind
/// Home, which they cannot reach yet, so signing out and deleting the account are here.
class HeldAccountButton extends StatelessWidget {
  const HeldAccountButton({super.key, required this.onSignOut, required this.onAction});

  /// The reader confirmed signing out.
  final VoidCallback onSignOut;

  /// Counts "Account" opened, sign-out confirmed and Delete Account opened, each on its own.
  final ValueChanged<SuperwallPaywallActionAction> onAction;

  // The paywalls are always light, and this matches the Restore label across from it.
  static final _color = Colors.black.withValues(alpha: 0.38);

  Future<void> _signOut(BuildContext context) async {
    if (!await confirmSignOut(context)) return;
    onAction(SuperwallPaywallActionAction.accountSignOut);
    onSignOut();
  }

  void _open(BuildContext context) {
    final l10n = context.l10n;
    // The hold can end while the sheet is open, and this button goes with it.
    final page = Navigator.of(context).context;
    final email = SharedPreferencesUtil().email;
    // A second touch while the sheet closes would close the paywall under it.
    bool close(BuildContext sheet) {
      if (ModalRoute.of(sheet)?.isCurrent != true) return false;
      Navigator.of(sheet).pop();
      return true;
    }

    onAction(SuperwallPaywallActionAction.accountOpened);
    unawaited(showOmiSheet<void>(
      context: context,
      title: l10n.account,
      builder: (sheet) => OmiSettingsGroup(children: [
        // Which account this is, before it is left or deleted.
        if (email.isNotEmpty)
          OmiSettingsRow(
            key: const Key('held_account_email'),
            leading: const Icon(Icons.person_outline),
            title: l10n.email,
            subtitle: email,
          ),
        OmiSettingsRow(
          key: const Key('held_account_sign_out'),
          leading: const Icon(Icons.logout),
          title: l10n.signOut,
          showChevron: false,
          onTap: () {
            if (!close(sheet)) return;
            unawaited(_signOut(page));
          },
        ),
        OmiSettingsRow(
          key: const Key('held_account_delete'),
          leading: const Icon(Icons.delete_outline),
          title: l10n.deleteAccount,
          isDestructive: true,
          showChevron: false,
          onTap: () {
            if (!close(sheet)) return;
            onAction(SuperwallPaywallActionAction.accountDelete);
            PlatformManager.instance.analytics.pageOpened('Profile Delete Account Dialog');
            unawaited(routeOverSuperwall(page, const DeleteAccount(overSuperwall: true)));
          },
        ),
      ]),
    ));
  }

  @override
  Widget build(BuildContext context) => TextButton(
        key: const Key('held_account'),
        onPressed: () => _open(context),
        style: TextButton.styleFrom(
          minimumSize: const Size(44, 44),
          tapTargetSize: MaterialTapTargetSize.shrinkWrap,
        ),
        child: FittedBox(
          fit: BoxFit.scaleDown,
          child: Text(
            context.l10n.account,
            style: OmiType.footnote.copyWith(fontWeight: FontWeight.w500, color: _color),
          ),
        ),
      );
}
