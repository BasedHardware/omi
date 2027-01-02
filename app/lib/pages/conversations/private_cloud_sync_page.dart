import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// Only a confirmed setting should be presented as On or Off in Offline Sync.
String? cloudStorageStatus(BuildContext context) {
  final (saving, enabled) = context.select((UserProvider user) =>
      (user.privateCloudSyncSaving, user.privateCloudSyncKnown ? user.privateCloudSyncEnabled : null));
  if (saving) return context.l10n.saving;
  if (enabled == null) return null;
  return enabled ? context.l10n.on : context.l10n.off;
}

/// Settings page: keep a private copy of recordings in the cloud.
class PrivateCloudSyncPage extends StatefulWidget {
  const PrivateCloudSyncPage({super.key});

  @override
  State<PrivateCloudSyncPage> createState() => _PrivateCloudSyncPageState();
}

class _PrivateCloudSyncPageState extends State<PrivateCloudSyncPage> {
  bool _isRefreshing = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _refreshPrivateCloudSync();
    });
  }

  Future<void> _refreshPrivateCloudSync() async {
    setState(() => _isRefreshing = true);
    await context.read<UserProvider>().loadPrivateCloudSyncStatus();
    if (mounted) setState(() => _isRefreshing = false);
  }

  Future<void> _togglePrivateCloudSync(bool value) async {
    final userProvider = context.read<UserProvider>();
    final ownerIsCurrent = userProvider.capturePrivateCloudSyncOwner();
    if (userProvider.privateCloudSyncSaving || !ownerIsCurrent()) return;
    final l10n = context.l10n;
    if (value) {
      final confirmed = await showOmiConfirm(
        context,
        title: l10n.enableCloudStorage,
        message: l10n.cloudStorageDialogMessage,
        confirmLabel: l10n.enable,
      );
      if (!confirmed || !mounted) return;
    }

    try {
      final saved = await userProvider.setPrivateCloudSync(value, ownerIsCurrent: ownerIsCurrent);
      if (!saved || !mounted || !ownerIsCurrent()) return;
      OmiFeedback.confirm(context, value ? l10n.cloudStorageEnabled : l10n.cloudStorageDisabled);
    } catch (e) {
      Logger.debug('Error toggling cloud storage: $e');
      if (!mounted || !ownerIsCurrent()) return;
      OmiFeedback.error(context, l10n.failedToUpdateSettings(readableError(e)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Consumer<UserProvider>(
      builder: (context, userProvider, child) {
        return Scaffold(
          appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(l10n.storeAudioOnCloud)),
          body: _isRefreshing
              ? const OmiLoadingState()
              : !userProvider.privateCloudSyncKnown
                  ? OmiErrorState(message: l10n.couldNotLoadPage, onRetry: _refreshPrivateCloudSync)
                  : ListView(
                      padding: const EdgeInsets.all(OmiSpacing.md),
                      children: [
                        OmiSettingsGroup(
                          footer: l10n.storeAudioCloudDescription,
                          children: [
                            OmiSettingsRow.toggle(
                              leading: const FaIcon(FontAwesomeIcons.cloud),
                              title: l10n.enableCloudStorage,
                              subtitle: userProvider.privateCloudSyncSaving ? l10n.saving : null,
                              value: userProvider.privateCloudSyncEnabled,
                              onChanged: userProvider.privateCloudSyncSaving ? null : _togglePrivateCloudSync,
                            ),
                          ],
                        ),
                      ],
                    ),
        );
      },
    );
  }
}
