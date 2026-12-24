import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_page.dart';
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
    this.menu,
    this.exit,
  });

  /// The reader ordered an Omi: the screen shows it on its way instead of the offer.
  final bool ordered;

  /// Opens the store; completes when the reader is back.
  final Future<void> Function() onGetOmi;
  final ValueChanged<bool> onOrderedChanged;
  final VoidCallback onTrackOrder;

  /// To "Turn on Omi" and connecting.
  final VoidCallback onHaveOmi;
  final Widget? menu;

  /// "Not Now", only for a reader who may go on without an Omi.
  final PairingExit? exit;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return DeviceGatePage(
      heroFromTop: true,
      menu: menu,
      hero: _Pendant(compact: ordered),
      content: [
        Semantics(
          header: true,
          child: Text(
            ordered ? l10n.waitingRoomOrderedTitle : l10n.waitingRoomTitle,
            key: const Key('waiting_room_title'),
            style: OmiType.title1,
          ),
        ),
        const SizedBox(height: OmiSpacing.xs),
        Text(
          ordered ? l10n.waitingRoomOrderedBody : l10n.waitingRoomBody,
          style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.45),
        ),
        if (ordered) ...[
          const SizedBox(height: OmiSpacing.lg),
          _OrderSteps(onTrackOrder: onTrackOrder),
        ],
      ],
      footer: [
        const SizedBox(height: OmiSpacing.xl),
        if (ordered) ...[
          OmiButton(
            key: const Key('waiting_room_arrived'),
            label: l10n.waitingRoomArrived,
            expand: true,
            maxLines: null,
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
            label: l10n.getOmiDevice,
            expand: true,
            maxLines: null,
            onPressed: onGetOmi,
          ),
          const SizedBox(height: OmiSpacing.xs),
          OmiButton.secondary(
            key: const Key('waiting_room_ordered'),
            label: l10n.onboardingOmiOrdered,
            expand: true,
            maxLines: null,
            onPressed: () {
              OmiHaptics.selection();
              onOrderedChanged(true);
            },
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
        if (exit case final exit?)
          OmiButton.tertiary(
            key: const Key('waiting_room_exit'),
            label: exit.label,
            expand: true,
            maxLines: null,
            onPressed: exit.onPressed,
          ),
      ],
    );
  }
}

/// The pendant on its cord. The cord fades out under the status bar, whose clock and icons it would
/// otherwise cross.
class _Pendant extends StatelessWidget {
  const _Pendant({required this.compact});

  /// Smaller, to leave room for the order steps.
  final bool compact;

  @override
  Widget build(BuildContext context) {
    final screen = MediaQuery.sizeOf(context);
    final size = math.min(screen.width, screen.height * (compact ? 0.27 : 0.42));
    final pixels = (size * MediaQuery.devicePixelRatioOf(context)).round();
    return Align(
      alignment: Alignment.topCenter,
      heightFactor: 1,
      child: SizedBox.square(
        dimension: size,
        child: Stack(
          fit: StackFit.expand,
          children: [
            Image.asset(Assets.images.omiWithRopeNoPadding.path, cacheWidth: pixels, cacheHeight: pixels),
            Align(
              alignment: Alignment.topCenter,
              child: FractionallySizedBox(
                heightFactor: 0.3,
                widthFactor: 1,
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: LinearGradient(
                      begin: Alignment.topCenter,
                      end: Alignment.bottomCenter,
                      stops: const [0.08, 1],
                      colors: [OmiColors.surface0, OmiColors.surface0.withValues(alpha: 0)],
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Ordered, on its way, connect: where the reader is. Only the first is known here; the parcel itself
/// is one tap away.
class _OrderSteps extends StatelessWidget {
  const _OrderSteps({required this.onTrackOrder});

  final VoidCallback onTrackOrder;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return ClipRRect(
      borderRadius: OmiRadius.lgAll,
      child: Material(
        color: OmiColors.surface1,
        child: Column(
          children: [
            _OrderStep(
              icon: Icon(Icons.check_circle_rounded, size: 22, color: OmiColors.textPrimary),
              title: l10n.waitingRoomStepOrdered,
            ),
            _OrderStep(
              key: const Key('waiting_room_track_order'),
              icon: Icon(Icons.local_shipping_outlined, size: 22, color: OmiColors.textPrimary),
              title: l10n.waitingRoomTrackOrder,
              detail: l10n.waitingRoomTrackOrderDetail,
              onTap: onTrackOrder,
            ),
            _OrderStep(
              icon: Icon(Icons.radio_button_unchecked_rounded, size: 22, color: OmiColors.textTertiary),
              title: l10n.firstCaptureConnectTitle,
              muted: true,
            ),
          ],
        ),
      ),
    );
  }
}

class _OrderStep extends StatelessWidget {
  const _OrderStep({
    super.key,
    required this.icon,
    required this.title,
    this.detail,
    this.muted = false,
    this.onTap,
  });

  final Widget icon;
  final String title;
  final String? detail;

  /// Not reached yet.
  final bool muted;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final row = ConstrainedBox(
      constraints: const BoxConstraints(minHeight: 52),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
        child: Row(
          children: [
            ExcludeSemantics(child: icon),
            const SizedBox(width: OmiSpacing.md),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    style: OmiType.callout.copyWith(
                      fontWeight: FontWeight.w600,
                      color: muted ? OmiColors.textSecondary : OmiColors.textPrimary,
                    ),
                  ),
                  if (detail != null)
                    Text(detail!, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary, height: 1.35)),
                ],
              ),
            ),
            if (onTap != null) Icon(Icons.chevron_right_rounded, size: 22, color: OmiColors.textTertiary),
          ],
        ),
      ),
    );
    if (onTap == null) return MergeSemantics(child: row);
    return Semantics(button: true, child: InkWell(onTap: onTap, child: row));
  }
}
