// One device-wide recording alert switch for Device and Notifications settings.
// Both screens restore the saved value and offer retry if the local write fails.
import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/notifications/full_phone_notice.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

class SyncAlertsToggle extends StatefulWidget {
  const SyncAlertsToggle({super.key, required this.subtitle});

  final String subtitle;

  @override
  State<SyncAlertsToggle> createState() => _SyncAlertsToggleState();
}

class _SyncAlertsToggleState extends State<SyncAlertsToggle> {
  bool _enabled = SharedPreferencesUtil().syncAlertsEnabled;

  @override
  Widget build(BuildContext context) => OmiSettingsRow.toggle(
        key: const Key('sync_health_alerts_toggle'),
        leading: const FaIcon(FontAwesomeIcons.bell),
        title: context.l10n.syncHealthAlerts,
        subtitle: widget.subtitle,
        value: _enabled,
        onChanged: (value) => applyOmiSetting<bool>(
          context,
          setting: 'syncAlertsEnabled',
          previous: _enabled,
          next: value,
          show: (enabled) {
            if (mounted) setState(() => _enabled = enabled);
          },
          save: (enabled) async {
            final saved = await SharedPreferencesUtil().setSyncAlertsEnabled(enabled);
            if (saved && !enabled) FullPhoneNotice.instance.reset();
            return saved;
          },
        ),
      );
}
