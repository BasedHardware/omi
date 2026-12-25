// Connecting an Apple Watch. It pairs through the Watch app, not Bluetooth, so neither Apple's accessory
// picker nor a Bluetooth scan finds it: the scan list (iOS 17 and older) and the Connect page's own row
// (iOS 18+) both start it here.
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/pages/onboarding/apple_watch_permission_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/connectors/apple_watch_connection.dart';
import 'package:omi/services/devices/discovery/apple_watch_discoverer.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/widgets/apple_watch_setup_bottom_sheet.dart';

/// How long the app may take to stream a linked Watch. Its start waits for the transcription socket, on a bad
/// network until that gives up after 15 seconds, and then goes on without it.
const _streamLimit = Duration(seconds: 45);

/// How long the app may take to drop a Watch that is let go.
const _dropLimit = Duration(seconds: 10);

/// How long the first sound of a Watch may take. It comes every 1.5 seconds, but the Watch asks for its own
/// microphone the first time.
const _soundLimit = Duration(seconds: 30);

/// Connects the paired Watch [device]: asks for the Omi app to be installed or opened on it, then for
/// the microphone, and calls [onConnected] once the app gets its sound. One connect at a time; it ends when
/// nothing of it (the setup sheet, the microphone page) is left open.
///
/// The microphone comes before the link: a connected Watch is saved as the account's device and lets the
/// reader past onboarding's Connect, so one who backs out must leave nothing connected.
Future<void> connectAppleWatch(
  BuildContext context, {
  required BtDevice device,
  required VoidCallback onConnected,
}) async {
  final provider = context.read<OnboardingProvider>();
  if (provider.isClicked) return;
  provider.holdPairing(device);
  try {
    if (await _connectWatch(context, device, provider) && context.mounted) onConnected();
  } catch (e) {
    Logger.debug('Error connecting Apple Watch: $e');
    if (context.mounted) OmiFeedback.error(context, context.l10n.errorConnectingAppleWatch(readableError(e)));
  } finally {
    provider.holdPairing(null);
  }
}

Future<bool> _connectWatch(BuildContext context, BtDevice device, OnboardingProvider provider) async {
  if (!await WatchRecorderHostAPI().isWatchReachable()) {
    if (!context.mounted) return false;
    var opened = false;
    await AppleWatchSetupBottomSheet.show(
      context,
      sheet: AppleWatchSetupBottomSheet(deviceId: device.id, onConnected: () => opened = true),
    );
    if (!opened) return false;
  }
  if (!await WatchRecorderHostAPI().checkMainAppMicrophonePermission()) {
    if (!context.mounted) return false;
    final allowed = await Navigator.of(context).push<bool>(
      omiPageRoute(builder: (_) => const AppleWatchPermissionPage()),
    );
    if (allowed != true) return false;
  }

  final service = ServiceManager.instance().device;
  final devices = provider.deviceProvider!;
  final previous = SharedPreferencesUtil().btDevice;
  // On iOS 18+ no scan has listed the Watch, and the service connects only devices it knows.
  service.addAuthorizedDevice(device);
  await service.ensureConnection(device.id, force: true);
  final connection = await service.ensureConnection(device.id);
  if (connection is! AppleWatchDeviceConnection) {
    Logger.debug('Apple Watch did not connect');
    if (context.mounted) {
      // An Omi whose Bluetooth pairing went stale stops every connect, the Watch's too.
      OmiFeedback.info(
        context,
        service.staleBondRecoveryRequired ? context.l10n.pairingBondRecovery : context.l10n.appleWatchNotReachable,
      );
    }
    return false;
  }

  // [devices] takes the linked Watch over by itself, saves it and streams it. Saving it here first would drop
  // the Omi saved before in the middle of that, and the Omi's disconnect cancels it.
  if (!await connection.checkPermissionAndStartRecording() ||
      !await _until(devices, _streamLimit, () => devices.isConnected && devices.capturedDeviceId == device.id) ||
      !await _hears(connection)) {
    Logger.debug('The app gets no sound from the linked Apple Watch');
    await _letGo(device, devices, previous);
    if (context.mounted) OmiFeedback.info(context, context.l10n.appleWatchNotReachable);
    return false;
  }
  provider.deviceId = device.id;
  provider.deviceName = device.name;
  provider.isConnected = true;
  return true;
}

