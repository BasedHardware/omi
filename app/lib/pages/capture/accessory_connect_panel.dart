// The Connect page's Add Device panel on iOS 18+: the devices already set up for this app to tap, and
// Apple's accessory picker for a new one (AccessoryPairingFlow), in place of the scan list iOS no
// longer lets the app use.
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/capture/accessory_device_list.dart';
import 'package:omi/pages/capture/apple_watch_connect.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart'
    show
        AccessoryClosedChecklist,
        accessoryClosedChecks,
        accessoryPairingFailureText,
        releaseAccessory,
        removeAccessoryDevice;
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_pairing_flow.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/omi_pairing_help_sheet.dart';

/// The Connect page's body on iOS 18+ (AccessorySetupKit), for four cases:
/// - nothing set up yet: one line and Add Device, which opens Apple's picker;
/// - one or more devices already set up for this app: "Your devices", nearby first, each connected by
///   a tap, with Pair a New Device under it for anything not listed. A set-up device is never handed
///   back unseen: with several (old pendants, a house of them) the one picked that way was often not
///   the one in hand, and its connect hung;
/// - a connect or pick in progress or failed: said on the device it is about, or in the status line;
/// - the picker closed with nothing set up: what to check (light, charge, distance), Try Again and
///   Having trouble?, as onboarding shows it, titled "No Omi Found" when the sheet listed nothing,
///   under the small picture so all of it fits on a small phone.
///
/// It takes the place of the scan list, which iOS no longer lets the app use to find new devices.
class AccessoryConnectPanel extends StatefulWidget {
  const AccessoryConnectPanel({
    super.key,
    required this.onConnected,
    this.onSkip,
    this.pick,
    this.connect,
    this.devices,
    this.nearby,
    this.remove,
    this.header,
  });

  /// Drawn above the panel; `compact` while the device list shows, so the list stays in view.
  final Widget Function(bool compact)? header;

  final VoidCallback onConnected;

  /// Onboarding's "Not now"; Home passes nothing.
  final VoidCallback? onSkip;

  /// Tests replace Apple's picker, the connect, and the set-up device list.
  final Future<AccessoryPick> Function(List<String> skipKnown)? pick;
  final Future<bool> Function(BtDevice device)? connect;
  final Future<List<BtDevice>> Function()? devices;
  final Future<Map<String, int>> Function(List<String> ids)? nearby;
  final Future<bool> Function(BtDevice device)? remove;

  @override
  State<AccessoryConnectPanel> createState() => _AccessoryConnectPanelState();
}

class _AccessoryConnectPanelState extends State<AccessoryConnectPanel> with WidgetsBindingObserver {
  late final AccessoryPairingFlow _flow = AccessoryPairingFlow(
    pick: (skip) => widget.pick?.call(skip) ?? AccessorySetup.instance.pick(preferKnownExcluding: skip),
    // A new device only: a set-up one is chosen from the list, never handed back in its place.
    pickNew: () => widget.pick?.call(const []) ?? AccessorySetup.instance.pick(),
    // Stop on a slow listed connect, or a connect past its deadline: the attempt stops and its link is
    // dropped, the device stays set up (and the current device keeps reconnecting on its own).
    stop: (device) async {
      if (widget.connect != null) return;
      await context.read<OnboardingProvider>().cancelConnect(device);
    },
    connect: (device) =>
        widget.connect?.call(device) ?? context.read<OnboardingProvider>().connectAuthorizedDevice(device),
    // Tests inject [connect]; only the real path gives a failed pick's access back.
    release: (device) async {
      if (widget.connect == null) await releaseAccessory(device, _onboarding!);
    },
    devices: widget.devices ?? _loadAuthorizedDevices,
    nearby: widget.nearby ?? AccessorySetup.instance.nearby,
    remove: widget.remove ?? (device) => removeAccessoryDevice(device, provider: context.read<DeviceProvider?>()),
    // The saved device is listed and marked; it also reconnects on its own.
    skipKnown: _savedDeviceIds(),
    current: _currentDeviceId(),
    onListedConnect: (outcome) => const TypedEvents().emit(ConnectAccessoryListedDevice(outcome: outcome)),
    onPick: (properties) =>
        PlatformManager.instance.analytics.track('Connect Accessory Picker', properties: properties),
  )..addListener(_onFlow);
  StreamSubscription<AccessoryEvent>? _events;
  bool _left = false;

  /// Read up front: leaving the page releases a pick from [dispose], where the context is gone.
  OnboardingProvider? _onboarding;

  bool _reportedSavedAuthorization = false;

