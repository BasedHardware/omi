import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/capture/accessory_device_list.dart';
import 'package:omi/pages/capture/apple_watch_connect.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_menu.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_pairing_flow.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/services/services.dart';
import 'package:omi/widgets/connection_guide_sheet.dart';
import 'package:omi/widgets/omi_pairing_help_sheet.dart';

/// "Hold Omi close to your phone", then Apple's accessory sheet (iOS 18+, AccessorySetupKit). The
/// device the person picks is connected by its identifier through the same path as a tap in the list
/// ([OnboardingProvider.connectAuthorizedDevice]), so saving, settling and failures behave the same.
///
/// There is no scan list behind it: on iOS 18+ the sheet is the only way the app may find a new
/// device. Closing the sheet lists what to check (light, charge, distance) and offers Try again; when
/// the sheet listed nothing (iOS 26.1+), the title says no Omi was found. A
/// pick that does not connect offers Choose a different device first (a house can hold several
/// pendants) and Try again for the same one; a connect that runs long says so and offers the same
/// switch. Back returns to the wake screen; Not now and Having trouble stay available throughout.
class AccessoryPairingStep extends StatefulWidget {
  const AccessoryPairingStep({
    super.key,
    required this.onConnected,
    this.onSkip,
    this.gate,
    this.onBack,
    this.pick,
    this.connect,
    this.release,
  }) : assert((onSkip == null) != (gate == null));

  final VoidCallback onConnected;

  /// "Not Now", in today's onboarding.
  final VoidCallback? onSkip;

  /// Connect-first onboarding: its page, with the words above Apple's sheet, and its way off instead.
  final DeviceGate? gate;

  /// Back to the wake screen; no back button without it. Connect-first onboarding draws its own.
  final VoidCallback? onBack;

  /// Tests and the visual audit replace Apple's picker and the connect.
  final Future<AccessoryPick> Function()? pick;
  final Future<bool> Function(BtDevice device)? connect;
  final Future<void> Function(BtDevice device)? release;

  @override
  State<AccessoryPairingStep> createState() => _AccessoryPairingStepState();
}

class _AccessoryPairingStepState extends State<AccessoryPairingStep> with SingleTickerProviderStateMixin {
  late final AnimationController _loop = AnimationController(vsync: this, duration: const Duration(milliseconds: 1800));
  late final AccessoryPairingFlow _flow = AccessoryPairingFlow(
    pick: (skip) => widget.pick?.call() ?? AccessorySetup.instance.pick(preferKnownExcluding: skip),
    // Onboarding again, or a reinstall: devices already set up for this app are listed to choose from
    // (one handed back unseen was often not the one in hand). Tests that replace the picker keep the
    // picker-only path.
    pickNew: widget.pick == null ? () => AccessorySetup.instance.pick() : null,
    devices: widget.pick == null ? AccessorySetup.instance.authorizedDevices : null,
    nearby: widget.pick == null ? AccessorySetup.instance.nearby : null,
    remove: widget.pick == null
        ? (device) => removeAccessoryDevice(device, provider: context.read<DeviceProvider?>())
        : null,
    // Stop on a slow listed connect, or a connect past its deadline: the attempt stops and its link is
    // dropped, the device stays set up (and the current device keeps reconnecting on its own).
    stop: (device) async {
      if (widget.connect != null) return;
      await context.read<OnboardingProvider>().cancelConnect(device);
    },
    connect: (device) =>
        widget.connect?.call(device) ?? context.read<OnboardingProvider>().connectAuthorizedDevice(device),
    // A wrong pick gives the device back: the connect stops and the picker can list it again.
    // Tests that inject [connect] inject [release] too, or nothing is released.
    release: (device) =>
        widget.release?.call(device) ??
        (widget.connect == null ? releaseAccessory(device, _onboarding!) : Future<void>.value()),
    onPick: (properties) =>
        PlatformManager.instance.analytics.track('Onboarding Accessory Picker', properties: properties),
  )..addListener(_onFlow);
  bool _left = false;
  AccessoryPairingPhase? _lastHapticPhase;