/// Whether sound of the linked Watch arrives in the app.
Future<bool> _hears(AppleWatchDeviceConnection watch) async {
  final heard = Completer<bool>();
  final listener = await watch.getBleAudioBytesListener(
    onAudioBytesReceived: (bytes) {
      if (bytes.isNotEmpty && !heard.isCompleted) heard.complete(true);
    },
  );
  if (listener == null) return false;
  // The Watch dropped.
  listener.onDone(() {
    if (!heard.isCompleted) heard.complete(false);
  });
  try {
    return await heard.future.timeout(_soundLimit, onTimeout: () => false);
  } finally {
    unawaited(listener.cancel());
  }
}

/// Ends the link to [watch] and puts the device saved before back. Returns once the app no longer counts the
/// Watch as connected, as onboarding goes on by itself with a connected device.
Future<void> _letGo(BtDevice watch, DeviceProvider devices, BtDevice previous) async {
  await ServiceManager.instance().device.disconnectDevice(watch.id, userInitiated: true);
  await _until(devices, _dropLimit, () => !devices.isConnected || devices.connectedDevice?.id != watch.id);
  if (previous.id == watch.id) return;
  await SharedPreferencesUtil().btDeviceForget(watch.id);
  if (previous.id.isNotEmpty) await SharedPreferencesUtil().btDeviceSet(previous);
}

/// Waits for [state], which [devices] reports; false when it does not come within [limit].
Future<bool> _until(DeviceProvider devices, Duration limit, bool Function() state) async {
  final reached = Completer<bool>();
  void check() {
    if (!reached.isCompleted && state()) reached.complete(true);
  }

  // omi-perf-allow: unselected-provider-listener -- one check per change while a tapped Watch connects, no rebuild
  devices.addListener(check);
  try {
    check();
    return await reached.future.timeout(limit, onTimeout: () => false);
  } finally {
    devices.removeListener(check);
  }
}

/// "Connect Apple Watch" under Apple's accessory picker (iOS 18+; the Connect page and onboarding), which
/// cannot list a Watch. Draws nothing unless a Watch is paired with this iPhone.
class AppleWatchConnectRow extends StatefulWidget {
  const AppleWatchConnectRow({super.key, required this.onConnected, this.enabled = true, this.onBusy});

  final VoidCallback onConnected;

  /// True while the Watch connects, for the page to hold its other devices.
  final ValueChanged<bool>? onBusy;

  /// False while another device is being picked or connected.
  final bool enabled;

  @override
  State<AppleWatchConnectRow> createState() => _AppleWatchConnectRowState();
}

class _AppleWatchConnectRowState extends State<AppleWatchConnectRow> with WidgetsBindingObserver {
  BtDevice? _watch;
  bool _connecting = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    unawaited(_findWatch());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    // Back from the Watch app, where a Watch may just have been paired.
    if (state == AppLifecycleState.resumed) unawaited(_findWatch());
  }

  Future<void> _findWatch() async {
    final found = await AppleWatchDiscoverer().discover();
    if (mounted) setState(() => _watch = found.devices.firstOrNull);
  }

  Future<void> _connect(BtDevice watch) async {
    OmiHaptics.selection();
    setState(() => _connecting = true);
    widget.onBusy?.call(true);
    await connectAppleWatch(context, device: watch, onConnected: widget.onConnected);
    if (!mounted) return;
    setState(() => _connecting = false);
    widget.onBusy?.call(false);
  }

  @override
  Widget build(BuildContext context) {
    final watch = _watch;
    if (watch == null) return const SizedBox.shrink();
    final picture = Assets.images.appleWatch.image(width: 36, height: 36, excludeFromSemantics: true);
    final trailing = _connecting ? const OmiSpinner(size: OmiSpinnerSize.small) : null;
    final onTap = widget.enabled && !_connecting ? () => unawaited(_connect(watch)) : null;
    if (OmiFreshScope.of(context)) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xs),
        child: OmiFreshRows(children: [
          OmiFreshRow(
            key: const Key('connect_apple_watch'),
            leading: picture,
            title: context.l10n.pairingTitleAppleWatch,
            trailing: trailing,
            onTap: onTap,
          ),
        ]),
      );
    }
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.md),
      child: ClipRRect(
        borderRadius: OmiRadius.lgAll,
        child: Material(
          color: OmiColors.surface1,
          child: OmiSettingsRow(
            key: const Key('connect_apple_watch'),
            leading: picture,
            title: context.l10n.pairingTitleAppleWatch,
            trailing: trailing,
            onTap: onTap,
          ),
        ),
      ),
    );
  }
}
