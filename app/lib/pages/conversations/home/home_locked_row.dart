import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/pages/home/widgets/plan_choice_row.dart';
import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';

/// Everything a day holds over the plan's limit, as one row: locked conversations and held audio
/// together. A build that sells no plan says the recordings are kept.
class HomeLockedRowView extends StatefulWidget {
  const HomeLockedRowView({super.key, required this.row});

  final HomeLockedRow row;

  @override
  State<HomeLockedRowView> createState() => _HomeLockedRowViewState();
}

class _HomeLockedRowViewState extends State<HomeLockedRowView> {
  bool _opening = false;

  @override
  void initState() {
    super.initState();
    // The free allowance locked something the reader can see: the cap offer, once (as the lone
    // locked conversation row did).
    final first = widget.row.conversations.firstOrNull;
    if (first == null) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || ModalRoute.of(context)?.isCurrent == false) return;
      ValueMomentPaywall.offer(PaywallMoment.freeCap, conversation: first, usage: context.read<UsageProvider?>());
    });
  }

  Future<void> _open() async {
    if (_opening) return;
    _opening = true;
    try {
      final choice = PlanChoice.of(context.read<UsageProvider?>());
      // Android Unlock goes straight to plans. The adjacent choice row still offers phone
      // transcription. Keep the card update path for a declined first charge.
      if (choice != null && (defaultTargetPlatform != TargetPlatform.android || choice.trialChargeDeclined)) {
        await FreemiumSwitchHandler.openHeldRecordingUpgrade(context, source: 'held_audio');
      } else {
        await openHeldAudioPlansAsync(context);
      }
    } finally {
      _opening = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final plans = context.select<UsageProvider?, bool>((u) => u?.showSubscriptionUI == true);
    final largeText = MediaQuery.textScalerOf(context).scale(1) > 1.6;
    return HomeRowShell(
      key: Key('home_locked_${widget.row.day.toIso8601String()}'),
      tile: HomeRowTile(child: Icon(Icons.lock_outline_rounded, size: 20, color: OmiColors.textSecondary)),
      title: l10n.homeLockedTitle(widget.row.count),
      subtitle: plans ? l10n.homeLockedSubtitle : l10n.homeLockedSubtitleNoPlans,
      trailing: plans ? HomeRowAction(label: l10n.unlock, onPressed: () => unawaited(_open())) : null,
      onTap: plans ? () => unawaited(_open()) : null,
      actionTrailing: plans,
      // Next to Unlock at medium scales keep two lines; at AX5 HomeRowShell stacks Unlock cleanly below.
      titleMaxLines: largeText ? null : 2,
      subtitleMaxLines: largeText ? null : 2,
    );
  }
}
