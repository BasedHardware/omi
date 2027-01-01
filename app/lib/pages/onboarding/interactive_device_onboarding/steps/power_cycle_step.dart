import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/widgets/onboarding_step_scaffold.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

class PowerCycleStep extends StatefulWidget {
  final VoidCallback onComplete;

  const PowerCycleStep({super.key, required this.onComplete});

  @override
  State<PowerCycleStep> createState() => _PowerCycleStepState();
}

class _PowerCycleStepState extends State<PowerCycleStep> {
  bool _showHint = false;
  bool _showContinue = false;
  bool _continueScheduled = false;
  PowerCycleSubState? _lastState;

  @override
  void initState() {
    super.initState();
    final provider = context.read<DeviceOnboardingProvider>();
    _lastState = provider.powerCycleState;
    provider.startPowerCycleHintTimer(() {
      if (mounted) setState(() => _showHint = true);
    });
  }

  @override
  Widget build(BuildContext context) {
    return Consumer<DeviceOnboardingProvider>(
      builder: (context, provider, _) {
        final state = provider.powerCycleState;
        if (state != _lastState) {
          _lastState = state;
          if (state == PowerCycleSubState.deviceOff) {
            unawaited(OmiHaptics.medium());
          } else if (state == PowerCycleSubState.reconnected) {
            unawaited(OmiHaptics.success());
          }
        }
        if (OmiFreshScope.of(context)) return _freshPage(state);
        if (provider.powerCycleState == PowerCycleSubState.reconnected && !_continueScheduled) {
          _continueScheduled = true;
          Future.delayed(const Duration(seconds: 1), () {
            if (mounted) setState(() => _showContinue = true);
          });
        }

        final isOff = provider.powerCycleState == PowerCycleSubState.deviceOff ||
            provider.powerCycleState == PowerCycleSubState.waitingForReconnect;
        final isReconnected = provider.powerCycleState == PowerCycleSubState.reconnected;

        return OnboardingStepScaffold(
          title: _getTitle(provider.powerCycleState),
          subtitle: _getSubtitle(provider.powerCycleState),
          content: Column(
            children: [
              const SizedBox(height: 16),
              // Device image
              _buildDeviceImage(isConnected: !isOff),
              const SizedBox(height: 32),
              // Status card
              _buildStatusCard(provider),
              if (_showHint && provider.powerCycleState == PowerCycleSubState.waitingForOff) ...[
                const SizedBox(height: 12),
                _buildHintCard(),
              ],
              const Spacer(),
            ],
          ),
          bottomAction: _showContinue && isReconnected ? OnboardingContinueButton(onPressed: widget.onComplete) : null,
        );
      },
    );
  }

  /// Off, on, and then, on its own page with Continue, what the light means: the reader has just seen
  /// it go off, turn red and turn blue.
  Widget _freshPage(PowerCycleSubState state) {
    final l10n = context.l10n;
    if (state == PowerCycleSubState.reconnected) return _LightsPage(onContinue: widget.onComplete);
    final turningOn = state == PowerCycleSubState.waitingForReconnect;
    final off = turningOn || state == PowerCycleSubState.deviceOff;
    return OmiFreshPage(
      hero: OmiFreshPendant(light: off ? OmiLight.off : OmiLight.blue, pressing: !off || turningOn),
      content: [
        OmiFreshHead(kicker: l10n.freshKickerPower, title: turningOn ? l10n.freshTurnOnTitle : l10n.freshTurnOffTitle),
        const SizedBox(height: OmiSpacing.xl),
        if (turningOn)
          OmiFreshAction(press: '1×', title: l10n.freshTurnOnPress, detail: l10n.freshTurnOnDetail)
        else
          OmiFreshAction(press: '3s', title: l10n.deviceOnboardingTurnOffSubtitle, detail: l10n.freshTurnOffDetail),
        if (_showHint && state == PowerCycleSubState.waitingForOff) ...[
          const SizedBox(height: OmiSpacing.md),
          Text(l10n.deviceOnboardingHoldButtonHint, style: OmiFresh.rowDetail, textAlign: TextAlign.center),
        ],
        const SizedBox(height: 44),
      ],
    );
  }

  String _getTitle(PowerCycleSubState state) {
    switch (state) {
      case PowerCycleSubState.waitingForOff:
      case PowerCycleSubState.deviceOff:
        return context.l10n.deviceOnboardingTurnOffTitle;
      case PowerCycleSubState.waitingForReconnect:
      case PowerCycleSubState.reconnected:
        return context.l10n.deviceOnboardingTurnOnTitle;
    }
  }