  Future<List<BtDevice>> _loadAuthorizedDevices() {
    final BtDevice saved;
    try {
      saved = SharedPreferencesUtil().btDevice;
    } catch (_) {
      return AccessorySetup.instance.authorizedDevices();
    }
    final isBle = !AccessoryCatalog.nonBleTypes.contains(saved.type) &&
        (saved.locator == null || saved.locator!.kind == TransportKind.bluetooth);
    return AccessorySetup.instance.authorizedDevices(
      savedBluetoothId: isBle && !_reportedSavedAuthorization ? saved.id : null,
      onSavedAuthorization: (authorized) {
        if (!mounted || _reportedSavedAuthorization || _currentDeviceId() != saved.id) return;
        _reportedSavedAuthorization = true;
        const TypedEvents().emit(ConnectAccessorySavedDevice(savedDeviceAuthorized: authorized));
      },
    );
  }

  static String _currentDeviceId() {
    try {
      return SharedPreferencesUtil().btDevice.id;
    } catch (_) {
      return '';
    }
  }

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
  void initState() {
    super.initState();
    if (widget.connect == null) _onboarding = context.read<OnboardingProvider>();
    WidgetsBinding.instance.addObserver(this);
    unawaited(_flow.loadChoices());
    // Removed in Settings → the app → Accessories, or added by the picker: list what is set up now.
    _events = AccessorySetup.instance.events.listen((event) {
      if (event.name == 'accessoryRemoved' || event.name == 'accessoryAdded') unawaited(_flow.loadChoices());
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    // Back from Settings or with a pendant just switched on: refresh what is set up and nearby.
    if (state == AppLifecycleState.resumed && !_flow.isBusy) unawaited(_flow.loadChoices());
  }

  @override
  void dispose() {
    _left = true;
    WidgetsBinding.instance.removeObserver(this);
    unawaited(_events?.cancel());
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

  /// The line above the actions, or null when the device's row already says it: a listed device's
  /// connect, slow connect and failure are shown on its row only, so there is one progress indicator
  /// and nothing above the list moves while it runs.
  String? _status(BuildContext context, {required bool listing}) {
    final l10n = context.l10n;
    final onListedDevice = listing && _flow.onListedDevice;
    final device = _flow.device;
    return switch (_flow.phase) {
      // Nothing set up yet, or the picker closed: [_FirstDeviceIntro] says it, with a title.
      AccessoryPairingPhase.idle || AccessoryPairingPhase.cancelled => null,
      AccessoryPairingPhase.picking => l10n.pairingLookingForDevice,
      AccessoryPairingPhase.connecting when onListedDevice => null,
      AccessoryPairingPhase.connecting when _flow.slow => l10n.pairingStillConnecting,
      AccessoryPairingPhase.connecting => l10n.pairingConnecting,
      // [_ConnectedDevice] names the device instead.
      AccessoryPairingPhase.connected => device == null ? l10n.pairingConnected : null,
      AccessoryPairingPhase.failed when onListedDevice => null,
      AccessoryPairingPhase.failed => accessoryPairingFailureText(context, _flow.failure),
    };
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    // One connect at a time, also when the Watch's page was left. An Omi's own connect keeps the rows live.
    final held = context.select<OnboardingProvider?, bool>((pairing) => pairing?.isConnectingWatch ?? false);
    final phase = _flow.phase;
    final connected = phase == AccessoryPairingPhase.connected;
    final listing = _flow.choices.isNotEmpty && !connected;
    final status = _status(context, listing: listing);
    final retrySame = _flow.canRetrySame && !listing;
    final closed = phase == AccessoryPairingPhase.cancelled && !listing;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: OmiSpacing.md),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (widget.header != null) widget.header!(listing || closed),
          if (connected && _flow.device != null) _ConnectedDevice(device: _flow.device!),
          // Only once the list is known to be empty, so it never flashes before "Your devices".
          if (!listing &&
              (!_flow.listsDevices || _flow.choicesLoaded) &&
              (phase == AccessoryPairingPhase.idle || phase == AccessoryPairingPhase.cancelled))
            _FirstDeviceIntro(closed: closed, nothingFound: _flow.nothingFound),
          if (status != null)
            Padding(
              padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, 0, OmiSpacing.lg, OmiSpacing.lg),
              child: Semantics(
                liveRegion: true,
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    if (_flow.isBusy) ...[
                      const OmiSpinner(size: OmiSpinnerSize.small),
                      const SizedBox(width: OmiSpacing.xs),
                    ],
                    if (connected) ...[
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
            ),
          if (listing) ...[
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.lg),
              child: AccessoryDeviceList(flow: _flow, enabled: !held),
            ),
            const SizedBox(height: OmiSpacing.lg),
          ],
          if (!connected)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.lg),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (phase == AccessoryPairingPhase.connecting && _flow.slow && !_flow.switching) ...[
                    // A slow connect can be left without waiting it out: a listed device just stops
                    // (back to the list); a fresh pick is given back and the picker opens again.
                    OmiButton.secondary(
                      key: const Key('connect_accessory_choose_different'),
                      label: _flow.onListedDevice ? l10n.pairingStopConnecting : l10n.pairingChooseDifferentDevice,
                      expand: true,
                      onPressed: () => unawaited(_flow.chooseDifferent()),
                    ),
                    const SizedBox(height: OmiSpacing.xxs),
                  ],
                  if (retrySame) ...[
                    OmiButton(
                      key: const Key('connect_accessory_try_again'),
                      label: l10n.tryAgain,
                      expand: true,
                      onPressed: held ? null : () => unawaited(_flow.retrySame()),
                    ),
                    const SizedBox(height: OmiSpacing.xxs),
                  ],
                  // Disabled, not hidden, while busy: nothing jumps and no blank gap is left.
                  if (listing || retrySame)
                    OmiButton.secondary(
                      key: const Key('connect_accessory_add_device'),
                      label: l10n.pairingPairNewDevice,
                      icon: Icons.add,
                      expand: true,
                      onPressed: _flow.isBusy || held ? null : () => unawaited(_flow.pairNew()),
                    )
                  else
                    OmiButton(
                      key: const Key('connect_accessory_add_device'),
                      label: phase == AccessoryPairingPhase.failed || closed ? l10n.tryAgain : l10n.pairingAddDevice,
                      expand: true,
                      // Fire and forget: the button must not spin for the flow it starts.
                      onPressed: _flow.isBusy || held ? null : () => unawaited(_flow.pairNew()),
                    ),
                  if (listing && !_flow.isBusy)
                    Padding(
                      padding: const EdgeInsets.only(top: OmiSpacing.xs),
                      child: Text(
                        l10n.pairingNewDeviceHint,
                        key: const Key('connect_accessory_new_hint'),
                        textAlign: TextAlign.center,
                        style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
                      ),
                    ),
                  // Connect already has a permanent Connection Guide in its footer. Bring the
                  // pendant diagnostics forward after a second empty sheet.
                  if (closed) ...[
                    const SizedBox(height: OmiSpacing.xxs),
                    OmiButton(
                      key: const Key('connect_accessory_trouble'),
                      variant: _flow.showConnectionGuide ? OmiButtonVariant.secondary : OmiButtonVariant.tertiary,
                      label: _flow.showConnectionGuide ? l10n.pairingHelpTitle : l10n.pairingHavingTrouble,
                      expand: true,
                      maxLines: null,
                      onPressed: () => OmiPairingHelpSheet.show(context),
                    ),
                  ],
                  // Apple's sheet lists Bluetooth accessories only. Last, so nothing about pairing an Omi moves.
                  AppleWatchConnectRow(
                    enabled: !_flow.isBusy,
                    onConnected: () {
                      if (_left) return;
                      _left = true;
                      widget.onConnected();
                    },
                  ),
                  if (widget.onSkip != null) ...[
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
            ),
        ],
      ),
    );
  }
}

