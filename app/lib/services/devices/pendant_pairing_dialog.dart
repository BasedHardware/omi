// Shared mobile guidance for CV1 enrollment and pairing repair.
// The caller chooses the prompt from the current link and platform state.
import 'package:flutter/material.dart';

import 'package:omi/services/devices/secure_link.dart';
import 'package:omi/ui/feedback/omi_dialogs.dart';
import 'package:omi/utils/l10n_extensions.dart';

enum PendantPrompt { firstSetup, addDevice, forgetIos, forgetAndroid }

Future<void> showPendantPrompt(BuildContext context, PendantPrompt prompt) {
  final l10n = context.l10n;
  final physical = prompt == PendantPrompt.firstSetup || prompt == PendantPrompt.addDevice;
  return showOmiAlert(
    context,
    title: physical ? l10n.tapYourPendant : l10n.bluetooth,
    message: switch (prompt) {
      PendantPrompt.firstSetup => l10n.omiFirstPairingStep,
      PendantPrompt.addDevice => l10n.confirmAnotherDevice,
      PendantPrompt.forgetIos => l10n.forgetPendantIos,
      PendantPrompt.forgetAndroid => l10n.forgetPendantAndroid,
    },
    barrierDismissible: false,
  );
}

class PendantRecoveryDialog extends StatelessWidget {
  const PendantRecoveryDialog({super.key, required this.loss, required this.onRepair});
  final PairingLoss? loss;
  final VoidCallback onRepair;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final repair = loss == PairingLoss.staleKey;
    return OmiAlertDialog(
      title: l10n.bluetooth,
      message: loss == null ? l10n.deviceUnpairedMessage : pendantPairingMessage(l10n, loss!),
      actions: [
        if (repair) OmiDialogAction(label: l10n.cancel, onPressed: () => Navigator.pop(context)),
        OmiDialogAction(
            label: repair ? l10n.repairPairing : l10n.gotIt,
            isDefault: true,
            onPressed: () {
              Navigator.pop(context);
              if (repair) onRepair();
            }),
      ],
    );
  }
}