  /// Read up front: leaving the step releases a pick from [dispose], where the context is gone.
  OnboardingProvider? _onboarding;

  @override
  void initState() {
    super.initState();
    if (widget.connect == null) _onboarding = context.read<OnboardingProvider>();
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
    final phase = _flow.phase;
    if (phase != _lastHapticPhase) {
      _lastHapticPhase = phase;
      if (phase == AccessoryPairingPhase.connected) {
        unawaited(OmiHaptics.success());
        Future.delayed(const Duration(milliseconds: 900), () => _leave(widget.onConnected));
      } else if (phase == AccessoryPairingPhase.failed) {
        unawaited(OmiHaptics.error());
      }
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
    // Also a connect of the Watch, or of a page that was left: one connect at a time.
    final held = context.select<OnboardingProvider?, bool>((pairing) => pairing?.isConnectingWatch ?? false);
    final phase = _flow.phase;
    final connected = phase == AccessoryPairingPhase.connected;
    final retry = phase == AccessoryPairingPhase.cancelled || phase == AccessoryPairingPhase.failed;
    final listing = _flow.choices.isNotEmpty && !connected;
    // Every listed device was removed: nothing runs, so offer the picker instead of "Looking for".
    final empty = phase == AccessoryPairingPhase.idle && !listing && _flow.choicesLoaded;
    // Under "Your devices" a closed sheet (it never shows a listed device) is not a dead end.
    final pickerClosed = phase == AccessoryPairingPhase.cancelled && !listing;
    final nothingFound = pickerClosed && _flow.nothingFound;
    final String? status = switch (phase) {
      // The list's own header says what to do.
      AccessoryPairingPhase.idle when listing => null,
      AccessoryPairingPhase.idle when empty => l10n.pairingAddDeviceHint,
      AccessoryPairingPhase.idle || AccessoryPairingPhase.picking => l10n.pairingLookingForOmi,
      AccessoryPairingPhase.connecting when _flow.switching => l10n.pairingSwitchingDevice,
      // A listed device's row shows its connect, slow connect and failure: one indicator, no jump.
      AccessoryPairingPhase.connecting when listing && _flow.onListedDevice => null,
      AccessoryPairingPhase.connecting when _flow.slow => l10n.pairingStillConnecting,
      AccessoryPairingPhase.connecting => l10n.pairingConnecting,
      AccessoryPairingPhase.connected => l10n.pairingConnected,
      AccessoryPairingPhase.cancelled when nothingFound => null,
      AccessoryPairingPhase.cancelled => l10n.pairingPickerClosed,
      AccessoryPairingPhase.failed when listing && _flow.onListedDevice => null,
      AccessoryPairingPhase.failed => accessoryPairingFailureText(context, _flow.failure),
    };
    final title = connected
        ? l10n.pairingReadyTitle
        // The sheet listed nothing: no Omi was on and in reach, which the checklist below is about.
        : nothingFound
            ? l10n.findDeviceNoneTitle
            : l10n.pairingHoldCloseTitle;
    final gate = widget.gate;
    final statusStyle = gate == null ? OmiType.subhead.copyWith(color: OmiColors.textSecondary) : OmiFresh.body;
    final words = [
      if (gate == null)
        Semantics(
          header: true,
          child: Text(title, key: const Key('pairing_accessory_title'), style: OmiType.title1),
        )
      else
        OmiFreshHead(kicker: l10n.connect, title: title, titleKey: const Key('pairing_accessory_title')),
      if (status != null) ...[
        const SizedBox(height: OmiSpacing.sm),
        Semantics(
          liveRegion: true,
          container: true,
          excludeSemantics: pickerClosed,
          label: pickerClosed
              ? [
                  status,
                  ...accessoryClosedChecks(context, nothingFound: false).map((check) => check.text),
                ].join('\n')
              : null,
          child: Row(
            children: [
              if (_flow.isBusy || (phase == AccessoryPairingPhase.idle && !listing && !empty)) ...[
                const OmiSpinner(size: OmiSpinnerSize.small),
                const SizedBox(width: OmiSpacing.xs),
              ],
              if (connected) ...[
                Icon(Icons.check_circle, size: 18, color: OmiColors.success),
                const SizedBox(width: OmiSpacing.xs),
              ],
              Expanded(
                key: const Key('pairing_accessory_status'),
                child: Text(status, style: statusStyle),
              ),
            ],
          ),
        ),
      ],
    ];
    // With no subtitle, announce the title and tips on the checklist itself.
    final checklist = pickerClosed
        ? Semantics(
            liveRegion: nothingFound,
            container: nothingFound,
            excludeSemantics: true,
            label: nothingFound
                ? [title, ...accessoryClosedChecks(context, nothingFound: true).map((check) => check.text)].join('\n')
                : null,
            key: const Key('pairing_accessory_closed_checklist'),
            child: gate == null
                ? AccessoryClosedChecklist(nothingFound: nothingFound)
                : PairingChecks(nothingFound: nothingFound),
          )
        : null;
    // In the scrolling content, so a long list never pushes the actions off screen.
    final list = listing ? AccessoryDeviceList(flow: _flow, enabled: !held) : null;
    final buttons = [
      const SizedBox(height: OmiSpacing.xl),
      if (empty) ...[
        OmiButton(
          key: const Key('pairing_accessory_pair_new'),
          label: l10n.pairingAddDevice,
          expand: true,
          maxLines: null,
          onPressed: held ? null : () => unawaited(_flow.pairNew()),
        ),
        const SizedBox(height: OmiSpacing.xxs),
      ] else if (listing) ...[
        // A slow connect to a listed device can be left for another one without waiting it out.
        if (phase == AccessoryPairingPhase.connecting && _flow.slow && !_flow.switching) ...[
          OmiButton.secondary(
            key: const Key('pairing_accessory_choose_different'),
            // A listed device just stops (back to the list); a fresh pick reopens the picker.
            label: _flow.onListedDevice ? l10n.pairingStopConnecting : l10n.pairingChooseDifferentDevice,
            expand: true,
            maxLines: null,
            onPressed: () => unawaited(_flow.chooseDifferent()),
          ),
          const SizedBox(height: OmiSpacing.xxs),
        ],
        OmiButton.secondary(
          key: const Key('pairing_accessory_pair_new'),
          label: l10n.pairingPairNewDevice,
          icon: Icons.add,
          expand: true,
          maxLines: null,
          onPressed: _flow.isBusy || held ? null : () => unawaited(_flow.pairNew()),
        ),
        // Apple's sheet never shows a device listed above: say so before it opens.
        if (!_flow.isBusy)
          Padding(
            padding: const EdgeInsets.only(top: OmiSpacing.xs),
            child: Text(
              l10n.pairingNewDeviceHint,
              key: const Key('pairing_accessory_new_hint'),
              textAlign: TextAlign.center,
              style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
            ),
          ),
        const SizedBox(height: OmiSpacing.xxs),
      ] else if (_flow.canRetrySame) ...[
        OmiButton(
          key: const Key('pairing_accessory_choose_different'),
          label: l10n.pairingChooseDifferentDevice,
          expand: true,
          maxLines: null,
          onPressed: held ? null : _flow.chooseDifferent,
        ),
        const SizedBox(height: OmiSpacing.xxs),
        OmiButton.secondary(
          key: const Key('pairing_accessory_try_again'),
          label: l10n.tryAgain,
          expand: true,
          maxLines: null,
          onPressed: held ? null : () => unawaited(_flow.retrySame()),
        ),
        const SizedBox(height: OmiSpacing.xxs),
      ] else if (retry) ...[
        OmiButton(
          key: const Key('pairing_accessory_try_again'),
          label: l10n.tryAgain,
          expand: true,
          maxLines: null,
          onPressed: held ? null : _flow.start,
        ),
        const SizedBox(height: OmiSpacing.xxs),
      ] else if (phase == AccessoryPairingPhase.connecting && _flow.slow && !_flow.switching) ...[
        OmiButton.secondary(
          key: const Key('pairing_accessory_choose_different'),
          label: l10n.pairingChooseDifferentDevice,
          expand: true,
          maxLines: null,
          onPressed: _flow.chooseDifferent,
        ),
        const SizedBox(height: OmiSpacing.xxs),
      ],
      if (!connected) ...[
        AppleWatchConnectRow(
          enabled: !_flow.isBusy,
          onConnected: () => _leave(widget.onConnected),
        ),
        // Connect-first onboarding has Help in the top corner.
        if (_flow.showConnectionGuide)
          OmiButton.secondary(
            label: l10n.connectionGuide,
            expand: true,
            maxLines: null,
            onPressed: () => ConnectionGuideSheet.show(context),
          )
        else if (gate == null)
          OmiButton.tertiary(
            key: const Key('pairing_accessory_trouble'),
            label: l10n.pairingHavingTrouble,
            expand: true,
            maxLines: null,
            onPressed: () => OmiPairingHelpSheet.show(context),
          ),
        OmiButton.tertiary(
          key: Key(gate == null ? 'pairing_accessory_not_now' : 'pairing_accessory_exit'),
          label: gate?.exitLabel ?? l10n.notNow,
          expand: true,
          maxLines: null,
          onPressed: () => _leave(gate?.onExit ?? widget.onSkip!),
        ),
      ],
    ];
    if (gate != null) {
      if (connected) return OmiFreshConnected(title: title);
      // Leave the three checks above the pinned actions, even with the extra guide button.
      final compact = nothingFound && MediaQuery.sizeOf(context).height < 800;
      final pendantSize = nothingFound
          ? 104.0
          : pickerClosed
              ? 200.0
              : 236.0;
      return OmiFreshPage(
        // Apple's sheet covers the lower half, so while it is up the words stay above it.
        header: pickerClosed || listing ? const [] : words,
        hero:
            listing || compact ? null : OmiFreshPendant(light: OmiLight.red, size: pendantSize, pressing: _flow.isBusy),
        content: [
          if (pickerClosed || listing) ...words,
          if (checklist != null) ...[const SizedBox(height: 22), checklist],
          if (list != null) ...[const SizedBox(height: 22), list],
        ],
        footer: buttons,
      );
    }
    final picture = PressLoopIllustration(animation: _loop, connected: connected);
    // At the largest text sizes three buttons can be taller than a small phone, so they scroll with the page.
    final buttonsScroll = MediaQuery.textScalerOf(context).scale(1) > 2.5;
    return OnboardingStep(
      card: OnboardingCard(
        crossAxisAlignment: CrossAxisAlignment.start,
        content: [
          if (widget.onBack != null)
            Align(
              alignment: Alignment.centerLeft,
              child: OmiBackButton(key: const Key('pairing_accessory_back'), onPressed: widget.onBack),
            ),
          picture,
          const SizedBox(height: OmiSpacing.xl),
          ...words,
          if (checklist != null) ...[const SizedBox(height: OmiSpacing.md), checklist],
          if (list != null) ...[const SizedBox(height: OmiSpacing.lg), list],
          if (buttonsScroll) ...buttons,
        ],
        footer: buttonsScroll ? const [] : buttons,
      ),
    );
  }
}

/// The moment the Omi connected, before the flow moves on by itself.
class OmiFreshConnected extends StatelessWidget {
  const OmiFreshConnected({super.key, required this.title});

