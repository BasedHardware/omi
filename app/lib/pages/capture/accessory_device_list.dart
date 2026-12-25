// "Your devices" on the Connect page and in onboarding (iOS 18+, AccessorySetupKit): the devices already
// set up for this app, nearby ones first, each connected by a tap. Replaces handing one back unseen.
import 'package:flutter/material.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/accessory_pairing_flow.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Enough of a device identifier to tell several devices of one name apart ("Omi · DEA5").
String accessoryShortId(String id) {
  final compact = id.replaceAll('-', '');
  return compact.length <= 4 ? compact : compact.substring(compact.length - 4);
}

/// How a set-up device is named on screen: its name and the end of its identifier.
String accessoryDeviceLabel(BtDevice device) => '${device.name} · ${accessoryShortId(device.id)}';

/// The rows of [AccessoryPairingFlow.choices]. A row says whether its device is near the phone, marks
/// the app's current device, and shows the connect in progress, a slow connect or its failure on the
/// device it is about; it is the screen's only progress indicator for a listed device. Several
/// identical "Omi" rows are told apart by the end of their identifier. Each row is a separate card.
/// Devices not near the phone are folded under one "Not nearby" row so the ones in reach (and Pair a
/// New Device under the list) stay in view. The trailing menu removes a device (an old pendant) from
/// the app.
class AccessoryDeviceList extends StatefulWidget {
  const AccessoryDeviceList({super.key, required this.flow, this.enabled = true});

  final AccessoryPairingFlow flow;

  /// False while a connect outside this list (an Apple Watch, a page that was left) runs.
  final bool enabled;

  @override
  State<AccessoryDeviceList> createState() => _AccessoryDeviceListState();
}

class _AccessoryDeviceListState extends State<AccessoryDeviceList> {
  bool _showFar = false;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final flow = widget.flow;
    // Until the nearby check ends every row reads "Checking…", so nothing is folded yet.
    bool far(AccessoryChoice choice) => !flow.checkingNearby && !choice.nearby && flow.device?.id != choice.device.id;
    final near = flow.choices.where((choice) => !far(choice)).toList();
    final away = flow.choices.where(far).toList();
    // Nothing in reach: fold nothing, or the list would be one closed row.
    final fold = near.isNotEmpty && away.isNotEmpty;
    // Each device is its own card with space between, as the Bluetooth-era scan list drew them, so
    // the list reads as devices to pick from rather than a settings table.
    Widget card(AccessoryChoice choice) => Padding(
          padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
          child: ClipRRect(
            borderRadius: OmiRadius.lgAll,
            child: Material(
                color: OmiColors.surface1,
                child: _AccessoryDeviceRow(flow: flow, choice: choice, enabled: widget.enabled)),
          ),
        );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        OmiSectionHeader(l10n.pairingYourDevices, subtitle: l10n.pairingYourDevicesHint),
        for (final choice in fold ? near : flow.choices) card(choice),
        if (fold)
          OmiSettingsRow(
            key: const Key('accessory_device_not_nearby_toggle'),
            title: l10n.pairingNotNearbyCount(away.length),
            trailing: Icon(_showFar ? Icons.expand_less : Icons.expand_more, color: OmiColors.textTertiary),
            onTap: () => setState(() => _showFar = !_showFar),
          ),
        if (fold && _showFar)
          for (final choice in away) card(choice),
      ],
    );
  }
}

class _AccessoryDeviceRow extends StatelessWidget {
  const _AccessoryDeviceRow({required this.flow, required this.choice, required this.enabled});

  final AccessoryPairingFlow flow;
  final AccessoryChoice choice;
  final bool enabled;

  BtDevice get device => choice.device;

  bool get _active => flow.device?.id == device.id;

  bool get _failed => _active && flow.phase == AccessoryPairingPhase.failed;

