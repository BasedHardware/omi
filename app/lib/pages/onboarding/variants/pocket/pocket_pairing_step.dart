import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_menu.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_page.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_state.dart';
import 'package:omi/pages/onboarding/device_gate/device_waiting_room.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';
import 'package:omi/pages/shop/omi_shop.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The reader's orders and their tracking, behind an emailed sign-in code.
final omiOrdersUrl = Uri.parse('https://www.omi.me/account');

/// Onboarding's hard step: nobody new goes past it without an Omi connected. It opens on "Turn on
/// Omi" ([PocketWakeStep]), then, on iOS 18+, Apple's accessory sheet ([AccessoryPairingStep]), which
/// is the only way the app may find a new device there (AccessorySetupKit), so it never falls back to
/// a scan list; on Android and iOS 17 and older, Home's Connect page itself ([ConnectDevicePage]).
///
/// "Don't have your Omi yet?" opens the waiting room ([DeviceWaitingRoom]): get one, or wait for the
/// parcel. It is kept across launches and leads back here when the Omi arrives. Back steps between
/// these screens and never past them.
///
/// Three readers get "Not Now" instead: one who connected an Omi here before ([mayLeave]), one whose
/// account already uses Omi ([DeviceGateStanding.customer]), and everyone while the tuning payload
/// lists `device_gate`.
class PocketPairingStep extends StatefulWidget {
  const PocketPairingStep({
    super.key,
    required this.onDone,
    required this.onUseDifferentAccount,
    required this.onAlreadyFinished,
    this.mayLeave = false,
    this.readStanding = readDeviceGateStanding,
    this.openShop,
  });

  /// `true` when an Omi was connected, `false` when a reader who may leave went on without one.
  final void Function(bool connected) onDone;
  final Future<void> Function() onUseDifferentAccount;

  /// The server says this account finished onboarding before.
  final VoidCallback onAlreadyFinished;

  /// This reader connected an Omi here already; the step only waits for it to come back.
  final bool mayLeave;

  /// Tests replace the account read and the store.
  final Future<DeviceGateStanding> Function() readStanding;
  final Future<bool> Function(BuildContext context)? openShop;

  @override
  State<PocketPairingStep> createState() => _PocketPairingStepState();
}

enum _PairingView { wake, accessory, list, waiting }

class _PocketPairingStepState extends State<PocketPairingStep> with WidgetsBindingObserver {
  final String _uid = SharedPreferencesUtil().uid;
  late DeviceWait _wait = DeviceWait.of(_uid);
  late _PairingView _view = _wait == DeviceWait.none ? _PairingView.wake : _PairingView.waiting;
  DeviceGateStanding _standing = DeviceGateStanding.unknown;
  bool _reading = false;
  int _unansweredReads = 0;
  Timer? _readAgain;

  /// The reader is through, and the step only stays drawn under what comes next (an offer, the training).
  bool _done = false;

  /// iOS 18+ with AccessorySetupKit; resolved once (Continue waits for it if needed).
  bool? _accessorySetup = AccessorySetup.instance.isActiveSync;

  bool _advanceScheduled = false;

  /// A sheet or page opened from the step (help, the store, the account menu's pages) is over it.
  bool _covered = false;

  @override
  void initState() {
    super.initState();
    if (_accessorySetup == null) {
      unawaited(AccessorySetup.instance.isActive().then((active) {
        if (mounted) setState(() => _accessorySetup = active);
      }));
    }
    if (_view == _PairingView.waiting) _track(OnboardingWaitingRoomAction.shown);
    WidgetsBinding.instance.addObserver(this);
    unawaited(_readStanding());
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _maybeAdvanceOnReconnect();
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    _unansweredReads = 0;
    unawaited(_readStanding());
  }

  /// Asks who the reader is until the server says: again after 5 seconds, then at doubling intervals up
  /// to 5 minutes, and at once when they come back to the app.
  Future<void> _readStanding() async {
    if (_standing != DeviceGateStanding.unknown || _reading || _done) return;
    _readAgain?.cancel();
    _reading = true;
    final standing = await widget.readStanding();
    _reading = false;
    if (!mounted || _done) return;
    switch (standing) {
      case DeviceGateStanding.unknown:
        final wait = Duration(seconds: 5 << min(_unansweredReads++, 6));
        _readAgain = Timer(wait, () => unawaited(_readStanding()));
      case DeviceGateStanding.newcomer:
        _standing = standing;
      case DeviceGateStanding.customer:
        setState(() => _standing = standing);
      case DeviceGateStanding.finished:
        setState(() => _done = true);
        _uncover();
        widget.onAlreadyFinished();
    }
  }

  bool get _mayLeave =>
      widget.mayLeave ||
      _standing == DeviceGateStanding.customer ||
      RetentionList.onboardingSkip.value.contains(RetentionTuning.deviceGate);

  /// The pendant already connected, or a saved one reconnecting on its own while the step is open,
  /// completes pairing once; under a page opened from the step, when the reader is back. A
  /// tap-to-connect still connecting or settling is left to [OnboardingProvider.handleTap], which calls
  /// goNext itself after its settle and persistence.
  void _maybeAdvanceOnReconnect() {
    if (_done || _covered || _advanceScheduled) return;
    final devices = context.read<DeviceProvider>();
    final onboarding = context.read<OnboardingProvider>();
    if (!devices.isConnected || devices.connectedDevice == null) return;
    if (onboarding.isClicked || onboarding.connectingToDeviceId != null || onboarding.isSettlingConnection) return;
    _advanceScheduled = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _advanceScheduled = false;
      if (!mounted || _done || _covered) return;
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
    // The waiting room has nothing moving on it, so no next frame would come by itself.
    WidgetsBinding.instance.ensureVisualUpdate();
  }

