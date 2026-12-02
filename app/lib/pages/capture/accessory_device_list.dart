// "Your devices" on the Connect page and in onboarding (iOS 18+, AccessorySetupKit): the devices already
// set up for this app, nearby ones first, each connected by a tap. Replaces handing one back unseen.
import 'package:flutter/material.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/accessory_pairing_flow.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The rows of [AccessoryPairingFlow.choices]. A row says whether its device is near the phone, marks
/// the app's current device, and shows the connect in progress or its failure on the device it is
/// about, so the person always sees which device the app is trying. Several identical "Omi" rows are
/// told apart by the end of their identifier. The trailing menu removes a device (an old pendant)
/// from the app.
class AccessoryDeviceList extends StatelessWidget {
  const AccessoryDeviceList({super.key, required this.flow});

  final AccessoryPairingFlow flow;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return OmiSettingsGroup(
      header: l10n.pairingYourDevices,
      headerSubtitle: l10n.pairingYourDevicesHint,
      children: [
        for (final choice in flow.choices) _AccessoryDeviceRow(flow: flow, choice: choice),
      ],
    );
  }
}

class _AccessoryDeviceRow extends StatelessWidget {
  const _AccessoryDeviceRow({required this.flow, required this.choice});

  final AccessoryPairingFlow flow;
  final AccessoryChoice choice;

  BtDevice get device => choice.device;

  bool get _active => flow.device?.id == device.id;

  /// Enough of the identifier to tell several devices of one name apart.
  static String shortId(String id) {
    final compact = id.replaceAll('-', '');
    return compact.length <= 4 ? compact : compact.substring(compact.length - 4);
  }

  String _subtitle(BuildContext context) {
    final l10n = context.l10n;
    final parts = <String>[];
    if (_active && flow.phase == AccessoryPairingPhase.connecting) {
      parts.add(l10n.pairingConnecting);
    } else if (_active && flow.phase == AccessoryPairingPhase.failed) {
      parts.add(l10n.pairingDeviceCouldNotConnect);
    } else if (_active && flow.phase == AccessoryPairingPhase.connected) {
      parts.add(l10n.pairingConnected);
    } else if (choice.nearby) {
      parts.add(l10n.pairingDeviceNearby);
    } else if (flow.checkingNearby) {
      parts.add(l10n.pairingDeviceChecking);
    } else {
      parts.add(l10n.pairingDeviceNotNearby);
    }
    if (choice.saved) parts.add(l10n.pairingDeviceCurrent);
    return parts.join(' · ');
  }

  Widget _trailing(BuildContext context) {
    if (_active && flow.phase == AccessoryPairingPhase.connecting) {
      return const OmiSpinner(size: OmiSpinnerSize.small);
    }
    if (_active && flow.phase == AccessoryPairingPhase.connected) {
      return Icon(Icons.check_circle, size: 20, color: OmiColors.success);
    }
    return OmiIconButton(
      key: Key('accessory_device_menu_${device.id}'),
      icon: const Icon(Icons.more_horiz),
      label: context.l10n.pairingDeviceOptions,
      onPressed: flow.isBusy ? null : () => _showMenu(context),
    );
  }

  Future<void> _showMenu(BuildContext context) {
    final l10n = context.l10n;
    return showOmiRowMenu(
      context,
      title: '${device.name} · ${shortId(device.id)}',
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
      title: '${device.name} · ${shortId(device.id)}',
      subtitle: _subtitle(context),
      trailing: _trailing(context),
      showChevron: false,
      onTap: flow.isBusy || (_active && flow.phase == AccessoryPairingPhase.connected)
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
