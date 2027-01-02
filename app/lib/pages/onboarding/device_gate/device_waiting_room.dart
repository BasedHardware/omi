import 'package:flutter/material.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Onboarding for a reader without an Omi. The app works through the pendant, so this is where they
/// stay: get one, or, once it is ordered, wait for it here and connect it when it arrives. The
/// connect step owns the state and shows this again after a relaunch.
class DeviceWaitingRoom extends StatelessWidget {
  const DeviceWaitingRoom({
    super.key,
    required this.ordered,
    required this.onGetOmi,
    required this.onOrderedChanged,
    required this.onTrackOrder,
    required this.onHaveOmi,
    required this.onUseMac,
    this.onSkip,
  });

  /// The reader ordered an Omi: the screen shows it on its way instead of the offer.
  final bool ordered;

  /// Opens the store; completes when the reader is back.
  final Future<void> Function() onGetOmi;
  final ValueChanged<bool> onOrderedChanged;
  final VoidCallback onTrackOrder;

  /// To "Turn on Omi" and connecting.
  final VoidCallback onHaveOmi;

  /// Omi for Mac works without a pendant, so it is something to do until it comes.
  final VoidCallback onUseMac;

  /// "Not Now", only for a reader who may go on without an Omi.
  final VoidCallback? onSkip;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return OmiFreshPage(
      aura: ordered ? OmiAura.none : OmiAura.bottom,
      hero: OmiFreshPendant(light: OmiLight.blue, size: ordered ? 142 : 268),
      content: [
        OmiFreshHead(
          kicker: ordered ? l10n.freshKickerAlmostThere : l10n.getStarted,
          title: ordered ? l10n.waitingRoomOrderedTitle : l10n.waitingRoomTitle,
          titleKey: const Key('waiting_room_title'),
          body: ordered ? l10n.waitingRoomOrderedBody : l10n.waitingRoomBody,
        ),
        if (ordered) ...[
          const SizedBox(height: 22),
          OmiFreshRows(children: [
            OmiFreshRow(leading: const OmiFreshCheck(on: true), title: l10n.waitingRoomStepOrdered),
            OmiFreshRow(
              key: const Key('waiting_room_track_order'),
              leading: const OmiFreshIcon('truck', size: 24),
              title: l10n.waitingRoomTrackOrder,
              onTap: onTrackOrder,
            ),
            OmiFreshRow(
              key: const Key('waiting_room_mac'),
              leading: const OmiFreshIcon('laptop', size: 24),
              title: l10n.freshUseOnMac,
              detail: l10n.freshWhileYouWait,
              onTap: onUseMac,
            ),
            OmiFreshRow(
              leading: const OmiFreshCheck(on: false),
              title: l10n.firstCaptureConnectTitle,
              color: OmiFresh.faint,
            ),
          ]),
        ],
        const SizedBox(height: OmiSpacing.xl),
      ],
      footer: [
        if (ordered) ...[
          OmiButton(
            key: const Key('waiting_room_arrived'),
            label: l10n.waitingRoomArrived,
            expand: true,
            maxLines: null,
            haptic: OmiHaptic.medium,
            onPressed: onHaveOmi,
          ),
          const SizedBox(height: OmiSpacing.xxs),
          OmiButton.tertiary(
            key: const Key('waiting_room_not_ordered'),
            label: l10n.onboardingOmiNotOrdered,
            expand: true,
            maxLines: null,
            onPressed: () => onOrderedChanged(false),
          ),
        ] else ...[
          OmiButton(
            key: const Key('waiting_room_get_omi'),
            label: l10n.setupGetOmiDevice,
            expand: true,
            maxLines: null,
            haptic: OmiHaptic.medium,
            onPressed: onGetOmi,
          ),
          const SizedBox(height: 10),
          OmiButton.secondary(
            key: const Key('waiting_room_ordered'),
            label: l10n.onboardingOmiOrdered,
            expand: true,
            maxLines: null,
            haptic: OmiHaptic.rigid,
            onPressed: () => onOrderedChanged(true),
          ),
          const SizedBox(height: OmiSpacing.xxs),
          OmiButton.tertiary(
            key: const Key('waiting_room_have_omi'),
            label: l10n.firstCaptureOmi,
            expand: true,
            maxLines: null,
            onPressed: onHaveOmi,
          ),
        ],
        if (onSkip != null)
          OmiButton.tertiary(
            key: const Key('waiting_room_not_now'),
            label: l10n.notNow,
            expand: true,
            maxLines: null,
            onPressed: onSkip,
          ),
      ],
    );
  }
}
