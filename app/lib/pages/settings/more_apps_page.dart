import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/apps/add_app.dart';
import 'package:omi/pages/apps/add_mcp_server_page.dart';
import 'package:omi/pages/apps/explore_install_page.dart';
import 'package:omi/pages/settings/chat_apps/chat_apps_page.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Every app Integrations does not list by itself: chat apps, task managers, a person's own apps and MCP
/// servers, then the whole app catalog.
class MoreAppsPage extends StatefulWidget {
  const MoreAppsPage({super.key});

  @override
  State<MoreAppsPage> createState() => _MoreAppsPageState();
}

class _MoreAppsPageState extends State<MoreAppsPage> {
  @override
  void initState() {
    super.initState();
    // After the first frame, to avoid setState during build.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      unawaited(context.read<MessagingChannelsProvider>().load());
      unawaited(_loadCatalog());
    });
  }

  Future<void> _loadCatalog() async {
    try {
      await context.read<AppProvider>().ensureCatalogLoaded();
    } catch (e, s) {
      Logger.handle(e, s, message: 'Error loading the app catalog in More Apps');
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Scaffold(
      appBar: AppBar(leading: const OmiBackButton(), title: Text(l10n.moreApps)),
      body: SafeArea(
        bottom: false,
        child: ExploreInstallPage(
          leadingSlivers: [
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, OmiSpacing.xl),
              sliver: SliverList.list(
                children: [
                  const ChatAppsIntegrationsEntry(),
                  OmiSettingsGroup(
                    children: [
                      OmiSettingsRow(
                        key: const ValueKey('task_integrations_entry'),
                        leading: const AgentLogo(null, icon: Icons.checklist_rounded),
                        title: l10n.taskIntegrations,
                        onTap: () => routeToPage(context, const TaskIntegrationsPage()),
                      ),
                      OmiSettingsRow(
                        key: const ValueKey('create_app_entry'),
                        leading: const AgentLogo(null, icon: Icons.add),
                        title: l10n.createYourOwnApp,
                        onTap: () => routeToPage(context, const AddAppPage(presetExternalIntegration: true)),
                      ),
                      OmiSettingsRow(
                        key: const ValueKey('add_mcp_server_entry'),
                        leading: const AgentLogo(null, icon: Icons.cable_rounded),
                        title: l10n.addMcpServer,
                        onTap: () {
                          PlatformManager.instance.analytics.pageOpened('Add MCP Server');
                          routeToPage(context, const AddMcpServerPage());
                        },
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