  @override
  void dispose() {
    _done = true;
    _readAgain?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Closes what the reader opened over the step (help while Omi was connecting): the next page would
  /// open under it.
  void _uncover() {
    final step = ModalRoute.of(context);
    if (step != null && !step.isCurrent) Navigator.of(context).popUntil((route) => route == step);
  }

  void _finish(bool connected) {
    // A connect that settles after the reader left must not advance twice.
    if (_done || !mounted) return;
    setState(() => _done = true);
    _uncover();
    if (connected && _wait != DeviceWait.none) _track(OnboardingWaitingRoomAction.connected);
    unawaited(DeviceWait.none.save(_uid));
    widget.onDone(connected);
  }

  /// Back (button, system back or the iOS swipe) steps to "Turn on Omi", where the step starts.
  void _back() {
    if (_done) return;
    if (_view == _PairingView.waiting) return _haveOmi();
    if (_view != _PairingView.wake) setState(() => _view = _PairingView.wake);
  }

  void _track(OnboardingWaitingRoomAction action) => const TypedEvents().emit(OnboardingWaitingRoom(action: action));

  void _setWait(DeviceWait wait) {
    _wait = wait;
    unawaited(wait.save(_uid));
  }

  void _openWaitingRoom() {
    _track(OnboardingWaitingRoomAction.shown);
    setState(() {
      if (_wait == DeviceWait.none) _setWait(DeviceWait.browsing);
      _view = _PairingView.waiting;
    });
  }

  /// An order stays on file until the Omi connects; without one there is nothing to come back to.
  void _haveOmi() {
    _track(OnboardingWaitingRoomAction.haveOmi);
    setState(() {
      if (_wait == DeviceWait.browsing) _setWait(DeviceWait.none);
      _view = _PairingView.wake;
    });
  }

  void _setOrdered(bool ordered) {
    _track(ordered ? OnboardingWaitingRoomAction.ordered : OnboardingWaitingRoomAction.notOrdered);
    setState(() => _setWait(ordered ? DeviceWait.ordered : DeviceWait.browsing));
  }

  Future<void> _getOmi() async {
    _track(OnboardingWaitingRoomAction.getOmi);
    final openShop = widget.openShop ?? (context) => openOmiShop(context, source: 'onboarding_waiting_room');
    if (await openShop(context) && mounted) _setOrdered(true);
  }

  Future<void> _trackOrder() async {
    _track(OnboardingWaitingRoomAction.trackOrder);
    var opened = false;
    try {
      opened = await launchUrl(omiOrdersUrl, mode: LaunchMode.externalApplication);
    } catch (_) {} // omi-ux-allow: silent-catch -- reported just below, with a launch that returned false
    if (!opened && mounted) OmiFeedback.error(context, context.l10n.couldNotLoadPage);
  }

  @override
  Widget build(BuildContext context) {
    // Builds again when what covers the step closes, and the check below runs then.
    _covered = ModalRoute.of(context)?.isCurrent == false;
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _back();
      },
      child: IgnorePointer(
        ignoring: _done,
        // The payload can open the gate while a reader waits at it.
        child: ListenableBuilder(
          listenable: RetentionTuning.changes,
          // Rebuilds on connection and tap-settle changes, so a delayed reconnect still advances.
          builder: (context, _) => Consumer2<DeviceProvider, OnboardingProvider>(
            builder: (context, devices, onboarding, _) {
              WidgetsBinding.instance.addPostFrameCallback((_) {
                if (mounted) _maybeAdvanceOnReconnect();
              });
              return KeyedSubtree(key: ValueKey(_view), child: _screen(context));
            },
          ),
        ),
      ),
    );
  }

  Widget _screen(BuildContext context) {
    final l10n = context.l10n;
    final menu = DeviceGateMenu(onUseDifferentAccount: widget.onUseDifferentAccount);
    final leave = _mayLeave ? PairingExit(label: l10n.notNow, onPressed: () => _finish(false)) : null;
    final exit = leave ?? PairingExit(label: l10n.onboardingNoOmiYet, onPressed: _openWaitingRoom);
    switch (_view) {
      case _PairingView.wake:
        return PocketWakeStep(
          onNext: () async {
            final accessorySetup = _accessorySetup ?? await AccessorySetup.instance.isActive();
            if (!mounted) return;
            setState(() => _view = accessorySetup ? _PairingView.accessory : _PairingView.list);
          },
          exit: exit,
          menu: menu,
        );
      case _PairingView.accessory:
        return AccessoryPairingStep(onConnected: () => _finish(true), exit: exit, menu: menu, onBack: _back);
      case _PairingView.list:
        // The Home Connect page itself: same scan, device list and tap-to-connect as in the app.
        return ConnectDevicePage(onConnected: () => _finish(true), exit: exit, menu: menu);
      case _PairingView.waiting:
        return DeviceWaitingRoom(
          ordered: _wait == DeviceWait.ordered,
          onGetOmi: _getOmi,
          onOrderedChanged: _setOrdered,
          onTrackOrder: () => unawaited(_trackOrder()),
          onHaveOmi: _haveOmi,
          exit: leave,
          menu: menu,
        );
    }
  }
}
