// Native device calendar settings page for EventKit (iOS) and CalendarContract (Android).
// Owns permission onboarding, per-calendar selection, manual sync and disconnect without OAuth.
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/services/integrations/device_calendar_service.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Connect, choose and sync this phone's calendars (EventKit on iOS, CalendarContract on Android).
class DeviceCalendarDetailPage extends StatefulWidget {
  const DeviceCalendarDetailPage({super.key, this.service, this.openSettings});

  /// Injected in tests; defaults to the app-wide [DeviceCalendarService].
  final DeviceCalendarService? service;

  /// Opens the OS settings page; defaults to `openAppSettings()`.
  final Future<void> Function()? openSettings;

  @override
  State<DeviceCalendarDetailPage> createState() => _DeviceCalendarDetailPageState();
}

class _DeviceCalendarDetailPageState extends State<DeviceCalendarDetailPage> {
  static const _app = IntegrationApp.deviceCalendar;

  late final DeviceCalendarService _service = widget.service ?? DeviceCalendarService();
  bool _loading = true;
  bool _hasPermission = false;
  List<DeviceCalendar> _calendars = const [];
  Set<String> _selected = {};
  bool _connecting = false;
  bool _syncing = false;
  bool _disconnecting = false;

  @override
  void initState() {
    super.initState();
    unawaited(_loadCalendars());
  }

  Future<void> _loadCalendars() async {
    final hasPermission = await _service.hasPermission();
    final calendars = hasPermission ? await _service.listCalendars() : const <DeviceCalendar>[];
    final selected = calendars.isEmpty ? <String>{} : await _service.ensureSelection(calendars);
    if (!mounted) return;
    setState(() {
      _hasPermission = hasPermission;
      _calendars = calendars;
      _selected = {...selected};
      _loading = false;
    });
  }

  Future<void> _connect() async {
    if (_connecting) return;
    setState(() => _connecting = true);
    final provider = context.read<IntegrationProvider>();
    PlatformManager.instance.analytics.integrationConnectAttempted(integrationName: _app.displayName);
    try {
      if (!await _service.requestPermission()) {
        PlatformManager.instance.analytics.integrationConnectFailed(integrationName: _app.displayName);
        if (mounted) OmiFeedback.error(context, context.l10n.deviceCalendarAccessOff);
        return;
      }
      await _loadCalendars();
      final saved = await provider.saveConnection(_app.key, {});
      if (!mounted) return;
      if (!saved) {
        PlatformManager.instance.analytics.integrationConnectFailed(integrationName: _app.displayName);
        OmiFeedback.error(context, context.l10n.connectionErrorDesc);
        return;
      }
      PlatformManager.instance.analytics.integrationConnectSucceeded(integrationName: _app.displayName);
      OmiFeedback.confirm(context, context.l10n.connectedToApp(_app.displayName));
      unawaited(_service.syncUpcomingMeetingsToBackend(force: true));
    } finally {
      if (mounted) setState(() => _connecting = false);
    }
  }

  Future<void> _toggle(String id, bool value) async {
    setState(() => value ? _selected.add(id) : _selected.remove(id));
    await _service.saveSelectedCalendarIds({..._selected});
  }

  Future<void> _syncNow() async {
    if (_syncing) return;
    setState(() => _syncing = true);
    final result = await _service.syncUpcomingMeetingsToBackend(force: true);
    if (!mounted) return;
    setState(() => _syncing = false);
    switch (result) {
      case DeviceCalendarSyncResult.synced:
        OmiFeedback.confirm(context, context.l10n.deviceCalendarSynced);
      case DeviceCalendarSyncResult.noPermission:
        OmiFeedback.error(context, context.l10n.deviceCalendarAccessOff);
      case DeviceCalendarSyncResult.partial:
      case DeviceCalendarSyncResult.failed:
      case DeviceCalendarSyncResult.unavailable:
      case DeviceCalendarSyncResult.notConnected:
        OmiFeedback.error(context, context.l10n.connectionErrorDesc);
      case DeviceCalendarSyncResult.throttled:
      case DeviceCalendarSyncResult.inFlight:
        break;
    }
  }

  Future<void> _disconnect() async {
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.disconnectAppTitle(_app.displayName),
      message: context.l10n.disconnectAppMessage(_app.displayName),
      confirmLabel: context.l10n.disconnect,
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    final provider = context.read<IntegrationProvider>();
    setState(() => _disconnecting = true);
    final success = await provider.deleteConnection(_app.key);
    if (success) await _service.clearLocalState();
    if (!mounted) return;
    setState(() {
      _disconnecting = false;
      if (success) _selected = {};
    });
    if (success) {
      PlatformManager.instance.analytics.integrationDisconnected(integrationName: _app.displayName);
      OmiFeedback.confirm(context, context.l10n.disconnectedFrom(_app.displayName));
    } else {
      OmiFeedback.error(context, context.l10n.failedToDisconnect);
    }
  }

  // "Apple Calendar" is a product name and stays untranslated.
  String get _title =>
      Theme.of(context).platform == TargetPlatform.iOS ? _app.displayName : context.l10n.deviceCalendarTitle;

