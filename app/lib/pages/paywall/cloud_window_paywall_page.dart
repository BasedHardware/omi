// What a free owner sees on the last day of the cloud transcription a new Omi comes with: the date it
// ends, what Omi Pro keeps, and what this phone does for free afterwards. It sells nothing itself:
// it closes with true when the reader taps Upgrade, and the opener then shows the live paywall.

import 'package:flutter/material.dart';

import 'package:omi/pages/paywall/graphite.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

class CloudWindowPaywallPage extends StatefulWidget {
  const CloudWindowPaywallPage({super.key, required this.endsAt, required this.phoneCanTranscribe});

  final DateTime endsAt;

  /// False on a phone with no speech engine: the page offers no "on this phone" choice there.
  final bool phoneCanTranscribe;

  @override
  State<CloudWindowPaywallPage> createState() => _CloudWindowPaywallPageState();
}

class _CloudWindowPaywallPageState extends State<CloudWindowPaywallPage> {
  @override
  void initState() {
    super.initState();
    // An offer like any other: the automatic ones keep their distance from it.
    PaywallPacing.markShown();
  }

  void _close() => Navigator.of(context).pop(false);

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final date = OmiDateFormat.of(context).monthDay(widget.endsAt.toLocal());
    return Scaffold(
      key: const Key('cloud_window_paywall'),
      backgroundColor: Graphite.background,
      body: CustomScrollView(
        slivers: [
          SliverToBoxAdapter(
            child: GraphiteHero(
              height: 260,
              pendantHeight: 256,
              closeKey: const Key('cloud_window_paywall_close'),
              closeLabel: l10n.close,
              onClose: _close,
            ),
          ),
          SliverFillRemaining(
            hasScrollBody: false,
            child: SafeArea(
              top: false,
              child: Padding(
                padding: const EdgeInsets.fromLTRB(24, 16, 24, 16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(l10n.cloudTranscriptionEndsOn(date), style: Graphite.headline(30)),
                    const SizedBox(height: 14),
                    Text(
                      widget.phoneCanTranscribe
                          ? l10n.cloudWindowPaywallBody
                          : l10n.cloudWindowPaywallUnsupportedBody(date),
                      style: Graphite.body(),
                    ),
                    const Spacer(),
                    const SizedBox(height: 24),
                    GraphiteButton(
                      key: const Key('cloud_window_paywall_upgrade'),
                      label: l10n.upgradeToPro,
                      onPressed: () => Navigator.of(context).pop(true),
                    ),
                    if (widget.phoneCanTranscribe) ...[
                      const SizedBox(height: 4),
                      GraphiteButton(
                        key: const Key('cloud_window_paywall_continue'),
                        label: l10n.continueOnThisPhone,
                        kind: GraphiteButtonKind.text,
                        onPressed: _close,
                      ),
                    ],
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
