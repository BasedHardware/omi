import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/connection_guide_sheet.dart';

/// "Hold Omi close to your phone", then Apple's own accessory sheet (iOS 18+). The Omi the person
/// picks is found by the app's scan and connected through the same path as a tap in the list
/// ([OnboardingProvider.handleTap]), so saving, settling and failures behave the same.
///
/// Anything this path cannot finish (picker unavailable, the Omi not seen by the scan in time, a
/// failed connect) hands over to the in-app list through [onUseList]; closing the sheet offers
/// Try again, the list, or Not now.
class AccessoryPairingStep extends StatefulWidget {
  const AccessoryPairingStep({
    super.key,
    required this.onConnected,
    required this.onUseList,
    required this.onSkip,
    this.pick,
  });

  final VoidCallback onConnected;
  final VoidCallback onUseList;
  final VoidCallback onSkip;

  /// Tests and the visual audit replace Apple's picker.
  final Future<AccessoryPick> Function()? pick;

  /// How long the app's scan gets to see the picked Omi.
  static const findTimeout = Duration(seconds: 15);

  @override
  State<AccessoryPairingStep> createState() => _AccessoryPairingStepState();
}

enum _Phase { picking, connecting, connected, cancelled }

class _AccessoryPairingStepState extends State<AccessoryPairingStep> with SingleTickerProviderStateMixin {
  late final AnimationController _loop = AnimationController(vsync: this, duration: const Duration(milliseconds: 1800));
  _Phase _phase = _Phase.picking;
  bool _left = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (!(MediaQuery.maybeDisableAnimationsOf(context) ?? false)) _loop.repeat();
      unawaited(_pick());
    });
  }

  @override
  void dispose() {
    _left = true;
    _loop.dispose();
    super.dispose();
  }

  void _leave(VoidCallback to) {
    if (_left || !mounted) return;
    _left = true;
    to();
  }

  Future<void> _pick() async {
    setState(() => _phase = _Phase.picking);
    final pick = await (widget.pick ?? () => AccessorySetup.pickOmi(displayName: 'Omi'))();
    if (!mounted || _left) return;
    PlatformManager.instance.analytics.track('Onboarding Accessory Picker', properties: {'outcome': pick.outcome.name});
    switch (pick.outcome) {
      case AccessoryPickOutcome.picked:
        await _connect(pick.bluetoothId!);
      case AccessoryPickOutcome.cancelled:
        setState(() => _phase = _Phase.cancelled);
      case AccessoryPickOutcome.unavailable:
        _leave(widget.onUseList);
    }
  }

  /// Waits for the app's scan to report [bluetoothId], then connects it like a tap in the list.
  Future<void> _connect(String bluetoothId) async {
    setState(() => _phase = _Phase.connecting);
    final onboarding = context.read<OnboardingProvider>();
    final wanted = bluetoothId.toUpperCase();
    BtDevice? match() {
      for (final device in onboarding.deviceList) {
        if (device.id.toUpperCase() == wanted) return device;
      }
      return null;
    }

    unawaited(onboarding.startQuietDeviceScan());
    final found = Completer<BtDevice?>();
    void watch() {
      final device = match();
      if (device != null && !found.isCompleted) found.complete(device);
    }

    onboarding.addListener(watch);
    watch();
    final device = await found.future.timeout(AccessoryPairingStep.findTimeout, onTimeout: () => null);
    onboarding.removeListener(watch);
    if (!mounted || _left) return;
    if (device == null) {
      PlatformManager.instance.analytics.track('Onboarding Accessory Not Found');
      return _leave(widget.onUseList);
    }
    await onboarding.handleTap(
      device: device,
      isFromOnboarding: true,
      goNext: () {
        if (!mounted || _left) return;
        setState(() => _phase = _Phase.connected);
        OmiHaptics.success();
        Future.delayed(const Duration(milliseconds: 900), () => _leave(widget.onConnected));
      },
    );
    // A failed connect leaves the reason on the provider; the list shows it with its own recovery.
    if (mounted && !_left && _phase != _Phase.connected && onboarding.pairingFailureReason != null) {
      _leave(widget.onUseList);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final connected = _phase == _Phase.connected;
    final cancelled = _phase == _Phase.cancelled;
    final status = switch (_phase) {
      _Phase.picking => l10n.pairingLookingForOmi,
      _Phase.connecting => l10n.pairingConnecting,
      _Phase.connected => l10n.pairingConnected,
      _Phase.cancelled => l10n.pairingPickerClosed,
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
                if (_phase == _Phase.picking || _phase == _Phase.connecting) ...[
                  const OmiSpinner(size: OmiSpinnerSize.small),
                  const SizedBox(width: OmiSpacing.xs),
                ],
                if (connected) ...[
                  Icon(Icons.check_circle, size: 18, color: OmiColors.success),
                  const SizedBox(width: OmiSpacing.xs),
                ],
                Expanded(
                  child: Text(status, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
                ),
              ],
            ),
          ),
        ],
        footer: [
          const SizedBox(height: OmiSpacing.xl),
          if (cancelled) ...[
            OmiButton(
              key: const Key('pairing_accessory_try_again'),
              label: l10n.tryAgain,
              expand: true,
              onPressed: _pick,
            ),
            const SizedBox(height: OmiSpacing.xxs),
            OmiButton.tertiary(
              key: const Key('pairing_accessory_use_list'),
              label: l10n.pairingShowNearbyList,
              expand: true,
              onPressed: () => _leave(widget.onUseList),
            ),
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
