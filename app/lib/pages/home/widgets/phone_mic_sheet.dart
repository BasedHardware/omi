// The phone mic's one Start (SCA-6403): a sheet behind the header's device pill, offered only while
// no pendant is connected and the capture layer says the phone may start. Home has no other entry.
// Once the mic is live the pill itself is the recording indicator; Finish on its Listening page is
// the one stop.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/conversations/widgets/live_running_length.dart';
import 'package:omi/pages/episodes/live_episode_clock.dart';
import 'package:omi/pages/home/widgets/device_glyph.dart';
import 'package:omi/pages/conversations/widgets/storage_clear_flow.dart';
import 'package:omi/services/capture/capture_controller.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Whether tapping the device pill should open [PhoneMicSheet] instead of going straight to the
/// device or pairing page. False whenever the phone may not start (a kill switch, a call, another
/// owner), so the pill then behaves exactly as it did before the phone mic returned.
bool phoneMicSheetAvailable(BuildContext context) => context.read<CaptureProvider?>()?.showPhoneMicStart ?? false;

/// Opens the sheet. [deviceName] is the paired device, or null when none is paired; [deviceImage]
/// is its product image (an asset path) and [disconnectedSince] when the app saw its link drop.
///
/// A paired device gets the device card: its image (greyed while away), name, one status line, one
/// full-width Connect, and Record with Phone Mic as a plain line under it. Connect keeps the sheet
/// open: it waits on itself, the image fills with colour and the sheet closes when the device is
/// back, and an attempt that ends without it says the device is not nearby with Try Again.
/// [onReconnect] completes when its attempt has ended, connected or not. Once [deviceCurrent] answers
/// false (different device, pairing or account) the sheet drops the device and offers the phone first.
Future<void> showPhoneMicSheet(
  BuildContext context, {
  required String? deviceName,
  String? deviceImage,
  DateTime? disconnectedSince,
  required bool connecting,
  bool Function(String? connectedId)? deviceCurrent,
  required Future<void> Function() onReconnect,
  required VoidCallback onDeviceSettings,
  required VoidCallback onConnectDevice,
}) {
  // Errors are shown on the page under the sheet, which stays mounted after the sheet closes.
  final page = context;
  return showOmiSheet<void>(
    context: context,
    builder: (sheet) => PhoneMicSheet(
      deviceName: deviceName,
      deviceImage: deviceImage,
      disconnectedSince: disconnectedSince,
      connecting: connecting,
      deviceCurrent: deviceCurrent,
      onStart: () => startPhoneMicFrom(page, close: () => Navigator.of(sheet).pop()),
      onReconnect: onReconnect,
      onBack: () => Navigator.of(sheet).maybePop(),
      onDeviceSettings: () {
        Navigator.of(sheet).pop();
        onDeviceSettings();
      },
      onConnectDevice: () {
        Navigator.of(sheet).pop();
        onConnectDevice();
      },
    ),
  );
}

/// Storage stopped the microphone. Starting again is always a fresh, checked user action.
Future<void> showPhoneMicStorageStop(BuildContext page) async {
  final capture = page.read<CaptureProvider>();
  final intent = capture.phoneMicIntent;
  final uid = SharedPreferencesUtil().uid;
  final l = page.l10n;
  final start = await showOmiConfirm(
    page,
    title: l.capturePhoneStorageFull,
    message: '${l.recording} · ${l.off}',
    confirmLabel: l.startRecording,
  );
  if (!start || !page.mounted || uid.isEmpty || SharedPreferencesUtil().uid != uid) return;
  if (capture.phoneMicIntent != intent) return;
  if (page.read<CaptureProvider>() == capture) await startPhoneMicFrom(page);
}

