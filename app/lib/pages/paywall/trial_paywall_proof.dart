// The trial paywall's proof block: what two named people say about Omi, shown between the feature list
// and the plan cards. Owns the quotes and the "Paywall Proof Shown" signal.
//
// Constraint: real proof only. Every quote is copied word for word, with its name and role, from a page
// Omi publishes (https://www.omi.me/products/omi), and stays in English because Omi publishes no
// translation. No rating, review count, "recently upgraded" counter, countdown or other urgency goes
// here unless a source that stays current stands behind the number.
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';

class _Testimonial {
  const _Testimonial({required this.quote, required this.by});

  final String quote;
  final String by;

  /// The quote in quotation marks, as the page shows it.
  String get quoted => '\u201c$quote\u201d';
}

const _testimonials = [
  _Testimonial(quote: 'Improves memory, ideas, and more.', by: 'Nathan Sudds, Founder'),
  _Testimonial(quote: 'My AI clone helps with everything.', by: 'Ansh Chopra, Founder'),
];

/// Plain text on the paywall's paper: a small label, then each quote with who said it. No card, no
/// motion. The paywall passes its own paper styles, so the block follows that page's fixed light look.
class TrialPaywallProof extends StatefulWidget {
  const TrialPaywallProof({
    super.key,
    required this.oneQuote,
    required this.labelStyle,
    required this.quoteStyle,
    required this.byStyle,
  });

  /// At accessibility text sizes two quotes put about two more screens between the reader and the plan
  /// cards, so only the first is shown there.
  final bool oneQuote;
  final TextStyle labelStyle;
  final TextStyle quoteStyle;
  final TextStyle byStyle;

  @override
  State<TrialPaywallProof> createState() => _TrialPaywallProofState();
}

/// Kept alive while the page scrolls it away, so the signal is sent once per paywall.
class _TrialPaywallProofState extends State<TrialPaywallProof> with AutomaticKeepAliveClientMixin {
  ScrollPosition? _position;
  bool _checkQueued = false;
  bool _reported = false;

  List<_Testimonial> get _shown => widget.oneQuote ? _testimonials.sublist(0, 1) : _testimonials;

  @override
  bool get wantKeepAlive => true;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final position = Scrollable.maybeOf(context)?.position;
    if (!identical(position, _position)) {
      _position?.removeListener(_checkAfterLayout);
      _position = position?..addListener(_checkAfterLayout);
    }
    // The page builds this block before it scrolls into view; a tall screen may show it at once.
    _checkAfterLayout();
  }

  @override
  void dispose() {
    _position?.removeListener(_checkAfterLayout);
    super.dispose();
  }

  /// A scroll tells its listeners before the page lays out at the new offset, so the block is measured
  /// once the frame is done: one check per frame, however many scroll updates it had.
  void _checkAfterLayout() {
    if (_reported || _checkQueued) return;
    _checkQueued = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _checkQueued = false;
      _report();
    });
  }

  /// On screen means half the block, or half the page's height of it at text sizes where the block is
  /// taller than the page. A jump straight past the block never counts: it has to be laid out in the
  /// page at the offset the reader sees.
  void _report() {
    if (_reported || !mounted) return;
    final block = context.findRenderObject();
    final page = Scrollable.maybeOf(context)?.context.findRenderObject();
    if (block is! RenderBox || page is! RenderBox) return;
    if (!block.attached || !block.hasSize || !page.attached || !page.hasSize || _scrolledAway(block)) return;
    final top = block.localToGlobal(Offset.zero, ancestor: page).dy;
    final height = block.size.height;
    final pageHeight = page.size.height;
    if (!top.isFinite || !height.isFinite || !pageHeight.isFinite || height <= 0) return;
    final visible = math.min(top + height, pageHeight) - math.max(top, 0.0);
    if (!(visible >= height / 2 || visible >= pageHeight / 2)) return;
    _reported = true;
    const TypedEvents().emit(PaywallProofShown(quotes: _shown.length));
  }

  /// A kept-alive block the list has taken out of its layout: it has a size but no place on the page.
  bool _scrolledAway(RenderObject block) {
    for (RenderObject? node = block; node != null; node = node.parent) {
      final slot = node.parentData;
      if (slot is SliverMultiBoxAdaptorParentData) return slot.keptAlive;
    }
    return false;
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    return KeyedSubtree(
      key: const Key('trial_paywall_proof'),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.xl, OmiSpacing.xxs, OmiSpacing.xl, OmiSpacing.xxs),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(context.l10n.paywallTrialProofLabel, textAlign: TextAlign.center, style: widget.labelStyle),
            for (final testimonial in _shown) ...[
              const SizedBox(height: OmiSpacing.sm),
              // One node per testimonial for a screen reader; English, left to right, in every locale.
              MergeSemantics(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      testimonial.quoted,
                      textAlign: TextAlign.center,
                      textDirection: TextDirection.ltr,
                      locale: const Locale('en'),
                      style: widget.quoteStyle,
                    ),
                    const SizedBox(height: 2),
                    Text(
                      testimonial.by,
                      textAlign: TextAlign.center,
                      textDirection: TextDirection.ltr,
                      locale: const Locale('en'),
                      style: widget.byStyle,
                    ),
                  ],
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
