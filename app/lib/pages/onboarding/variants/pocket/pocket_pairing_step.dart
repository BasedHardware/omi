import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';

import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/ui/omi_tokens.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Pairing with no "do you have an Omi" question. It opens on "Turn on your Omi" ([PocketWakeStep]),
/// then, on iOS 18+, Apple's accessory sheet ([AccessoryPairingStep]), which is the only way the app
/// may find a new device there (AccessorySetupKit), so it never falls back to a scan list; on Android
/// and iOS 17 and older, Home's Connect page itself ([ConnectDevicePage]): the same scan, nearby
/// device list, tap-to-connect path and help, plus "Not now". Not now leaves the step; back steps back
/// to the wake screen, and from there leaves.
class PocketPairingStep extends StatefulWidget {
  const PocketPairingStep({super.key, required this.onDone, this.advanceOnReconnect = true});

  /// `true` when an Omi was connected, `false` when the reader left without one.
  final void Function(bool connected) onDone;

  /// False keeps the step open while an Omi is connected; the reader leaves it with a button or Back.
  final bool advanceOnReconnect;

  @override
  State<PocketPairingStep> createState() => _PocketPairingStepState();
}

enum _PairingView { wake, accessory, list }

class _PocketPairingStepState extends State<PocketPairingStep> {
  bool _done = false;
  _PairingView _view = _PairingView.wake;

  /// iOS 18+ with AccessorySetupKit; resolved once (Continue waits for it if needed).
  bool? _accessorySetup = AccessorySetup.instance.isActiveSync;

  bool _advanceScheduled = false;

  @override
  void initState() {
    super.initState();
    if (_accessorySetup == null) {
      unawaited(AccessorySetup.instance.isActive().then((active) {
        if (mounted) setState(() => _accessorySetup = active);
      }));
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _maybeAdvanceOnReconnect();
    });
  }

  /// The pendant already connected, or a saved one reconnecting on its own while the step is open,
  /// completes pairing once. A tap-to-connect still connecting or settling is left to
  /// [OnboardingProvider.handleTap], which calls goNext itself after its settle and persistence. A
  /// tap that finished after the reader left (Not now) advances here when they come back.
  void _maybeAdvanceOnReconnect() {
    if (_done || _advanceScheduled || !widget.advanceOnReconnect) return;
    final devices = context.read<DeviceProvider>();
    final onboarding = context.read<OnboardingProvider>();
    if (!devices.isConnected || devices.connectedDevice == null) return;
    if (onboarding.isClicked || onboarding.connectingToDeviceId != null || onboarding.isSettlingConnection) return;
    _advanceScheduled = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _advanceScheduled = false;
      if (!mounted || _done) return;
      // Re-check after the frame: the pendant may have dropped, or a tap may have started.
      final d = context.read<DeviceProvider>();
      final o = context.read<OnboardingProvider>();
      if (d.isConnected &&
          d.connectedDevice != null &&
          !o.isClicked &&
          o.connectingToDeviceId == null &&
          !o.isSettlingConnection) {
        _finish(true);
      }
    });
  }

  @override
  void dispose() {
    _done = true;
    super.dispose();
  }

  void _finish(bool connected) {
    // A connect that settles after the reader left (Back, Not now) must not advance twice.
    if (_done || !mounted) return;
    _done = true;
    if (connected && _view != _PairingView.accessory) unawaited(OmiHaptics.success());
    PlatformManager.instance.analytics
        .track('Onboarding Device Choice', properties: {'choice': connected ? 'connected' : 'skipped'});
    widget.onDone(connected);
  }

  /// Back (button, system back or the iOS swipe) leaves as skipped; mid-connect it never claims a
  /// connection or opens the walkthrough.
  void _back() {
    if (_view != _PairingView.wake) {
      setState(() => _view = _PairingView.wake);
      return;
    }
    final devices = context.read<DeviceProvider>();
    final onboarding = context.read<OnboardingProvider>();
    _finish(devices.isConnected &&
        devices.connectedDevice != null &&
        !onboarding.isClicked &&
        onboarding.connectingToDeviceId == null &&
        !onboarding.isSettlingConnection);
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _back();
      },
      // Rebuilds on connection and tap-settle changes, so a delayed reconnect, or a tap that settled
      // after the reader left and came back, still advances.
      child: Consumer2<DeviceProvider, OnboardingProvider>(
        builder: (context, devices, onboarding, _) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted) _maybeAdvanceOnReconnect();
          });
          return _scaffold(context);
        },
      ),
    );
  }

  Widget _scaffold(BuildContext context) {
    switch (_view) {
      case _PairingView.wake:
        return _onboardingPage(PocketWakeStep(
          onNext: () async {
            final accessorySetup = _accessorySetup ?? await AccessorySetup.instance.isActive();
            if (!mounted) return;
            setState(() => _view = accessorySetup ? _PairingView.accessory : _PairingView.list);
          },
          onSkip: () => _finish(false),
        ));
      case _PairingView.accessory:
        return _onboardingPage(AccessoryPairingStep(
          onConnected: () => _finish(true),
          onSkip: () => _finish(false),
          onBack: _back,
        ));
      case _PairingView.list:
        // The Home Connect page itself: same scan, device list and tap-to-connect as in the app.
        return ConnectDevicePage(onConnected: () => _finish(true), onSkip: () => _finish(false));
    }
  }

  /// The wake and accessory screens are onboarding cards; they need the page the step owns.
  Widget _onboardingPage(Widget child) =>
      Scaffold(backgroundColor: OmiColors.surface0, body: KeyedSubtree(key: ValueKey(_view), child: child));
}