  final String title;

  @override
  Widget build(BuildContext context) => OmiFreshChrome(
        progress: 0.6,
        child: OmiFreshPage(
          aura: OmiAura.bottom,
          hero: const OmiFreshPendant(light: OmiLight.blue, size: 276),
          content: [
            Semantics(
              liveRegion: true,
              child: Align(
                alignment: AlignmentDirectional.centerStart,
                child: OmiFreshPill(
                  leading: const OmiFreshCheck(on: true, size: 18),
                  label: context.l10n.deviceOnboardingStatusConnected,
                ),
              ),
            ),
            const SizedBox(height: OmiSpacing.md),
            OmiFreshHead(title: title, titleKey: const Key('pairing_accessory_title')),
            const SizedBox(height: 104),
          ],
        ),
      );
}

/// What to check after Apple's picker closed without a pick: light, charge, distance.
List<({IconData icon, String text})> accessoryClosedChecks(BuildContext context, {required bool nothingFound}) {
  final l10n = context.l10n;
  if (nothingFound) {
    return [
      (icon: Icons.touch_app_rounded, text: l10n.pairingEmptyWake),
      (icon: Icons.bluetooth_connected, text: l10n.pairingEmptyBlue),
      (icon: Icons.phone_iphone_rounded, text: l10n.pairingEmptyRed),
    ];
  }
  return [
    (icon: Icons.touch_app_rounded, text: l10n.pairingClosedCheckLight),
    (icon: Icons.battery_charging_full_rounded, text: l10n.pairingClosedCheckCharge),
    (icon: Icons.phone_iphone_rounded, text: l10n.pairingClosedCheckNear),
  ];
}

/// The checklist under a closed picker (onboarding and Home's Connect page).
class AccessoryClosedChecklist extends StatelessWidget {
  const AccessoryClosedChecklist({super.key, required this.nothingFound});

