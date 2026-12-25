import 'dart:async';

import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/pages/phone_calls/phone_calls_feature.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/episodes/live_episode_page.dart';
import 'package:omi/pages/home/device.dart';
import 'package:omi/pages/home/widgets/device_glyph.dart';
import 'package:omi/pages/home/widgets/phone_mic_sheet.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/pages/phone_calls/phone_calls_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/header_circle_button.dart';
import 'package:omi/widgets/footer_glass.dart';

/// The header pills paint 36pt tall; this transparent margin, inside an opaque
/// GestureDetector, makes the touch target [kMinTapTarget] without moving them
/// (the app bar centers the row, and the toolbar is taller than the target).
const EdgeInsets _pillTargetMargin = EdgeInsets.symmetric(vertical: (kMinTapTarget - 36) / 2);

/// Battery at or below this shows a low-battery glyph and a warning colour, not just a dot.
const int kLowBatteryPercent = 20;

class BatteryInfoWidget extends StatefulWidget {
  const BatteryInfoWidget({super.key});

  @override
  State<BatteryInfoWidget> createState() => _BatteryInfoWidgetState();
}

class _BatteryInfoWidgetState extends State<BatteryInfoWidget> {
  StreamSubscription<void>? _savedChanges;

  @override
  void initState() {
    super.initState();
    // The saved Omi below is read from storage, so the provider cannot say when it or its owner changes.
    _savedChanges = SharedPreferencesUtil().accountBtDeviceChanges.listen((_) => setState(() {}));
  }

  @override
  void dispose() {
    unawaited(_savedChanges?.cancel());
    super.dispose();
  }

  /// Whether [saved] is still what this phone has saved, for the same account. False once Home is gone.
  bool _stillSaved(({String owner, BtDevice device}) saved) {
    final now = SharedPreferencesUtil().accountBtDevice;
    return mounted && now != null && now.owner == saved.owner && now.device.id == saved.device.id;
  }

  Future<void> _connectDevice() async {
    if (!mounted) return;
    if (SharedPreferencesUtil().btDevice.id.isEmpty) {
      routeToPage(context, const ConnectDevicePage());
      PlatformManager.instance.analytics.connectFriendClicked();
    } else {
      await routeToPage(context, const ConnectedDevice());
    }
  }