/// Starts the phone mic, closes the sheet, and on failure says why where the reader is: a denied
/// microphone with Open Settings (ux-contract §17.8), anything else with Try Again.
Future<void> startPhoneMicFrom(BuildContext page, {VoidCallback? close}) async {
  // Home went with its account while the sheet was open.
  if (!page.mounted) return close?.call();
  final capture = page.read<CaptureProvider>();
  if (!capture.canStartPhoneMic) return;
  OmiHaptics.medium();
  try {
    await capture.startPhoneMic();
    close?.call();
  } on MicrophoneStorageDenied catch (denied) {
    close?.call();
    if (!page.mounted) return;
    final l = page.l10n;
    final detail = denied.unknown ? l.activityAttentionStorageUnknownTitle : l.capturePhoneStorageFull;
    final uid = SharedPreferencesUtil().uid;
    final manage = await showOmiConfirm(
      page,
      title: l.couldNotStartRecording,
      message: detail,
      confirmLabel: l.manageStorage,
    );
    if (manage && page.mounted && uid == SharedPreferencesUtil().uid && page.read<CaptureProvider>() == capture) {
      await showManageStorageSheet(page);
    }
  } on MicrophonePermissionDenied {
    close?.call();
    if (page.mounted) {
      OmiFeedback.error(page, page.l10n.micBlockedCannotRecord,
          actionLabel: page.l10n.openSettings, onAction: () => unawaited(openAppSettings()));
    }
  } catch (_) {
    close?.call();
    if (page.mounted) {
      OmiFeedback.error(page, page.l10n.somethingWentWrong,
          actionLabel: page.l10n.retry, onAction: () => unawaited(startPhoneMicFrom(page)));
    }
  }
}

/// Where a Connect stands. The live provider state wins: a connected device is always [back], and a
/// reconnect the app runs on its own shows as [connecting] too.
enum _Link { away, connecting, back, notNearby }

/// The phone mic sheet. A paired device: the device card. No device: Record with Phone Mic, then
/// Connect Device.
class PhoneMicSheet extends StatefulWidget {
  const PhoneMicSheet({
    super.key,
    required this.deviceName,
    this.deviceImage,
    this.disconnectedSince,
    required this.connecting,
    this.deviceCurrent,
    required this.onStart,
    required this.onReconnect,
    required this.onBack,
    required this.onDeviceSettings,
    required this.onConnectDevice,
  });

  final String? deviceName;
  final String? deviceImage;
  final DateTime? disconnectedSince;
  final bool connecting;
  final bool Function(String? connectedId)? deviceCurrent;
  final Future<void> Function() onStart;
  final Future<void> Function() onReconnect;

  /// Closes the sheet once the device is back.
  final VoidCallback onBack;
  final VoidCallback onDeviceSettings;
  final VoidCallback onConnectDevice;

  /// A Connect that ends sooner (another attempt already running, a block) still shows its wait
  /// this long before it says not nearby, so the card does not flash.
  static const Duration minimumWait = Duration(seconds: 6);

  /// No Connect waits longer than this before the card says not nearby (ux-contract §17.9). The card's
  /// own verdict then stands even if the transport is still trying; Try Again joins that attempt.
  static const Duration attemptTimeout = Duration(seconds: 30);

  /// How long the connected card stays before the sheet closes itself.
  static const Duration backHold = Duration(milliseconds: 900);

  @override
  State<PhoneMicSheet> createState() => _PhoneMicSheetState();
}

class _PhoneMicSheetState extends State<PhoneMicSheet> {
  bool _attempting = false;
  bool _notNearby = false;
  bool _closing = false;
  StreamSubscription<void>? _savedChanges;

  String? get _connectedId => context.read<DeviceProvider?>()?.connectedDevice?.id;

  bool get _deviceCurrent => mounted && (widget.deviceCurrent?.call(_connectedId) ?? true);

  // For a saved device, the same connection and account must survive the success animation.
  bool get _canClose => widget.deviceCurrent == null || (_connectedId != null && _deviceCurrent);

  void _openSettings() {
    if (!mounted) return;
    if (!_deviceCurrent) return setState(() {});
    widget.onDeviceSettings();
  }

  @override
  void initState() {
    super.initState();
    if (widget.deviceCurrent == null) return;
    _savedChanges = SharedPreferencesUtil().accountBtDeviceChanges.listen((_) => setState(() {}));
  }

  @override
  void dispose() {
    unawaited(_savedChanges?.cancel());
    super.dispose();
  }