  String _getSubtitle(PowerCycleSubState state) {
    switch (state) {
      case PowerCycleSubState.waitingForOff:
        return context.l10n.deviceOnboardingTurnOffSubtitle;
      case PowerCycleSubState.deviceOff:
        return '';
      case PowerCycleSubState.waitingForReconnect:
        return context.l10n.deviceOnboardingTurnOnSubtitle;
      case PowerCycleSubState.reconnected:
        return '';
    }
  }

  Widget _buildDeviceImage({required bool isConnected}) {
    final pixelRatio = MediaQuery.of(context).devicePixelRatio;
    const imageSize = 180.0;

    return AnimatedSwitcher(
      duration: const Duration(milliseconds: 300),
      child: isConnected
          ? Image.asset(
              Assets.images.omiWithoutRope.path,
              key: const ValueKey('connected'),
              height: imageSize,
              width: imageSize,
              cacheHeight: (imageSize * pixelRatio).round(),
              cacheWidth: (imageSize * pixelRatio).round(),
            )
          : Stack(
              key: const ValueKey('disconnected'),
              clipBehavior: Clip.none,
              children: [
                Image.asset(
                  Assets.images.omiWithoutRopeTurnedOff.path,
                  height: imageSize,
                  width: imageSize,
                  cacheHeight: (imageSize * pixelRatio).round(),
                  cacheWidth: (imageSize * pixelRatio).round(),
                ),
                Positioned(
                  bottom: 0,
                  right: 0,
                  child: Container(
                    width: 36,
                    height: 36,
                    decoration: const BoxDecoration(shape: BoxShape.circle, color: Color(0xFFEF5350)),
                    child: const Icon(Icons.close, color: Colors.white, size: 20),
                  ),
                ),
              ],
            ),
    );
  }

  Widget _buildStatusCard(DeviceOnboardingProvider provider) {
    final state = provider.powerCycleState;

    Color statusColor;
    String statusText;
    IconData statusIcon;

    switch (state) {
      case PowerCycleSubState.waitingForOff:
        statusColor = const Color(0xFF4CAF50);
        statusText = context.l10n.deviceOnboardingStatusConnected;
        statusIcon = Icons.bluetooth_connected;
        break;
      case PowerCycleSubState.deviceOff:
        statusColor = const Color(0xFFEF5350);
        statusText = context.l10n.deviceOnboardingStatusTurningOff;
        statusIcon = Icons.power_off;
        break;
      case PowerCycleSubState.waitingForReconnect:
        statusColor = const Color(0xFFEF5350);
        statusText = context.l10n.deviceOnboardingStatusDisconnected;
        statusIcon = Icons.bluetooth_disabled;
        break;
      case PowerCycleSubState.reconnected:
        statusColor = const Color(0xFF4CAF50);
        statusText = context.l10n.deviceOnboardingStatusConnectedDone;
        statusIcon = Icons.check_circle;
        break;
    }

    return AnimatedContainer(
      duration: const Duration(milliseconds: 300),
      padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 18),
      decoration: BoxDecoration(color: statusColor.withValues(alpha: 0.12), borderRadius: BorderRadius.circular(20)),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(statusIcon, color: statusColor, size: 22),
          const SizedBox(width: 12),
          Text(
            statusText,
            style: TextStyle(color: statusColor, fontSize: 18, fontWeight: FontWeight.w600),
          ),
        ],
      ),
    );
  }

  Widget _buildHintCard() {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14),
      decoration: BoxDecoration(
        color: const Color(0xFFFFA726).withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(20),
      ),
      child: Row(
        children: [
          const Icon(Icons.info_outline, color: Color(0xFFFFA726), size: 20),
          const SizedBox(width: 12),
          Expanded(
            child: Text(
              context.l10n.deviceOnboardingHoldButtonHint,
              style: const TextStyle(color: Color(0xFFFFA726), fontSize: 14),
            ),
          ),
        ],
      ),
    );
  }
}

/// What each light of the Omi means. It waits for Continue.
class _LightsPage extends StatelessWidget {
  const _LightsPage({required this.onContinue});

  final VoidCallback onContinue;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    Widget row(OmiLight light, String title, String detail) => OmiFreshRow(
          leading: OmiFreshPendant(light: light, size: 84),
          title: title,
          detail: detail,
          vertical: 12,
        );
    return OmiFreshPage(
      content: [
        OmiFreshHead(
          kicker: l10n.freshKickerPower,
          title: l10n.pairingHelpLightTitle,
          titleKey: const Key('device_onboarding_lights'),
        ),
        const SizedBox(height: 28),
        OmiFreshRows(children: [
          row(OmiLight.blue, l10n.freshLightBlue, l10n.connected),
          row(OmiLight.red, l10n.freshLightRed, l10n.freshLightReady),
          row(OmiLight.off, l10n.freshLightNone, l10n.off),
        ]),
        const SizedBox(height: OmiSpacing.lg),
      ],
      footer: [OnboardingContinueButton(onPressed: onContinue)],
    );
  }
}
