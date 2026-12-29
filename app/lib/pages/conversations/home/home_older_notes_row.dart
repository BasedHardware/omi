import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Says why a note is hidden (`lock_reason: history`): its age, that nothing is deleted, and that it can be
/// exported. Where plans are sold it also names the one that shows it again.
Future<void> showOlderNotesInfo(BuildContext context) async {
  final l10n = context.l10n;
  final safe = l10n.olderNotesSafe(l10n.dataAndPrivacy);
  if (context.read<UsageProvider?>()?.showSubscriptionUI != true) {
    return showOmiAlert(context, title: l10n.olderNotesTitle, message: safe);
  }
  final seePlans = await showOmiConfirm(
    context,
    title: l10n.olderNotesTitle,
    message: '${l10n.olderNotesPlan}\n\n$safe',
    confirmLabel: l10n.paywallComparePlans,
  );
  if (seePlans && context.mounted) await openHeldAudioPlansAsync(context, source: 'older_notes');
}

/// A day of older notes as one row. It never opens an offer by itself.
class HomeOlderNotesRowView extends StatelessWidget {
  const HomeOlderNotesRowView({super.key, required this.row});

  final HomeOlderNotesRow row;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final largeText = MediaQuery.textScalerOf(context).scale(1) > 1.6;
    return HomeRowShell(
      key: Key('home_older_${row.day.toIso8601String()}'),
      tile: HomeRowTile(child: Icon(Icons.lock_outline_rounded, size: 20, color: OmiColors.textSecondary)),
      title: l10n.homeOlderNotesTitle(row.count),
      subtitle: l10n.homeOlderNotesSubtitle,
      onTap: () => unawaited(showOlderNotesInfo(context)),
      titleMaxLines: largeText ? null : 2,
      subtitleMaxLines: largeText ? null : 2,
    );
  }
}
