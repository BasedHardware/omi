import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/pages/onboarding/ai_consent_widget.dart' show confirmUseDifferentAccount;
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_search_index.dart' show SettingsDestination;
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// What a reader held at the connect step can still do with their account. Settings is behind Home,
/// which they cannot reach yet, so the plan (a trial may already run from the sign-up paywall),
/// support, the wrong sign-in and account deletion are here.
class DeviceGateMenu extends StatelessWidget {
  const DeviceGateMenu({super.key, required this.onUseDifferentAccount});

  final Future<void> Function() onUseDifferentAccount;

  Future<void> _useDifferentAccount(BuildContext context) async {
    if (await confirmUseDifferentAccount(context) && context.mounted) await onUseDifferentAccount();
  }

  void _open(BuildContext context) {
    final l10n = context.l10n;
    void go(SettingsDestination destination) => unawaited(openSettingsDestination(context, destination));
    unawaited(showOmiRowMenu(
      context,
      title: l10n.account,
      actions: [
        OmiMenuAction(
          key: const Key('device_gate_menu_mac'),
          icon: Icons.laptop_mac_rounded,
          label: l10n.getOmiForMac,
          onSelected: () => go(SettingsDestination.getOmiForMac),
        ),
        OmiMenuAction(
          key: const Key('device_gate_menu_plan'),
          icon: Icons.credit_card_rounded,
          label: l10n.planAndUsage,
          onSelected: () => go(SettingsDestination.planAndUsage),
        ),
        OmiMenuAction(
          key: const Key('device_gate_menu_support'),
          icon: Icons.chat_bubble_outline_rounded,
          label: l10n.contactSupportAction,
          onSelected: () => go(SettingsDestination.contactSupport),
        ),
        OmiMenuAction(
          key: const Key('device_gate_menu_account'),
          icon: Icons.logout_rounded,
          label: l10n.useDifferentAccount,
          onSelected: () => unawaited(_useDifferentAccount(context)),
        ),
        OmiMenuAction(
          key: const Key('device_gate_menu_delete'),
          icon: Icons.delete_outline_rounded,
          label: l10n.deleteAccount,
          isDestructive: true,
          onSelected: () => go(SettingsDestination.deleteAccount),
        ),
      ],
    ));
  }

  @override
  Widget build(BuildContext context) {
    return OmiIconButton(
      key: const Key('device_gate_menu'),
      icon: const Icon(Icons.more_horiz_rounded),
      label: context.l10n.moreOptions,
      onPressed: () => _open(context),
    );
  }
}
