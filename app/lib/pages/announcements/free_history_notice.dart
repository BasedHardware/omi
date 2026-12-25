import 'package:flutter/material.dart';

import 'package:intl/intl.dart';

import 'package:omi/models/announcement.dart';
import 'package:omi/pages/announcements/announcement_dialog.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The backend's id of the notice that older notes will be hidden on the free plan.
const freeHistoryNoticeId = 'free-history-notice-v1';

/// Says in the reader's language from which day older notes are hidden. OK is the only answer: it tells the
/// backend this account was told. Closing the app without it leaves the notice for the next launch.
Future<AnnouncementOutcome> showFreeHistoryNotice(BuildContext context, Announcement announcement) async {
  final l10n = context.l10n;
  final content = announcement.announcementContent;
  final (startsOn, days) = (content.startsOn, content.days);
  final known = startsOn != null && days != null;
  final read = await showDialog<bool>(
    context: context,
    barrierDismissible: false,
    builder: (dialogContext) => OmiAlertDialog(
      title: known ? l10n.freeHistoryNoticeTitle : content.title,
      message: known
          ? l10n.freeHistoryNoticeBody(
              DateFormat.MMMMd(OmiDateFormat.of(context).localeName).format(startsOn),
              days,
              l10n.dataAndPrivacy,
            )
          : content.body,
      actions: [
        OmiDialogAction(label: l10n.ok, isDefault: true, onPressed: () => Navigator.of(dialogContext).pop(true)),
      ],
    ),
  );
  return read == true ? AnnouncementOutcome.closed : AnnouncementOutcome.none;
}
