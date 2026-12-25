import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_search_index.dart' show SettingsDestination;
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// "Account", in the corner of a paywall that holds its reader (`PaywallHold`). Settings is behind
/// Home, which they cannot reach yet, so signing out and deleting the account are here.
class HeldAccountButton extends StatelessWidget {
  const HeldAccountButton({super.key, required this.onSignOut});

  /// The reader confirmed signing out.
  final VoidCallback onSignOut;

  // The paywalls are always light, and this matches the Restore label across from it.
  static const _color = Color(0xFF9A9AA0); // omi-ux-allow: color-literal -- fixed light design canvas

  Future<void> _signOut(BuildContext context) async {
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.signOutQuestion,
      message: context.l10n.useDifferentAccountMessage,
      confirmLabel: context.l10n.signOut,
      destructive: true,
    );
    if (confirmed && context.mounted) onSignOut();
  }

  void _open(BuildContext context) {
    final l10n = context.l10n;
    unawaited(showOmiSheet<void>(
      context: context,
      title: l10n.account,
      builder: (sheet) => OmiSettingsGroup(children: [
        OmiSettingsRow(
          key: const Key('held_account_sign_out'),
          leading: const Icon(Icons.logout),
          title: l10n.signOut,
          showChevron: false,
          onTap: () {
            Navigator.of(sheet).pop();
            unawaited(_signOut(context));
          },
        ),
        OmiSettingsRow(
          key: const Key('held_account_delete'),
          leading: const Icon(Icons.delete_outline),
          title: l10n.deleteAccount,
          isDestructive: true,
          showChevron: false,
          onTap: () {
            Navigator.of(sheet).pop();
            unawaited(openSettingsDestination(context, SettingsDestination.deleteAccount));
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