  @override
  Widget build(BuildContext context) {
    // While the phone mic owns capture the pill is its recording indicator, on every tab: a dot,
    // "Phone" and the running length. It opens the Listening page, whose Finish is the one stop.
    final phone = context.select<CaptureProvider?, ({bool paused, DateTime? startedAt})?>((c) =>
        c == null || c.liveCaptureSource != 'phone' ? null : (paused: c.isPaused, startedAt: c.liveCaptureStartedAt));
    if (phone != null) {
      final l10n = context.l10n;
      return _DevicePill(
        semanticsLabel: '${phone.paused ? l10n.paused : l10n.listening}, ${l10n.phone}',
        onTap: () {
          OmiHaptics.selection();
          final capture = context.read<CaptureProvider>();
          routeToPage(context, LiveEpisodePage(topConversationId: capture.topConversationId));
        },
        children: [PhoneMicRecordingPillContent(paused: phone.paused, startedAt: phone.startedAt)],
      );
    }
    return Selector<HomeProvider, bool>(
      selector: (context, state) => state.selectedIndex == 0,
      builder: (context, isMemoriesPage, child) {
        // Use Selector to only rebuild when battery level, connected device, or connecting state changes
        // This reduces battery drain by avoiding unnecessary rebuilds during other provider updates
        return Selector<DeviceProvider, (int, BtDevice?, BtDevice?, bool, bool)>(
          selector: (_, provider) => (
            provider.displayBatteryLevel,
            provider.connectedDevice,
            // A live pill needs no owner.
            provider.connectedDevice == null ? provider.accountPairedDevice : null,
            provider.isConnecting,
            provider.isCharging,
          ),
          builder: (context, data, child) {
            final (batteryLevel, connectedDevice, hydratedDevice, isConnecting, isCharging) = data;
            // After a cold start nothing has hydrated the provider until Device Settings opens or the
            // pendant connects, so read this account's saved pairing.
            final saved = connectedDevice == null && (hydratedDevice?.id.isEmpty ?? true)
                ? SharedPreferencesUtil().accountBtDevice
                : null;
            final pairedDevice = saved?.device ?? hydratedDevice;
            final l10n = context.l10n;
            if (connectedDevice != null) {
              final hasBattery = batteryLevel > 0;
              final low = hasBattery && batteryLevel <= kLowBatteryPercent && !isCharging;
              final semantics = [
                connectedDevice.name,
                if (hasBattery) l10n.batteryLevelSemantics(batteryLevel) else ...[l10n.battery, l10n.unknown],
                if (isCharging) l10n.charging,
              ].join(', ');
              final batteryPill = _DevicePill(
                semanticsLabel: semantics,
                onTap: () {
                  OmiHaptics.selection();
                  routeToPage(context, const ConnectedDevice());
                  PlatformManager.instance.analytics.batteryIndicatorClicked();
                },
                children: [
                  // The product image alone: nothing spins around the pendant (sync and processing
                  // progress live on the device page and Home's rows).
                  DeviceGlyph(
                    image: DeviceUtils.getDeviceImagePath(
                      deviceType: connectedDevice.type,
                      modelNumber: connectedDevice.modelNumber,
                      deviceName: connectedDevice.name,
                    ),
                    size: 16,
                  ),
                  // A charging bolt shows even when the percentage is unknown or withheld.
                  if (isCharging && !hasBattery) ...[
                    const SizedBox(width: 6.0),
                    Icon(Icons.bolt, key: const Key('battery_pill_charging'), color: OmiColors.textSecondary, size: 13),
                  ],
                  // Only show battery indicator and percentage when battery level is valid (> 0)
                  if (hasBattery) ...[
                    const SizedBox(width: 6.0),
                    // Battery only: a bar glyph, never a coloured dot (live status lives on the
                    // capture card). Red appears only when critically low.
                    if (isCharging) ...[
                      Icon(Icons.bolt, color: OmiColors.textSecondary, size: 13),
                      const SizedBox(width: 1),
                    ],
                    BatteryGlyph(level: batteryLevel, critical: low),
                    const SizedBox(width: 4.0),
                    Text(
                      '$batteryLevel%',
                      maxLines: 1,
                      softWrap: false,
                      style: OmiType.caption.copyWith(
                        fontSize: 12,
                        fontWeight: FontWeight.bold,
                        color: low ? OmiColors.danger : OmiColors.textPrimary,
                      ),
                    ),
                  ],
                ],
              );
              if (!isMemoriesPage || !PhoneCallsFeature.visible) return batteryPill;
              return Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  batteryPill,
                  // 8pt between the painted shapes; the button's 44pt target overhangs
                  // its 36pt circle by 4pt.
                  const SizedBox(width: 4),
                  HeaderCircleButton(
                    semanticLabel: l10n.phoneCallsWithOmi,
                    icon: Icon(
                      Icons.phone_in_talk_rounded,
                      color: OmiColors.active == OmiPalette.light ? OmiColors.textPrimary : Colors.white,
                      size: 16,
                    ),
                    onTap: () {
                      OmiHaptics.selection();
                      routeToPage(context, const PhoneCallsPage());
                    },
                  ),
                ],
              );
            } else if (pairedDevice != null && pairedDevice.id.isNotEmpty) {
              // Paired but not connected: the greyed product image and "Connecting…" or "Not connected",
              // muted. No red slash and no ring: the image itself says the device is away.
              final status = isConnecting ? l10n.deviceConnecting : l10n.deviceLinkNotConnected;
              return _DevicePill(
                semanticsLabel: '${pairedDevice.name}, $status',
                onTap: () async {
                  OmiHaptics.selection();
                  final devices = context.read<DeviceProvider>();
                  final uid = SharedPreferencesUtil().savedDeviceOwnership?.uid;
                  // Asked again on every tap and change: the account or the saved device can go while this pill or the
                  // sheet is up, and Connect reaches the saved device, so another one's link is no success.
                  bool current(String? connectedId) =>
                      (connectedId == null || connectedId == pairedDevice.id) &&
                      (saved != null
                          ? _stillSaved(saved)
                          : mounted &&
                              SharedPreferencesUtil().savedDeviceOwnership?.uid == uid &&
                              devices.accountPairedDevice?.id == pairedDevice.id);
                  // The phone mic's one Start lives here: no pendant, so offer the phone.
                  if (phoneMicSheetAvailable(context)) {
                    await showPhoneMicSheet(
                      context,
                      deviceName: pairedDevice.name,
                      deviceImage: DeviceUtils.getDeviceImagePath(
                        deviceType: pairedDevice.type,
                        modelNumber: pairedDevice.modelNumber,
                        deviceName: pairedDevice.name,
                      ),
                      disconnectedSince: PendantAbsence.isPendant(pairedDevice)
                          ? PendantAbsence.instance.absenceStartedAt(SharedPreferencesUtil().uid)
                          : null,
                      connecting: isConnecting,
                      deviceCurrent: current,
                      onReconnect: () => context.read<DeviceProvider>().reconnectSavedDeviceFromUser('phone_mic_sheet'),
                      onDeviceSettings: () => routeToPage(context, const ConnectedDevice()),
                      onConnectDevice: () => unawaited(_connectDevice()),
                    );
                    return;
                  }
                  if (!current(null)) return _connectDevice();
                  await routeToPage(context, const ConnectedDevice());
                },
                children: [
                  DeviceGlyph(
                    image: DeviceUtils.getDeviceImagePath(
                      deviceType: pairedDevice.type,
                      modelNumber: pairedDevice.modelNumber,
                      deviceName: pairedDevice.name,
                    ),
                    size: 16,
                    away: true,
                  ),
                  const SizedBox(width: 6.0),
                  Flexible(
                    child: Text(status,
                        maxLines: 1,
                        softWrap: false,
                        overflow: TextOverflow.ellipsis,
                        style: OmiType.caption.copyWith(fontSize: 12, color: OmiColors.textSecondary)),
                  ),
                ],
              );
            } else {
              final label = isConnecting ? l10n.searching : l10n.connect;
              return _DevicePill(
                semanticsLabel: label,
                onTap: () async {
                  OmiHaptics.selection();
                  // No pendant at all: the phone is the way to record now, pairing the other.
                  if (phoneMicSheetAvailable(context)) {
                    await showPhoneMicSheet(
                      context,
                      deviceName: null,
                      connecting: false,
                      onReconnect: () async {},
                      onDeviceSettings: () {},
                      onConnectDevice: () => unawaited(_connectDevice()),
                    );
                    return;
                  }
                  await _connectDevice();
                },
                children: [
                  // The asset is white; tint it so it shows on the light pill too.
                  Image.asset(Assets.images.logoTransparent.path, width: 16, height: 16, color: OmiColors.textPrimary),
                  // Home has room for the word; the other tabs keep the logo alone (it still has a
                  // spoken label).
                  if (isMemoriesPage) ...[
                    const SizedBox(width: 6),
                    Flexible(
                      child: Text(label,
                          maxLines: 1,
                          softWrap: false,
                          overflow: TextOverflow.ellipsis,
                          style: OmiType.caption.copyWith(fontSize: 12)),
                    ),
                  ],
                ],
              );
            }
          },
        );
      },
    );
  }
}

