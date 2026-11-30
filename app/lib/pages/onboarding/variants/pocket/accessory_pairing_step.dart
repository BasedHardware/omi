import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_pairing_flow.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/connection_guide_sheet.dart';

/// "Hold Omi close to your phone", then Apple's accessory sheet (iOS 18+, AccessorySetupKit). The
/// device the person picks is connected by its identifier through the same path as a tap in the list
/// ([OnboardingProvider.connectAuthorizedDevice]), so saving, settling and failures behave the same.
///
/// There is no scan list behind it: on iOS 18+ the sheet is the only way the app may find a new
/// device. Closing the sheet, or a pick that does not connect, offers Try again; Not now and Having
/// trouble stay available throughout.
class AccessoryPairingStep extends StatefulWidget {
  const AccessoryPairingStep({
    super.key,
    required this.onConnected,
    required this.onSkip,
    this.pick,
    this.connect,
  });

  final VoidCallback onConnected;
  final VoidCallback onSkip;

  /// Tests and the visual audit replace Apple's picker and the connect.
  final Future<AccessoryPick> Function()? pick;
  final Future<bool> Function(BtDevice device)? connect;

  @override
  State<AccessoryPairingStep> createState() => _AccessoryPairingStepState();
}

class _AccessoryPairingStepState extends State<AccessoryPairingStep> with SingleTickerProviderStateMixin {
  late final AnimationController _loop = AnimationController(vsync: this, duration: const Duration(milliseconds: 1800));
  late final AccessoryPairingFlow _flow = AccessoryPairingFlow(
    // Onboarding again, or a reinstall: a device already set up for this app is used directly.
    pick: (skip) =>
        widget.pick?.call() ??
        AccessorySetup.instance.pick(
          preferKnownExcluding: skip,
          nearestName: context.l10n.accessoryPickerNearestName('{name}'),
        ),
    connect: (device) =>
        widget.connect?.call(device) ?? context.read<OnboardingProvider>().connectAuthorizedDevice(device),
    onPick: (pick) => PlatformManager.instance.analytics.track('Onboarding Accessory Picker', properties: {
      'outcome': pick.outcome.name,
      if (pick.device != null) 'device_type': pick.device!.type.name,
      'known': pick.known,
    }),
  )..addListener(_onFlow);
  bool _left = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (!(MediaQuery.maybeDisableAnimationsOf(context) ?? false)) _loop.repeat();
      _flow.start();
    });
  }

  @override
  void dispose() {
    _left = true;
    _flow.removeListener(_onFlow);
    _flow.dispose();
    _loop.dispose();
    super.dispose();
  }

  void _onFlow() {
    if (!mounted) return;
    setState(() {});
    if (_flow.phase == AccessoryPairingPhase.connected) {
      OmiHaptics.success();
      Future.delayed(const Duration(milliseconds: 900), () => _leave(widget.onConnected));
    }
  }

  void _leave(VoidCallback to) {
    if (_left || !mounted) return;
    _left = true;
    to();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final phase = _flow.phase;
    final connected = phase == AccessoryPairingPhase.connected;
    final retry = phase == AccessoryPairingPhase.cancelled || phase == AccessoryPairingPhase.failed;
    final status = switch (phase) {
      AccessoryPairingPhase.idle || AccessoryPairingPhase.picking => l10n.pairingLookingForOmi,
      AccessoryPairingPhase.connecting => l10n.pairingConnecting,
      AccessoryPairingPhase.connected => l10n.pairingConnected,
      AccessoryPairingPhase.cancelled => l10n.pairingPickerClosed,
      AccessoryPairingPhase.failed => accessoryPairingFailureText(context, _flow.failure),
    };
    return OnboardingStep(
      card: OnboardingCard(
        crossAxisAlignment: CrossAxisAlignment.start,
        content: [
          PressLoopIllustration(animation: _loop, connected: connected),
          const SizedBox(height: OmiSpacing.xl),
          Semantics(
            header: true,
            child: Text(connected ? l10n.pairingReadyTitle : l10n.pairingHoldCloseTitle, style: OmiType.title1),
          ),
          const SizedBox(height: OmiSpacing.sm),
          Semantics(
            liveRegion: true,
            child: Row(
              children: [
                if (_flow.isBusy || phase == AccessoryPairingPhase.idle) ...[
                  const OmiSpinner(size: OmiSpinnerSize.small),
                  const SizedBox(width: OmiSpacing.xs),
                ],
                if (connected) ...[
                  Icon(Icons.check_circle, size: 18, color: OmiColors.success),
                  const SizedBox(width: OmiSpacing.xs),
                ],
                Expanded(
                  key: const Key('pairing_accessory_status'),
                  child: Text(status, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
                ),
              ],
            ),
          ),
        ],
        footer: [
          const SizedBox(height: OmiSpacing.xl),
          if (retry) ...[
            OmiButton(
              key: const Key('pairing_accessory_try_again'),
              label: l10n.tryAgain,
              expand: true,
              onPressed: _flow.start,
            ),
            const SizedBox(height: OmiSpacing.xxs),
          ],
          if (!connected)
            Row(
              children: [
                Expanded(
                  child: OmiButton.tertiary(
                    key: const Key('pairing_accessory_trouble'),
                    label: l10n.pairingHavingTrouble,
                    expand: true,
                    onPressed: () => ConnectionGuideSheet.show(context),
                  ),
                ),
                Expanded(
                  child: OmiButton.tertiary(
                    key: const Key('pairing_accessory_not_now'),
                    label: l10n.notNow,
                    expand: true,
                    onPressed: () => _leave(widget.onSkip),
                  ),
                ),
              ],
            ),
        ],
      ),
    );
  }
}

/// The line under a failed accessory pairing (onboarding and Home's Connect page).
String accessoryPairingFailureText(BuildContext context, AccessoryPairingFailure? failure) {
  final l10n = context.l10n;
  return switch (failure) {
    AccessoryPairingFailure.pickerUnavailable => l10n.pairingPickerUnavailable,
    AccessoryPairingFailure.setupFailed => l10n.pairingSetupFailed,
    AccessoryPairingFailure.connectFailed || null => l10n.pairingConnectFailed,
  };
}