  Future<void> _connect() async {
    // One Connect at a time. A reconnect the app is already running is joined, not duplicated: the
    // saved-pendant reconnect waits for the running attempt's outcome.
    if (_attempting) return;
    if (!mounted) return;
    if (!_deviceCurrent) return setState(() {});
    OmiHaptics.medium();
    setState(() {
      _attempting = true;
      _notNearby = false;
    });
    // Success is read from the device, not from the attempt: a failed or timed-out attempt simply
    // ends, and the card below says not nearby. The reconnect owner logs the cause. The minimum wait
    // runs alongside the attempt on one timer, never measured against the wall clock.
    await Future.wait([
      Future.sync(widget.onReconnect).timeout(PhoneMicSheet.attemptTimeout).then<void>((_) {}, onError: (Object _) {}),
      Future<void>.delayed(PhoneMicSheet.minimumWait),
    ]);
    if (!mounted) return;
    final failed = _connectedId == null && _deviceCurrent;
    setState(() {
      _attempting = false;
      _notNearby = failed;
    });
    if (failed) OmiHaptics.error();
  }

  void _closeWhenBack() {
    if (_closing) return;
    _closing = true;
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (!mounted) return;
      if (!_canClose) {
        _closing = false;
        return;
      }
      OmiHaptics.success();
      await Future<void>.delayed(PhoneMicSheet.backHold);
      // Close only this sheet: if something was pushed over it meanwhile, leave it for the X.
      if (!mounted) return;
      if (!_canClose) {
        _closing = false;
        return;
      }
      if (ModalRoute.of(context)?.isCurrent ?? false) widget.onBack();
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    // The capture layer may withdraw the phone while the sheet is open (the pendant came back, a
    // call started); its line then goes away rather than failing on tap.
    final canStart = context.select<CaptureProvider?, bool>((c) => c?.showPhoneMicStart ?? false);
    // Live, not the values at open: an automatic reconnect counts, and a device that comes back
    // while the sheet is open closes it.
    final connectedId = context.select<DeviceProvider?, String?>((d) => d?.connectedDevice?.id);
    final connected = connectedId != null;
    final deviceName = (widget.deviceCurrent?.call(connectedId) ?? true) ? widget.deviceName : null;
    final phone = canStart
        // A plain line under Connect, lighter than it, the way a pairing card puts its second choice.
        ? OmiButton(
            key: const Key('phone_mic_sheet_start'),
            variant: OmiButtonVariant.tertiary,
            label: l10n.recordWithPhoneMic,
            icon: Icons.mic_rounded,
            expand: true,
            labelStyle: OmiType.subhead.copyWith(fontWeight: FontWeight.w500),
            onPressed: widget.onStart,
          )
        : null;

    if (deviceName == null) {
      return Column(
        key: const Key('phone_mic_sheet'),
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (canStart)
            OmiButton(
              key: const Key('phone_mic_sheet_start'),
              label: l10n.recordWithPhoneMic,
              icon: Icons.mic_rounded,
              expand: true,
              onPressed: widget.onStart,
            ),
          const SizedBox(height: OmiSpacing.xs),
          OmiButton.tertiary(
            key: const Key('phone_mic_sheet_connect'),
            label: l10n.connectDevice,
            expand: true,
            onPressed: widget.onConnectDevice,
          ),
          const SizedBox(height: OmiSpacing.sm),
        ],
      );
    }

    final providerConnecting = context.select<DeviceProvider?, bool?>((d) => d?.isConnecting) ?? widget.connecting;
    final battery = context.select<DeviceProvider?, int>((d) => d?.displayBatteryLevel ?? -1);
    // The card's own verdict outranks the provider flag, so a transport attempt that outlives the
    // card's deadline still ends in Try Again rather than an endless Connecting.
    final link = connected
        ? _Link.back
        : _attempting
            ? _Link.connecting
            : _notNearby
                ? _Link.notNearby
                : providerConnecting
                    ? _Link.connecting
                    : _Link.away;
    if (link == _Link.back) _closeWhenBack();

