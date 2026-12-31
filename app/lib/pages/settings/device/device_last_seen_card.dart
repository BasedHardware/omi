import 'dart:async';

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:geolocator/geolocator.dart';

import 'package:omi/pages/settings/device/device_page_header.dart';
import 'package:omi/services/devices/device_last_seen_store.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/omi_map_preview.dart';

/// Where and when a disconnected device was last seen, or the plain disconnected message when this phone
/// never recorded it. Reads the saved record on every build; the page rebuilds when it changes.
class DeviceLastSeenCard extends StatelessWidget {
  const DeviceLastSeenCard({super.key, required this.deviceId, required this.openMap});

  final String deviceId;
  final void Function(double latitude, double longitude) openMap;

  static const _staleLocation = Duration(minutes: 5);
  static const _approximateMeters = 500;

  /// A remembered device has no saved place to show.
  static bool needsLocation(String deviceId) =>
      deviceId.isNotEmpty && !(DeviceLastSeenStore().read(deviceId)?.hasLocation ?? false);

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final record = DeviceLastSeenStore().read(deviceId);
    final seenAt = record?.seenAt;
    if (record == null || seenAt == null) return const DeviceDisconnectedMessage();

    final battery = record.batteryLevel;
    final when = _when(context, seenAt);
    final seen = [
      when == null ? l10n.deviceLastSeenJustNow : l10n.deviceLastSeenWhen(when),
      if (battery != null) l10n.batteryLevelSemantics(battery),
    ].join(' · ');
    if (!record.hasLocation) return DeviceDisconnectedMessage(message: seen);

    final latitude = record.latitude!;
    final longitude = record.longitude!;
    void open() => openMap(latitude, longitude);
    final capturedAt = record.locationCapturedAt;
    final savedWhen =
        capturedAt != null && seenAt.difference(capturedAt) > _staleLocation ? _when(context, capturedAt) : null;
    final secondary = OmiType.subhead.copyWith(color: OmiColors.textSecondary);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // The button below says and does the same for screen readers.
        ExcludeSemantics(
          child: GestureDetector(
            onTap: open,
            child: SizedBox(
              height: 160,
              child: OmiMapPreview(
                key: const Key('device_last_seen_map'),
                pins: [OmiMapPin(latitude: latitude, longitude: longitude)],
              ),
            ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.all(OmiSpacing.md),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                (record.accuracyMeters ?? 0) > _approximateMeters
                    ? l10n.deviceApproximateLocation
                    : l10n.deviceLastKnownLocation,
                style: OmiType.headline,
              ),
              const SizedBox(height: OmiSpacing.xxs),
              Text(seen, style: secondary),
              if (savedWhen != null) ...[
                const SizedBox(height: OmiSpacing.xxs),
                Text(l10n.deviceLocationSavedWhen(savedWhen), style: secondary),
              ],
              const SizedBox(height: OmiSpacing.md),
              OmiButton(
                key: const Key('device_last_seen_open_maps'),
                label: l10n.openInMaps,
                onPressed: open,
                expand: true,
              ),
            ],
          ),
        ),
      ],
    );
  }

  /// "18m ago" within a day, else the date and time; null under a minute.
  static String? _when(BuildContext context, DateTime at) {
    final minutes = clock.now().difference(at).inMinutes;
    if (minutes < 1) return null;
    if (minutes >= Duration.minutesPerDay) return OmiDateFormat.of(context).dateTime(at.toLocal());
    return context.l10n.durationAgo(OmiDuration.compact(minutes * 60, context.l10n));
  }
}

/// Offers location access, so the next disconnect saves a place. Shows nothing once it is allowed, and asks
/// only when tapped. Draws its own divider, as the group around it would draw one for a hidden row too.
class DeviceLastSeenLocationRow extends StatefulWidget {
  const DeviceLastSeenLocationRow({super.key});

  @override
  State<DeviceLastSeenLocationRow> createState() => _DeviceLastSeenLocationRowState();
}

class _DeviceLastSeenLocationRowState extends State<DeviceLastSeenLocationRow> {
  late final AppLifecycleListener _lifecycle;
  LocationPermission? _permission;
  bool _serviceEnabled = true;

  @override
  void initState() {
    super.initState();
    _lifecycle = AppLifecycleListener(onResume: () => unawaited(_update(Geolocator.checkPermission)));
    unawaited(_update(Geolocator.checkPermission));
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    super.dispose();
  }

  Future<void> _update(Future<LocationPermission> Function() read) async {
    try {
      final permission = await read();
      final serviceEnabled = await Geolocator.isLocationServiceEnabled();
      if (mounted) {
        setState(() {
          _permission = permission;
          _serviceEnabled = serviceEnabled;
        });
      }
    } catch (_) {} // omi-ux-allow: silent-catch -- the phone cannot say, so the row keeps what it last knew
  }

  Future<void> _allow() async {
    if (!await Geolocator.isLocationServiceEnabled()) {
      await Geolocator.openLocationSettings();
    } else if (_permission == LocationPermission.deniedForever) {
      await Geolocator.openAppSettings();
    } else {
      await _update(Geolocator.requestPermission);
    }
  }

  @override
  Widget build(BuildContext context) {
    final blocked = _permission == LocationPermission.deniedForever;
    final serviceOff = _permission != null && !_serviceEnabled;
    if (!blocked && !serviceOff && _permission != LocationPermission.denied) return const SizedBox.shrink();
    return Column(
      children: [
        Divider(height: 1, thickness: 1, color: OmiColors.border),
        OmiSettingsRow(
          key: const Key('device_last_seen_allow_location'),
          leading: const FaIcon(FontAwesomeIcons.locationDot),
          title: context.l10n.deviceSaveLastLocation,
          subtitle:
              blocked && !serviceOff ? context.l10n.permissionBlockedHint : context.l10n.deviceSaveLastLocationDesc,
          onTap: _allow,
        ),
      ],
    );
  }
}