  @override
  Widget build(BuildContext context) {
    final connected = context.watch<IntegrationProvider>().isAppConnected(_app);
    return Scaffold(
      appBar: AppBar(leading: const OmiBackButton()),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, 0, OmiSpacing.lg, OmiSpacing.lg),
          child: connected ? _connectedBody() : _disconnectedBody(),
        ),
      ),
    );
  }

  Widget _header({required bool connected}) {
    return Column(
      children: [
        Container(
          key: const ValueKey('device_calendar_icon'),
          width: 64,
          height: 64,
          decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.lgAll),
          child: Icon(_app.icon, color: _app.iconColor, size: 34),
        ),
        const SizedBox(height: OmiSpacing.lg),
        Text(_title, style: OmiType.title2, textAlign: TextAlign.center),
        const SizedBox(height: OmiSpacing.xs),
        if (connected)
          Row(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Container(
                width: 8,
                height: 8,
                decoration: BoxDecoration(color: OmiColors.success, shape: BoxShape.circle),
              ),
              const SizedBox(width: 6),
              Text(
                context.l10n.connected,
                style: OmiType.footnote.copyWith(color: OmiColors.success, fontWeight: FontWeight.w500),
              ),
            ],
          )
        else
          Text(
            context.l10n.deviceCalendarConnectBody,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
            textAlign: TextAlign.center,
          ),
      ],
    );
  }

  Widget _disconnectedBody() {
    return Column(
      children: [
        Expanded(child: Center(child: _header(connected: false))),
        OmiButton(
          key: const ValueKey('device_calendar_connect'),
          label: context.l10n.connect,
          onPressed: _connect,
          isLoading: _connecting,
          expand: true,
        ),
      ],
    );
  }

  Widget _connectedBody() {
    return Column(
      children: [
        Expanded(
          child: ListView(
            children: [
              const SizedBox(height: OmiSpacing.lg),
              _header(connected: true),
              const SizedBox(height: OmiSpacing.xl),
              if (_loading)
                const Center(child: OmiSpinner())
              else if (!_hasPermission)
                _accessOff()
              else if (_calendars.isEmpty)
                Text(
                  context.l10n.deviceCalendarNoCalendars,
                  style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                  textAlign: TextAlign.center,
                )
              else
                ..._calendarGroups(),
            ],
          ),
        ),
        const SizedBox(height: OmiSpacing.md),
        OmiButton.secondary(
          key: const ValueKey('device_calendar_sync_now'),
          label: context.l10n.syncNow,
          onPressed: _hasPermission && !_disconnecting ? _syncNow : null,
          isLoading: _syncing,
          expand: true,
        ),
        const SizedBox(height: OmiSpacing.sm),
        OmiButton.destructive(
          key: const ValueKey('device_calendar_disconnect'),
          label: context.l10n.disconnect,
          onPressed: _syncing ? null : () => unawaited(_disconnect()),
          isLoading: _disconnecting,
          expand: true,
        ),
      ],
    );
  }

  Widget _accessOff() {
    return Column(
      children: [
        Text(
          context.l10n.deviceCalendarAccessOff,
          style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: OmiSpacing.md),
        OmiButton.tertiary(
          label: context.l10n.openSettings,
          onPressed: () async {
            await (widget.openSettings ?? openAppSettings)();
          },
        ),
      ],
    );
  }

  List<Widget> _calendarGroups() {
    final groups = <String, List<DeviceCalendar>>{};
    for (final calendar in _calendars) {
      groups.putIfAbsent(calendar.accountName, () => []).add(calendar);
    }
    final widgets = <Widget>[];
    for (final entry in groups.entries) {
      if (widgets.isNotEmpty) widgets.add(const SizedBox(height: OmiSpacing.lg));
      widgets.add(
        OmiSettingsGroup(
          header: entry.key.isEmpty ? context.l10n.deviceCalendarOnThisDevice : entry.key,
          children: [
            for (final calendar in entry.value)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.xxs),
                child: Row(
                  children: [
                    Expanded(
                      child: OmiCheckboxRow(
                        key: ValueKey('device_calendar_${calendar.id}'),
                        label: calendar.title.isEmpty ? calendar.id : calendar.title,
                        value: _selected.contains(calendar.id),
                        onChanged: (value) => unawaited(_toggle(calendar.id, value)),
                      ),
                    ),
                    _ColorDot(calendar.colorHex),
                  ],
                ),
              ),
          ],
        ),
      );
    }
    return widgets;
  }
}

/// The calendar's own colour, as the OS shows it.
class _ColorDot extends StatelessWidget {
  const _ColorDot(this.hex);

  final String hex;

  @override
  Widget build(BuildContext context) {
    final value = int.tryParse(hex.replaceFirst('#', ''), radix: 16);
    if (value == null) return const SizedBox.shrink();
    return Container(
      width: 10,
      height: 10,
      decoration: BoxDecoration(
        color: Color(
            0xFF000000 | value), // omi-ux-allow: color-literal -- OS calendar color hex from EventKit/CalendarContract
        shape: BoxShape.circle,
      ),
    );
  }
}