/// A 36pt header pill inside a 44pt target, announced as one button (device details / connect).
class _DevicePill extends StatelessWidget {
  const _DevicePill({required this.semanticsLabel, required this.onTap, required this.children});

  final String semanticsLabel;
  final VoidCallback onTap;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: semanticsLabel,
      // excludeSemantics drops the GestureDetector's own tap action, so the node carries it.
      onTap: onTap,
      excludeSemantics: true,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        // Experimental design: the footer's surface (fill, rim and shadow) instead of the flat pill.
        child: ExperimentalDesign.of(context)
            ? Padding(
                padding: _pillTargetMargin,
                child: IntrinsicWidth(
                  child: FooterGlassSurface(
                    height: 36,
                    padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.center,
                      children: children,
                    ),
                  ),
                ),
              )
            : Container(
                height: 36,
                margin: _pillTargetMargin,
                padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm),
                decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.pillAll),
                child: Row(
                    mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.center, children: children),
              ),
      ),
    );
  }
}

class BatteryGlyph extends StatelessWidget {
  const BatteryGlyph({super.key, required this.level, required this.critical});

  final int level;
  final bool critical;

  @override
  Widget build(BuildContext context) =>
      CustomPaint(size: const Size(20, 10), painter: _BatteryGlyphPainter(level.clamp(0, 100) / 100, critical));
}

class _BatteryGlyphPainter extends CustomPainter {
  _BatteryGlyphPainter(this.fraction, this.critical);
  final double fraction;
  final bool critical;

  @override
  void paint(Canvas canvas, Size size) {
    const nub = 2.0;
    final body = Rect.fromLTWH(0.5, 0.5, size.width - nub - 1.5, size.height - 1);
    canvas.drawRRect(
      RRect.fromRectAndRadius(body, const Radius.circular(2.5)),
      Paint()
        ..color = OmiColors.textSecondary
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1,
    );
    canvas.drawRRect(
      RRect.fromRectAndRadius(Rect.fromLTWH(body.right + 0.5, size.height / 2 - 2, nub, 4), const Radius.circular(1)),
      Paint()..color = OmiColors.textSecondary,
    );
    final inner = body.deflate(1.75);
    if (fraction <= 0) return;
    canvas.drawRRect(
      RRect.fromRectAndRadius(
          Rect.fromLTWH(inner.left, inner.top, inner.width * fraction, inner.height), const Radius.circular(1)),
      Paint()..color = critical ? OmiColors.danger : OmiColors.textPrimary,
    );
  }

  @override
  bool shouldRepaint(_BatteryGlyphPainter old) => old.fraction != fraction || old.critical != critical;
}
