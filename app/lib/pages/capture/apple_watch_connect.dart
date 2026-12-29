// Connecting an Apple Watch. It pairs through the Watch app, not Bluetooth, so neither Apple's accessory
// picker nor a Bluetooth scan finds it: the scan list (iOS 17 and older) and the Connect page's own row
// (iOS 18+) both start it here.
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart' show ConversationSource;
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/apple_watch_permission_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/services/bridges/apple_watch_bridge.dart';
import 'package:omi/services/devices/connectors/apple_watch_connection.dart';
import 'package:omi/services/devices/discovery/apple_watch_discoverer.dart';
import 'package:omi/services/devices/transports/watch_transport.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/widgets/apple_watch_setup_bottom_sheet.dart';

/// How long a linked Watch may take to record and the app to stream it. The stream's start waits for the
/// transcription socket, on a bad network until that gives up after 15 seconds, and then goes on without it.
const _recordLimit = Duration(seconds: 45);

/// How long a start on its way may take to be answered, when something else ends the connect first.
const _answerLimit = Duration(seconds: 5);

/// How long the app may take to drop a Watch that is let go.
const _dropLimit = Duration(seconds: 10);

/// Why the Watch did not connect, to tell the person.
class _NotConnected implements Exception {
  const _NotConnected(this.reason);

  final String Function(AppLocalizations l10n) reason;
}

/// Connects the paired Watch [device]: asks for the Omi app to be installed or opened on it, then for
/// the microphone, and calls [onConnected] once it records and the app streams it. One connect at a time;
/// it ends when nothing of it (the setup sheet, the microphone page) is left open.
///
/// The microphone comes before the link: a linked Watch takes the place of the Omi in use, so one who backs
/// out must not have linked it.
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
  } on _NotConnected catch (e) {
    if (context.mounted) OmiFeedback.info(context, e.reason(context.l10n));
  } catch (e) {
    Logger.debug('Error connecting Apple Watch: $e');
    if (context.mounted) OmiFeedback.error(context, context.l10n.errorConnectingAppleWatch(readableError(e)));
  } finally {
    provider.holdPairing(null);
  }
}

/// False when the person backed out.
Future<bool> _connectWatch(BuildContext context, BtDevice device, OnboardingProvider provider) async {
  final devices = provider.deviceProvider!;
  _requireFreeCapture(devices);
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

  // A phone recording may have begun on the pages before.
  _requireFreeCapture(devices);
  // Only one the app streams: a link without its sound is made anew.
  final linkedBefore = devices.capturedDeviceId == device.id && SharedPreferencesUtil().btDevice.id == device.id;
  AppleWatchFlutterBridge.recording.value = WatchRecording.unknown;
  devices.tryDevice(device.id);
  try {
    await _linkAndRecord(device, devices);
    await devices.keepTriedDevice();
  } catch (_) {
    await _letGo(device, devices, linkedBefore: linkedBefore);
    rethrow;
  } finally {
    devices.endTry();
  }
  provider.deviceId = device.id;
  provider.deviceName = device.name;
  provider.isConnected = true;
  return true;
}

/// Links [watch] and returns once it records and [devices] streams it.
///
/// [devices] takes a linked Watch over by itself, lets the Omi saved before go and streams the Watch. Doing that
/// here first would drop the Omi in the middle of that, and the Omi's disconnect cancels it.
Future<void> _linkAndRecord(BtDevice watch, DeviceProvider devices) async {
  final service = ServiceManager.instance().device;
  // On iOS 18+ no scan has listed the Watch, and the service connects only devices it knows.
  service.addAuthorizedDevice(watch);
  await service.ensureConnection(watch.id, force: true);
  final connection = await service.ensureConnection(watch.id);
  if (connection is! AppleWatchDeviceConnection || !await connection.checkPermissionAndStartRecording()) {
    // An Omi whose Bluetooth pairing went stale stops every connect, the Watch's too.
    final staleOmi = service.staleBondRecoveryRequired;
    throw _NotConnected((l10n) => staleOmi ? l10n.pairingBondRecovery : l10n.appleWatchNotReachable);
  }
  final changes = Listenable.merge(
    [devices, devices.captureProvider, AppleWatchFlutterBridge.recording, PhoneCallProvider.callStateListenable],
  );
  final answer = AppleWatchFlutterBridge.recording;
  final bool recorded;
  try {
    recorded = await _until(changes, _recordLimit, () {
      _requireFreeCapture(devices);
      return switch (answer.value) {
        WatchRecording.unknown => false,
        WatchRecording.started || WatchRecording.running => devices.isConnected && devices.capturedDeviceId == watch.id,
        WatchRecording.microphoneDenied => throw _NotConnected((l10n) => l10n.permissionNotGrantedYet),
        WatchRecording.failed => throw _NotConnected((l10n) => l10n.couldNotStartRecording),
      };
    });
  } on _NotConnected {
    // A phone recording or call can end this with the start still on its way. Its answer says whose recording it
    // is, and a start that failed is with the iPhone by then, where letting go replaces it.
    await _until(answer, _answerLimit, () => answer.value != WatchRecording.unknown);
    rethrow;
  }
  if (!recorded) throw _NotConnected((l10n) => l10n.appleWatchNotReachable);
}