  final bool nothingFound;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final check in accessoryClosedChecks(context, nothingFound: nothingFound))
          _CheckRow(icon: check.icon, text: check.text),
      ],
    );
  }
}

/// One line of the checklist under a closed picker.
class _CheckRow extends StatelessWidget {
  const _CheckRow({required this.icon, required this.text});

  final IconData icon;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, size: 18, color: OmiColors.textTertiary),
          const SizedBox(width: OmiSpacing.xs),
          Expanded(child: Text(text, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary))),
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

/// Gives up the app's access to a picked device that never connected: stops the connection attempt
/// and removes its AccessorySetupKit authorization, so the picker lists it again later. One that did
/// connect and is being saved stays: removed, the app would keep a device that iOS no longer lets it
/// reach.
Future<void> releaseAccessory(BtDevice device, OnboardingProvider onboarding) async {
  if (onboarding.isSaving(device)) return;
  // A screen releases from its dispose, where nothing may be told to rebuild yet.
  await Future<void>.value();
  try {
    await onboarding.cancelConnect(device);
    await ServiceManager.instance().device.disconnectDevice(device.id);
  } catch (_) {} // omi-ux-allow: silent-catch -- background cleanup; the removal below frees the device
  await AccessorySetup.instance.remove(device.id);
}

/// Remove From Omi on a listed device: gives up the app's access to it (Settings → the app →
/// Accessories) and, as Forget Device does, drops its saved entry and stops reconnecting to it, so an
/// old pendant stays removed after a relaunch. False when iOS kept the accessory.
Future<bool> removeAccessoryDevice(
  BtDevice device, {
  DeviceProvider? provider,
  Future<void> Function(String id)? forgetDevice, // tests inject a hung unmanage call
}) async {
  final removed = await AccessorySetup.instance.remove(device.id);
  if (!removed) return false;
  final active = provider?.connectedDevice?.id.toUpperCase() == device.id.toUpperCase();
  if (active) provider!.markDisconnectIntentional(device.id);
  await SharedPreferencesUtil().btDeviceForget(device.id);
  try {
    // A hung native unmanage call must not hang Remove From Omi.
    await (forgetDevice ?? ServiceManager.instance().device.forgetDevice)(device.id)
        .timeout(const Duration(seconds: 10));
  } catch (_) {} // omi-ux-allow: silent-catch -- the accessory is already removed; this only stops reconnecting
  if (active) {
    provider!.setIsConnected(false);
    await provider.setConnectedDevice(null);
    provider.updateConnectingStatus(false);
  }
  return true;
}
