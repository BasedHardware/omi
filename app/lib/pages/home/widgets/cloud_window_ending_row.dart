// The last day of the cloud transcription a new Omi comes with: 7 days from the first pairing, no
// card needed (R-20261223-01). Home keeps one dated row until the window ends; the row, and the first
// open of the app on that day, show [CloudWindowPaywallPage].

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/pages/paywall/cloud_window_paywall_page.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/ui/prompts/prompt_queue.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// The window about to end, and whether this phone takes over afterwards.
@immutable
class CloudWindowEnding {
  const CloudWindowEnding({required this.endsAt, required this.phoneCanTranscribe});

  static const notice = Duration(hours: 24);

  final DateTime endsAt;
  final bool phoneCanTranscribe;

  /// Windows whose page opened in this app session, so it counts at once whatever the disk does.
  static final Set<String> _session = {};

  String get _key => 'cloudWindowPageShown:${SharedPreferencesUtil().uid}:${endsAt.millisecondsSinceEpoch ~/ 1000}';

  /// Null without a window, outside its last [notice], on a paid plan or trial, and until this phone
  /// knows whether it can transcribe: the page must not promise what the phone cannot do.
  static CloudWindowEnding? of(UsageProvider? usage) {
    final response = usage?.subscription;
    final endsAt = response?.openPairingCloudWindowEndsAt;
    if (usage == null || endsAt == null || endsAt.difference(clock.now()) > notice) return null;
    if (!usage.showSubscriptionUI || usage.subscriptionStale || SharedPreferencesUtil().uid.isEmpty) return null;
    final controller = OnDeviceTranscriptionController.instance;
    if (!controller.runnerEnabled || !(controller.model.engineResolved || controller.model.detectionFailed)) {
      return null;
    }
    return CloudWindowEnding(endsAt: endsAt, phoneCanTranscribe: controller.phoneFirstCapable);
  }

  /// The page already opened for this window, by itself or from the row: it never opens by itself again.
  bool get pageShown => _session.contains(_key) || SharedPreferencesUtil().getBool(_key);

  static const promptId = 'cloud-window-ending';

  /// Queues the page for this open of the app if it is due and never opened for this window.
  /// [context] is Home's.
  static void openOnce(
    BuildContext context, {
    required bool Function() canShowNow,
    VoidCallback? onShown,
    PromptQueue? queue,
  }) {
    CloudWindowEnding? due() {
      final window = context.mounted ? of(context.read<UsageProvider?>()) : null;
      return window == null || window.pageShown ? null : window;
    }

    if (due() == null) return;
    (queue ?? PromptQueue.instance).enqueue(
      promptId,
      PromptPriority.normal,
      canShowNow: canShowNow,
      show: (_) async {
        // It may have waited past the window's end, an upgrade or a tap on the row.
        final window = due();
        if (window == null || !context.mounted) return;
        onShown?.call();
        await window.open(context);
      },
    );
  }

  /// The paywall `source` analytics see.
  static const source = 'cloud_window_ending';

  /// Opens the page, then the live paywall if the reader taps Upgrade, and spends the page's one
  /// automatic opening. Completes when both are gone, so a queued prompt waits for them. Tests
  /// replace [openPlans].
  Future<void> open(BuildContext context, {Future<void> Function(BuildContext context)? openPlans}) async {
    _session.add(_key);
    unawaited(SharedPreferencesUtil().saveBool(_key, true));
    // The row can leave Home while the page is open; the navigator stays.
    final navigator = Navigator.of(context);
    final upgrade = await routeToPage(
        navigator.context, CloudWindowPaywallPage(endsAt: endsAt, phoneCanTranscribe: phoneCanTranscribe));
    if (upgrade != true || !navigator.mounted) return;
    await PaywallPacing.present(
        () => (openPlans ?? (context) => openHeldAudioPlansAsync(context, source: source))(navigator.context));
  }

  @visibleForTesting
  static void resetSession() => _session.clear();

  @override
  bool operator ==(Object other) =>
      other is CloudWindowEnding && other.endsAt == endsAt && other.phoneCanTranscribe == phoneCanTranscribe;

  @override
  int get hashCode => Object.hash(endsAt, phoneCanTranscribe);
}

class CloudWindowEndingRow extends StatelessWidget {
  const CloudWindowEndingRow({super.key, required this.window, this.openPlans});

  final CloudWindowEnding window;

  /// What the page's Upgrade opens; tests swap in a fake.
  final Future<void> Function(BuildContext context)? openPlans;

  @override
  Widget build(BuildContext context) => HomeRowShell(
        key: const ValueKey('cloud_window_ending_row'),
        tile: HomeRowTile(child: Icon(Icons.cloud_outlined, size: 20, color: OmiColors.textPrimary)),
        title: context.l10n.cloudTranscriptionEndsOn(OmiDateFormat.of(context).monthDay(window.endsAt.toLocal())),
        titleMaxLines: 2,
        trailing: HomeRowShell.chevron(),
        onTap: () => unawaited(window.open(context, openPlans: openPlans)),
      );
}