/// Connected: the device's name (several set-up devices share one) over "Ready to use", as the
/// Bluetooth scan page showed it.
class _ConnectedDevice extends StatelessWidget {
  const _ConnectedDevice({required this.device});

  final BtDevice device;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, 0, OmiSpacing.lg, OmiSpacing.lg),
      child: Semantics(
        liveRegion: true,
        child: Column(
          children: [
            Text(
              accessoryDeviceLabel(device),
              key: const Key('connect_accessory_connected_name'),
              textAlign: TextAlign.center,
              style: OmiType.title3.copyWith(color: OmiColors.textPrimary),
            ),
            const SizedBox(height: OmiSpacing.xxs),
            Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Icon(Icons.check_circle, size: 18, color: OmiColors.success),
                const SizedBox(width: OmiSpacing.xs),
                Text(context.l10n.deviceReadyToUse, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

/// Nothing set up for this app yet: a title and one line over Add Device. After the picker closed,
/// what to check instead of the line, titled "No Omi Found" when the sheet listed nothing.
class _FirstDeviceIntro extends StatelessWidget {
  const _FirstDeviceIntro({required this.closed, required this.nothingFound});

  final bool closed;
  final bool nothingFound;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final title = closed && nothingFound ? l10n.findDeviceNoneTitle : l10n.pairingPowerOnTitle;
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, 0, OmiSpacing.lg, OmiSpacing.lg),
      child: Column(
        children: [
          Semantics(
            header: true,
            child: Text(
              title,
              key: const Key('connect_accessory_intro_title'),
              textAlign: TextAlign.center,
              style: OmiType.title3.copyWith(color: OmiColors.textPrimary),
            ),
          ),
          const SizedBox(height: OmiSpacing.xxs),
          if (closed)
            // The status line above goes when the sheet closes: this region says what happened instead.
            Semantics(
              liveRegion: true,
              container: true,
              excludeSemantics: true,
              label: [title, ...accessoryClosedChecks(context, nothingFound: nothingFound).map((check) => check.text)]
                  .join('\n'),
              child: Padding(
                padding: const EdgeInsets.only(top: OmiSpacing.xs),
                child: AccessoryClosedChecklist(
                    key: const Key('connect_accessory_closed_checklist'), nothingFound: nothingFound),
              ),
            )
          else
            Text(
              l10n.pairingPowerOnSubtitle,
              textAlign: TextAlign.center,
              style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
            ),
        ],
      ),
    );
  }
}
