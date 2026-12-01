// The Connect page's Add Device panel on iOS 18+: Apple's accessory picker plus a direct connect by
// identifier (AccessoryPairingFlow), in place of the scan list iOS no longer lets the app use.
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart'
    show accessoryPairingFailureText, releaseAccessory;
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_pairing_flow.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The Connect page's body on iOS 18+ (AccessorySetupKit): "Add Device" opens Apple's accessory
/// picker, and the chosen device connects by its identifier ([OnboardingProvider.connectAuthorizedDevice]).
/// It takes the place of the scan list, which iOS no longer lets the app use to find new devices.
class AccessoryConnectPanel extends StatefulWidget {
  const AccessoryConnectPanel({super.key, required this.onConnected, this.onSkip, this.pick, this.connect});

  final VoidCallback onConnected;

  /// Onboarding's "Not now"; Home passes nothing.
  final VoidCallback? onSkip;

  /// Tests replace Apple's picker and the connect.
  final Future<AccessoryPick> Function(List<String> skipKnown)? pick;
  final Future<bool> Function(BtDevice device)? connect;

  @override
  State<AccessoryConnectPanel> createState() => _AccessoryConnectPanelState();
}

class _AccessoryConnectPanelState extends State<AccessoryConnectPanel> {
  late final AccessoryPairingFlow _flow = AccessoryPairingFlow(
    pick: (skip) => widget.pick?.call(skip) ?? AccessorySetup.instance.pick(preferKnownExcluding: skip),
    connect: (device) =>
        widget.connect?.call(device) ?? context.read<OnboardingProvider>().connectAuthorizedDevice(device),
    // Tests inject [connect]; only the real path gives a failed pick's access back.
    release: (device) async {
      if (widget.connect == null) await releaseAccessory(device);
    },
    // Saved devices reconnect on their own; a set-up device the app no longer has saved (a reinstall,
    // a Forget whose removal failed) is used directly instead of an empty picker.
    skipKnown: _savedDeviceIds(),
    onPick: (pick) => PlatformManager.instance.analytics.track('Connect Accessory Picker', properties: {
      'outcome': pick.outcome.name,
      if (pick.device != null) 'device_type': pick.device!.type.name,
      'known': pick.known,
    }),
  )..addListener(_onFlow);
  bool _left = false;

  static List<String> _savedDeviceIds() {
    try {
      final prefs = SharedPreferencesUtil();
      return {
        if (prefs.btDevice.id.isNotEmpty) prefs.btDevice.id,
        ...prefs.btDevices.map((device) => device.id).where((id) => id.isNotEmpty),
      }.toList();
    } catch (_) {
      return const [];
    }
  }

  @override
  void dispose() {
    _left = true;
    _flow.removeListener(_onFlow);
    _flow.dispose();
    super.dispose();
  }

  void _onFlow() {
    if (!mounted) return;
    setState(() {});
    if (_flow.phase == AccessoryPairingPhase.connected) {
      OmiHaptics.success();
      Future.delayed(const Duration(milliseconds: 900), () {
        if (_left || !mounted) return;
        _left = true;
        widget.onConnected();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final phase = _flow.phase;
    final status = switch (phase) {
      AccessoryPairingPhase.idle || AccessoryPairingPhase.cancelled => l10n.pairingAddDeviceHint,
      AccessoryPairingPhase.picking => l10n.pairingLookingForDevice,
      AccessoryPairingPhase.connecting => l10n.pairingConnecting,
      AccessoryPairingPhase.connected => l10n.pairingConnected,
      AccessoryPairingPhase.failed => accessoryPairingFailureText(context, _flow.failure),
    };
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.lg, vertical: OmiSpacing.md),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Semantics(
            liveRegion: true,
            child: Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                if (_flow.isBusy) ...[
                  const OmiSpinner(size: OmiSpinnerSize.small),
                  const SizedBox(width: OmiSpacing.xs),
                ],
                if (phase == AccessoryPairingPhase.connected) ...[
                  Icon(Icons.check_circle, size: 18, color: OmiColors.success),
                  const SizedBox(width: OmiSpacing.xs),
                ],
                Flexible(
                  child: Text(
                    status,
                    key: const Key('connect_accessory_status'),
                    textAlign: TextAlign.center,
                    style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: OmiSpacing.lg),
          if (phase != AccessoryPairingPhase.connected)
            // The status line above is the one progress indicator; a second spinner in an empty
            // button under it reads as clutter. Keep the button's space so nothing jumps.
            Visibility(
              visible: !_flow.isBusy,
              maintainSize: true,
              maintainAnimation: true,
              maintainState: true,
              child: OmiButton(
                key: const Key('connect_accessory_add_device'),
                label: phase == AccessoryPairingPhase.failed ? l10n.tryAgain : l10n.pairingAddDevice,
                expand: true,
                // Fire and forget: the button must not spin for the flow it starts.
                onPressed: _flow.isBusy
                    ? null
                    : () {
                        _flow.start();
                      },
              ),
            ),
          if (widget.onSkip != null && phase != AccessoryPairingPhase.connected) ...[
            const SizedBox(height: OmiSpacing.xxs),
            OmiButton.tertiary(
              key: const Key('connect_accessory_not_now'),
              label: l10n.notNow,
              expand: true,
              onPressed: () {
                if (_left) return;
                _left = true;
                widget.onSkip!();
              },
            ),
          ],
        ],
      ),
    );
  }
}