/// The app streams no Watch while the phone records or an Omi call runs, so none is linked meanwhile.
void _requireFreeCapture(DeviceProvider devices) {
  switch (PhoneCallProvider.callStateListenable.value) {
    case PhoneCallState.connecting || PhoneCallState.ringing || PhoneCallState.active:
      throw _NotConnected((l10n) => l10n.callAlreadyInProgress);
    default:
  }
  if (devices.captureProvider?.liveCaptureSource == ConversationSource.phone.name) {
    throw _NotConnected((l10n) => l10n.recordingWithYourPhone);
  }
}

/// Ends the link to [watch]. Returns once the app no longer counts the Watch as connected, as onboarding goes on
/// by itself with a connected device.
///
/// It stops only a recording that began with this connect. One that ran before goes on; its file comes later. A
/// Watch [linkedBefore] that did not start stays linked: without the link its next recording has no live words.
Future<void> _letGo(BtDevice watch, DeviceProvider devices, {required bool linkedBefore}) async {
  final link = ServiceManager.instance().device.connectionFor(watch.id)?.transport;
  final started = AppleWatchFlutterBridge.recording.value == WatchRecording.started;
  // Replaces a start the iPhone still holds for a Watch it did not reach, which would begin when Omi opens there.
  if (link is WatchTransport && !started) unawaited(link.getWatchInfo());
  if (linkedBefore && !started) return;
  // The Watch itself saved before may still come back on its own.
  final saved = SharedPreferencesUtil().btDevice.id == watch.id;
  await ServiceManager.instance().device.disconnectDevice(watch.id, userInitiated: !saved, leaveRecording: !started);
  await _until(devices, _dropLimit, () => devices.connectedDevice?.id != watch.id);
}

/// Waits for [state], checked on each of the [changes]; false when it does not come within [limit]. What
/// [state] throws ends the wait.
Future<bool> _until(Listenable changes, Duration limit, bool Function() state) async {
  final reached = Completer<bool>();
  void check() {
    if (reached.isCompleted) return;
    try {
      if (state()) reached.complete(true);
    } catch (e, stack) {
      reached.completeError(e, stack);
    }
  }

  // omi-perf-allow: unselected-provider-listener -- one check per change while a tapped Watch connects, no rebuild
  changes.addListener(check);
  try {
    check();
    return await reached.future.timeout(limit, onTimeout: () => false);
  } finally {
    changes.removeListener(check);
  }
}

/// "Connect Apple Watch" under Apple's accessory picker (iOS 18+), which cannot list a Watch. Draws
/// nothing unless a Watch is paired with this iPhone.
class AppleWatchConnectRow extends StatefulWidget {
  const AppleWatchConnectRow({super.key, required this.onConnected, this.enabled = true});

  final VoidCallback onConnected;

  /// False while the page picks or connects another device.
  final bool enabled;

  @override
  State<AppleWatchConnectRow> createState() => _AppleWatchConnectRowState();
}

class _AppleWatchConnectRowState extends State<AppleWatchConnectRow> with WidgetsBindingObserver {
  BtDevice? _watch;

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
    await connectAppleWatch(context, device: watch, onConnected: widget.onConnected);
  }

  @override
  Widget build(BuildContext context) {
    final watch = _watch;
    if (watch == null) return const SizedBox.shrink();
    // The provider's, not this row's: a connect goes on when its page is left and opened again.
    final held = context.select<OnboardingProvider, bool>((pairing) => pairing.isClicked);
    final connecting = context.select<OnboardingProvider, bool>((p) => p.connectingToDeviceId == watch.id);
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.md),
      child: ClipRRect(
        borderRadius: OmiRadius.lgAll,
        child: Material(
          color: OmiColors.surface1,
          child: OmiSettingsRow(
            key: const Key('connect_apple_watch'),
            leading: Assets.images.appleWatch.image(width: 36, height: 36, excludeFromSemantics: true),
            title: context.l10n.pairingTitleAppleWatch,
            trailing: connecting ? const OmiSpinner(size: OmiSpinnerSize.small) : null,
            onTap: widget.enabled && !held ? () => unawaited(_connect(watch)) : null,
          ),
        ),
      ),
    );
  }
}