  String _subtitle(BuildContext context) {
    final l10n = context.l10n;
    final parts = <String>[];
    if (_active && flow.phase == AccessoryPairingPhase.connecting) {
      // Past the slow mark the row carries the advice the status line used to (one place, no jump).
      parts.add(flow.slow ? l10n.pairingDeviceStillConnecting : l10n.pairingConnecting);
    } else if (_failed) {
      parts.add(l10n.pairingDeviceCouldNotConnect);
      parts.add(l10n.pairingDeviceTapToRetry);
    } else if (_active && flow.phase == AccessoryPairingPhase.connected) {
      parts.add(l10n.pairingConnected);
    } else if (choice.nearby) {
      parts.add(l10n.pairingDeviceNearby);
    } else if (flow.checkingNearby) {
      parts.add(l10n.pairingDeviceChecking);
    } else {
      parts.add(l10n.pairingDeviceNotNearby);
    }
    if (choice.saved && !_failed) parts.add(l10n.pairingDeviceCurrent);
    return parts.join(' · ');
  }

  Widget _trailing(BuildContext context) {
    if (_active && flow.phase == AccessoryPairingPhase.connecting) {
      return const OmiSpinner(size: OmiSpinnerSize.small);
    }
    if (_active && flow.phase == AccessoryPairingPhase.connected) {
      return Icon(Icons.check_circle, size: 20, color: OmiColors.success);
    }
    final menu = OmiIconButton(
      key: Key('accessory_device_menu_${device.id}'),
      icon: const Icon(Icons.more_horiz),
      label: context.l10n.pairingDeviceOptions,
      onPressed: flow.isBusy || !enabled ? null : () => _showMenu(context),
    );
    if (!_failed) return menu;
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(Icons.error_outline, key: Key('accessory_device_failed_${device.id}'), size: 20, color: OmiColors.danger),
        menu,
      ],
    );
  }

  Future<void> _showMenu(BuildContext context) {
    final l10n = context.l10n;
    return showOmiRowMenu(
      context,
      title: accessoryDeviceLabel(device),
      actions: [
        OmiMenuAction(
          key: const Key('accessory_device_remove'),
          icon: Icons.link_off,
          label: l10n.pairingRemoveDevice,
          isDestructive: true,
          onSelected: () async {
            final removed = await flow.removeChoice(device);
            if (!removed && context.mounted) OmiFeedback.error(context, l10n.pairingRemoveDeviceFailed);
          },
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    // The device being connected (or connected) is in hand: never drawn as out of range.
    final nearby = choice.nearby || (_active && flow.phase != AccessoryPairingPhase.idle);
    return OmiSettingsRow(
      key: Key('accessory_device_${device.id}'),
      leading: _DeviceImage(device: device, nearby: nearby),
      title: accessoryDeviceLabel(device),
      subtitle: _subtitle(context),
      trailing: _trailing(context),
      showChevron: false,
      onTap: flow.isBusy || !enabled || (_active && flow.phase == AccessoryPairingPhase.connected)
          ? null
          : () => flow.connectChoice(device),
    );
  }
}

/// The device's product picture, dimmed when it is not near the phone. A device the app has no
/// picture for shows the nearby dot instead.
class _DeviceImage extends StatelessWidget {
  const _DeviceImage({required this.device, required this.nearby});

  final BtDevice device;
  final bool nearby;

  static const double size = 36;

  @override
  Widget build(BuildContext context) {
    final dot = Center(child: OmiLiveDot(live: nearby, size: 8));
    final path = DeviceUtils.getDeviceImageFromBtDevice(device);
    return SizedBox(
      width: size,
      height: size,
      child: path.isEmpty
          ? dot
          : AnimatedOpacity(
              opacity: nearby ? 1 : 0.4,
              duration: const Duration(milliseconds: 200),
              child: Image.asset(
                path,
                key: Key('accessory_device_image_${device.id}'),
                fit: BoxFit.contain,
                excludeFromSemantics: true,
                errorBuilder: (_, __, ___) => dot,
              ),
            ),
    );
  }
}
