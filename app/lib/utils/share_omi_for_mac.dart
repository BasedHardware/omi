// Shares the Mac installer link from mobile without starting the installer download on the phone.
import 'package:flutter/widgets.dart';
import 'package:share_plus/share_plus.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/share_sheet.dart';

const omiForMacDownloadUrl = 'https://macos.omi.me';

Future<bool> shareOmiForMac(BuildContext context, {GlobalKey? anchorKey}) async {
  try {
    await SharePlus.instance.share(ShareParams(
      text: omiForMacDownloadUrl,
      subject: context.l10n.getOmiForMac,
      sharePositionOrigin: shareSheetOrigin(anchorKey),
    ));
    return true;
  } catch (_) {
    if (context.mounted) OmiFeedback.error(context, context.l10n.wrappedFailedToShare);
    return false;
  }
}
