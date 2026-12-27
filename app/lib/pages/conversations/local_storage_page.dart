import 'package:flutter/material.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/pages/conversations/widgets/storage_clear_flow.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Both Offline Sync layouts lead straight to the same manual controls.
class ManageStorageRow extends StatelessWidget {
  const ManageStorageRow({super.key});

  @override
  Widget build(BuildContext context) => OmiSettingsRow(
        key: const Key('manage_storage'),
        leading: const FaIcon(FontAwesomeIcons.mobile),
        title: context.l10n.manageStorage,
        onTap: () => showManageStorageSheet(context),
      );
}