    final since = widget.disconnectedSince;
    final title = link == _Link.notNearby ? l10n.deviceLinkNotNearby(deviceName) : deviceName;
    final status = switch (link) {
      _Link.away => since != null
          ? l10n.deviceLinkNotConnectedSince(OmiDateFormat.of(context).timestamp(since))
          : l10n.deviceLinkNotConnected,
      _Link.connecting => l10n.deviceConnecting,
      _Link.back => battery > 0 ? '${l10n.connected} · $battery%' : l10n.connected,
      _Link.notNearby => l10n.deviceLinkNotNearbyHint,
    };
    final image = widget.deviceImage;

    return Column(
      key: const Key('phone_mic_sheet'),
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // The device itself opens its settings, as a product image does in a device list.
        Semantics(
          button: true,
          label: '$title, $status, ${l10n.deviceSettings}',
          excludeSemantics: true,
          onTap: _openSettings,
          child: GestureDetector(
            key: const Key('phone_mic_sheet_settings'),
            behavior: HitTestBehavior.opaque,
            onTap: _openSettings,
            child: Column(
              children: [
                if (image != null) DeviceGlyph(image: image, size: 96, away: link != _Link.back),
                const SizedBox(height: OmiSpacing.sm),
                Text(title,
                    key: const Key('phone_mic_sheet_title'),
                    style: OmiType.title3,
                    textAlign: TextAlign.center,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis),
                const SizedBox(height: OmiSpacing.xxs),
                Text(status,
                    key: const Key('phone_mic_sheet_status'),
                    style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                    textAlign: TextAlign.center),
              ],
            ),
          ),
        ),
        const SizedBox(height: OmiSpacing.lg),
        // The connected card keeps the button's space so nothing jumps before the sheet closes.
        Visibility(
          visible: link != _Link.back,
          maintainSize: true,
          maintainAnimation: true,
          maintainState: true,
          child: OmiButton(
            key: const Key('phone_mic_sheet_reconnect'),
            label: link == _Link.notNearby ? l10n.tryAgain : l10n.connect,
            expand: true,
            isLoading: link == _Link.connecting,
            onPressed: link == _Link.back ? null : _connect,
          ),
        ),
        if (phone != null) ...[
          const SizedBox(height: OmiSpacing.xs),
          Visibility(
              visible: link != _Link.back,
              maintainSize: true,
              maintainAnimation: true,
              maintainState: true,
              child: phone),
        ],
        const SizedBox(height: OmiSpacing.sm),
      ],
    );
  }
}

/// The header pill while the phone mic owns capture: a dot, "Phone" and how long it has run.
/// The dot is red while listening and grey while paused.
class PhoneMicRecordingPillContent extends StatelessWidget {
  const PhoneMicRecordingPillContent({super.key, required this.paused, required this.startedAt});

  final bool paused;
  final DateTime? startedAt;

  @override
  Widget build(BuildContext context) {
    final style = OmiType.caption.copyWith(
        fontSize: 12, // omi-ux-allow: font-size-literal -- the device pill's other states are 12pt
        fontWeight: FontWeight.bold,
        color: OmiColors.textPrimary);
    return Row(
      key: const Key('phone_mic_recording_pill'),
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(Icons.circle, size: 8, color: paused ? OmiColors.textTertiary : OmiColors.danger),
        const SizedBox(width: 6),
        Text(context.l10n.phone, style: style, maxLines: 1, softWrap: false),
        // A clock (0:42, 12:05) rather than the list's 42s / 3m 12s, so the header does not jump.
        if (startedAt != null)
          LiveEpisodeClock(
            clock: () => LiveRunningLength.now(),
            builder: (context, now) {
              final seconds = now.difference(startedAt!).inSeconds;
              if (seconds <= 0) return const SizedBox.shrink();
              return Padding(
                padding: const EdgeInsets.only(left: 6),
                child: Text(OmiDuration.offset(seconds),
                    maxLines: 1,
                    softWrap: false,
                    style: style.copyWith(
                        fontWeight: FontWeight.w500,
                        color: OmiColors.textSecondary,
                        fontFeatures: const [FontFeature.tabularFigures()])),
              );
            },
          ),
      ],
    );
  }
}
