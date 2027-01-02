import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/pages/onboarding/ai_consent_widget.dart' show confirmUseDifferentAccount;
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart' show accessoryClosedChecks;
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_search_index.dart' show SettingsDestination;
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/connection_guide_sheet.dart';

/// "Help", in the corner of the connect screens. Its sheet holds what to check when the Omi does not
/// show up and what a reader held here can still do with their account. Settings is behind Home, which
/// they cannot reach yet, so the plan (a trial may already run from the sign-up paywall), support, the
/// wrong sign-in and account deletion are here.
class DeviceGateMenu extends StatelessWidget {
  const DeviceGateMenu({super.key, required this.onUseDifferentAccount});

  final Future<void> Function() onUseDifferentAccount;

  Future<void> _useDifferentAccount(BuildContext context) async {
    if (await confirmUseDifferentAccount(context) && context.mounted) await onUseDifferentAccount();
  }

  void _open(BuildContext context) {
    final l10n = context.l10n;
    void go(SettingsDestination destination) => unawaited(openSettingsDestination(context, destination));
    unawaited(showOmiSheet<void>(
      context: context,
      title: l10n.help,
      builder: (sheet) {
        // The sheet closes first, so what opens next is over the step itself.
        Widget row(String key, String icon, String title, VoidCallback onTap, {Color color = OmiFresh.ink}) =>
            OmiFreshRow(
              key: Key('device_gate_menu_$key'),
              leading: OmiFreshIcon(icon, size: 22, color: color),
              title: title,
              color: color,
              onTap: () {
                Navigator.of(sheet).pop();
                onTap();
              },
            );
        return SingleChildScrollView(
          child: Column(
            children: [
              const PairingChecks(),
              const SizedBox(height: OmiSpacing.sm),
              OmiFreshRows(children: [
                row('other_device', 'bluetooth', l10n.pairingHelpOtherDevices,
                    () => unawaited(ConnectionGuideSheet.show(context))),
                row('support', 'message-circle', l10n.contactSupportAction,
                    () => go(SettingsDestination.contactSupport)),
                row('plan', 'credit-card', l10n.planAndUsage, () => go(SettingsDestination.planAndUsage)),
                row('account', 'log-out', l10n.useDifferentAccount, () => unawaited(_useDifferentAccount(context))),
                row('delete', 'trash-2', l10n.deleteAccount, () => go(SettingsDestination.deleteAccount),
                    color: OmiFresh.danger),
              ]),
            ],
          ),
        );
      },
    ));
  }

  @override
  Widget build(BuildContext context) => TextButton(
        key: const Key('device_gate_menu'),
        onPressed: () => _open(context),
        style: TextButton.styleFrom(
          foregroundColor: OmiFresh.ink,
          minimumSize: const Size(kOmiMinTapTarget, kOmiMinTapTarget),
          padding: const EdgeInsets.symmetric(horizontal: 10),
        ),
        child: Text(context.l10n.help, style: OmiFresh.rowTitle),
      );
}

/// Light, charge, distance: what to check while the Omi does not show up.
class PairingChecks extends StatelessWidget {
  const PairingChecks({super.key, this.nothingFound = false});

  final bool nothingFound;

  @override
  Widget build(BuildContext context) {
    final icons = ['pointer', nothingFound ? 'bluetooth' : 'battery-charging', 'smartphone'];
    return OmiFreshRows(
      divided: false,
      children: [
        for (final (index, check) in accessoryClosedChecks(context, nothingFound: nothingFound).indexed)
          OmiFreshRow(
            leading: OmiFreshIcon(icons[index], size: 22, color: OmiFresh.blue),
            title: check.text,
            weight: FontWeight.w500,
            vertical: 10,
          ),
      ],
    );
  }
}
