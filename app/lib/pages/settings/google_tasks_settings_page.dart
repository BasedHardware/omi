import 'package:flutter/material.dart';

import 'package:omi/pages/settings/integration_settings_page.dart';
import 'package:omi/services/integrations/google_tasks_service.dart';
import 'package:omi/utils/l10n_extensions.dart';

class GoogleTasksSettingsPage extends StatefulWidget {
  const GoogleTasksSettingsPage({super.key});

  @override
  State<GoogleTasksSettingsPage> createState() => _GoogleTasksSettingsPageState();
}

class _GoogleTasksSettingsPageState extends State<GoogleTasksSettingsPage> {
  final GoogleTasksService _googleTasksService = GoogleTasksService();

  @override
  Widget build(BuildContext context) {
    return IntegrationSettingsPage(
      appName: 'Google Tasks',
      appKey: 'google_tasks',
      disconnectService: _googleTasksService.disconnect,
      // Google's Tasks API stores a due date but drops the time, so say so where the sync is described.
      infoText: context.l10n.googleTasksDueDateOnly,
    );
  }
}
