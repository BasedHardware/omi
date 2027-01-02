import 'package:flutter/material.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Opens Manage Storage the way Settings opens: grouped cards on the page
/// surface, so row subtitles keep their contrast.
Future<void> showOfflineSyncStorageSheet({required BuildContext context, required WidgetBuilder builder}) {
  return showOmiSurfaceSheet<void>(
    context: context,
    surface: () => OmiColors.surface0,
    builder: (sheetContext) => OmiSheetScaffold(
      title: sheetContext.l10n.manageStorage,
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, OmiSpacing.xl),
      child: Builder(builder: builder),
    ),
  );
}

/// Manage Storage: how much audio the phone and the pendant hold, by whether it
/// can be removed safely. Amounts are hours of audio, never file counts: each
/// file is about a minute, so a count of 26,589 read as conversations.
///
/// Audio not uploaded yet is deleted per place: the phone copy and the
/// pendant's copy are different recordings, and a user may want to drop one
/// and keep the other.
class OfflineSyncStorageSheet extends StatelessWidget {
  final StorageAmounts amounts;
  final VoidCallback onFreeUpSpace;
  final VoidCallback onDeletePendingOnPhone;
  final VoidCallback onDeletePendingOnOmi;
  final VoidCallback onDeleteSavedBackups;
  final VoidCallback onDeleteAll;

  /// An extra row for the uploaded-audio group (Auto-Remove), drawn under its
  /// action. It must paint no background of its own, like an [OmiSettingsRow].
  final Widget? footer;

  const OfflineSyncStorageSheet({
    super.key,
    required this.amounts,
    required this.onFreeUpSpace,
    required this.onDeletePendingOnPhone,
    required this.onDeletePendingOnOmi,
    required this.onDeleteSavedBackups,
    required this.onDeleteAll,
    this.footer,
  });

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final hasPending = amounts.pendingCount > 0;
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          OmiSettingsGroup(children: [
            OmiSettingsRow(
              leading: FaIcon(FontAwesomeIcons.circleCheck, color: OmiColors.success),
              title: l.storageUploadedTitle,
              subtitle: l.storageUploadedSubtitle,
              trailing: _Hours(OmiDuration.compact(amounts.uploadedSeconds, l)),
            ),
            if (amounts.uploadedCount > 0)
              OmiSettingsRow(
                leading: const Icon(Icons.cleaning_services_outlined),
                title: l.storageFreeUpSpace,
                onTap: onFreeUpSpace,
                showChevron: false,
              ),
            if (footer != null) footer!,
          ]),
          const SizedBox(height: OmiSpacing.md),
          OmiSettingsGroup(children: [
            OmiSettingsRow(
              leading: FaIcon(FontAwesomeIcons.clockRotateLeft, color: OmiColors.textSecondary),
              title: l.storageNotUploadedTitle,
              subtitle: hasPending ? l.storageNotUploadedWarning : null,
              trailing: _Hours(OmiDuration.compact(amounts.pendingSeconds, l)),
            ),
            if (amounts.phonePendingCount > 0)
              OmiSettingsRow(
                leading: const Icon(Icons.phone_iphone),
                title: l.storageDeleteFromPhone,
                trailing: _Hours(OmiDuration.compact(amounts.phonePendingSeconds, l)),
                onTap: onDeletePendingOnPhone,
                showChevron: false,
                isDestructive: true,
              ),
            if (amounts.devicePendingCount > 0)
              OmiSettingsRow(
                leading: const Icon(Icons.sensors),
                title: l.storageDeleteFromOmi,
                trailing: _Hours(OmiDuration.compact(amounts.devicePendingSeconds, l)),
                onTap: onDeletePendingOnOmi,
                showChevron: false,
                isDestructive: true,
              ),
          ]),
          // Phone copies of saved conversations: not "not uploaded", and never "Free up space".
          if (amounts.savedBackupCount > 0) ...[
            const SizedBox(height: OmiSpacing.md),
            OmiSettingsGroup(children: [
              OmiSettingsRow(
                leading: FaIcon(FontAwesomeIcons.boxArchive, color: OmiColors.textSecondary),
                title: l.storageSavedBackupsTitle,
                subtitle: l.storageSavedBackupsSubtitle,
                trailing: _Hours(OmiDuration.compact(amounts.savedBackupSeconds, l)),
              ),
              OmiSettingsRow(
                key: const Key('storage_delete_saved_backups'),
                leading: const Icon(Icons.phone_iphone),
                title: l.storageDeleteBackups,
                trailing: _Hours(OmiDuration.compact(amounts.savedBackupSeconds, l)),
                onTap: onDeleteSavedBackups,
                showChevron: false,
                isDestructive: true,
              ),
            ]),
          ],
          if (amounts.allCount > 0) ...[
            const SizedBox(height: OmiSpacing.lg),
            OmiSettingsGroup(children: [
              OmiSettingsRow(
                leading: const Icon(Icons.delete_forever_outlined),
                title: l.storageDeleteEverything,
                onTap: onDeleteAll,
                showChevron: false,
                isDestructive: true,
              ),
            ]),
          ],
        ],
      ),
    );
  }
}

/// The amount a group holds. It is the answer the sheet exists to give, so it
/// reads in primary text rather than the faded settings value style.
class _Hours extends StatelessWidget {
  final String text;

  const _Hours(this.text);

  @override
  Widget build(BuildContext context) => Text(
        text,
        maxLines: 1,
        style: OmiType.body.copyWith(
          color: OmiColors.textPrimary,
          fontWeight: FontWeight.w500,
          fontFeatures: const [FontFeature.tabularFigures()],
        ),
      );
}
