// Home's card for the last day of the cloud transcription a new Omi comes with: 7 days from the first
// pairing, no card needed (R-20261223-01). It says what ends and what continues free on this phone,
// or, on a phone that cannot transcribe, what is needed instead.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The window about to end, and whether this phone takes over afterwards.
@immutable
class CloudWindowEnding {
  const CloudWindowEnding({required this.endsAt, required this.phoneCanTranscribe});

  static const notice = Duration(hours: 24);

  final DateTime endsAt;
  final bool phoneCanTranscribe;

  /// Answers of this app session, so a tap applies at once whatever the disk does.
  static final Set<String> _session = {};

  static String _key(DateTime endsAt) =>
      'cloudWindowEndingAnswered:${SharedPreferencesUtil().uid}:${endsAt.millisecondsSinceEpoch ~/ 1000}';

  /// Null without a window, outside its last [notice], on a paid plan or trial, once answered, and
  /// until this phone knows whether it can transcribe: the card must not promise what it cannot do.
  static CloudWindowEnding? of(UsageProvider? usage) {
    final response = usage?.subscription;
    final endsAt = response?.pairingCloudWindowEndsAt;
    if (usage == null || response == null || endsAt == null) return null;
    if (!usage.showSubscriptionUI || usage.subscriptionStale || SharedPreferencesUtil().uid.isEmpty) return null;
    final plan = response.subscription.plan;
    if (plan.isPaid || plan.isUnknown) return null;
    final left = endsAt.difference(clock.now());
    if (left <= Duration.zero || left > notice) return null;
    final controller = OnDeviceTranscriptionController.instance;
    if (!controller.runnerEnabled || !(controller.model.engineResolved || controller.model.detectionFailed)) {
      return null;
    }
    final key = _key(endsAt);
    if (_session.contains(key) || SharedPreferencesUtil().getBool(key)) return null;
    return CloudWindowEnding(endsAt: endsAt, phoneCanTranscribe: controller.phoneFirstCapable);
  }

  /// Any answer, the close button included: this window never asks again.
  Future<void> answer() async {
    final key = _key(endsAt);
    _session.add(key);
    await SharedPreferencesUtil().saveBool(key, true);
  }

  @visibleForTesting
  static void resetSession() => _session.clear();

  @override
  bool operator ==(Object other) =>
      other is CloudWindowEnding && other.endsAt == endsAt && other.phoneCanTranscribe == phoneCanTranscribe;

  @override
  int get hashCode => Object.hash(endsAt, phoneCanTranscribe);
}

class CloudWindowEndingCard extends StatelessWidget {
  const CloudWindowEndingCard({super.key, required this.window, required this.onAnswered, this.openPlans});

  final CloudWindowEnding window;

  /// The reader answered: the slot looks again.
  final VoidCallback onAnswered;

  /// Opens the plans; tests swap in a fake. Defaults to [open].
  final Future<void> Function(BuildContext context)? openPlans;

  /// The paywall `source` analytics see.
  static const source = 'cloud_window_ending';

  static Future<void> open(BuildContext context) => openHeldAudioPlansAsync(context, source: source);

  void _answer(BuildContext context, {bool upgrade = false}) {
    // The card leaves with the answer, so the paywall opens from the navigator, which stays.
    final navigator = Navigator.of(context).context;
    unawaited(window.answer());
    onAnswered();
    if (upgrade) unawaited(PaywallPacing.present(() => (openPlans ?? open)(navigator)));
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return HomeCalloutCard(
      key: const ValueKey('cloud_window_ending_card'),
      tile: HomeRowTile(child: Icon(Icons.cloud_outlined, size: 20, color: OmiColors.textPrimary)),
      title: l10n.cloudWindowEndingTitle,
      body: window.phoneCanTranscribe ? l10n.cloudWindowEndingBody : l10n.phoneKeptAudioUnsupported,
      actions: [
        OmiButton(
          key: const Key('cloud_window_ending_upgrade'),
          label: l10n.upgradeToPro,
          size: OmiButtonSize.compact,
          pill: true,
          maxLines: null,
          onPressed: () => _answer(context, upgrade: true),
        ),
        if (window.phoneCanTranscribe)
          OmiButton.secondary(
            key: const Key('cloud_window_ending_continue'),
            label: l10n.continueOnThisPhone,
            size: OmiButtonSize.compact,
            pill: true,
            maxLines: null,
            onPressed: () => _answer(context),
          ),
      ],
      onDismiss: () => _answer(context),
      dismissLabel: l10n.dismiss,
    );
  }
}
