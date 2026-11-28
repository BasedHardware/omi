// The menu a held transcript line opens on iPhone in the experimental design: the page blurs,
// the line lifts on a card and its actions are listed under it. The conversation page's "more"
// button opens the same card of actions under itself. Paint and layout only; the actions
// themselves belong to the transcript tab and the page.
import 'dart:ui' show ImageFilter;

import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/footer_glass.dart';

/// One action of the menu a held transcript line opens.
typedef TranscriptLineAction = ({Key key, String title, FaIconData icon, VoidCallback onTap});

/// The iPhone form of a held transcript line's menu (experimental design): the page blurs and
/// dims, the line stays where it was on a card, and its actions are listed on a second card under
/// it (over it when there is no room below). A tap anywhere else closes it.
Future<void> showTranscriptLineMenu(
  BuildContext context, {
  required Rect lineRect,
  required Widget preview,
  required List<TranscriptLineAction> actions,
}) {
  // A see-through route: the page stays visible, blurred, behind the menu.
  return showGeneralDialog<void>(
    context: context,
    useRootNavigator: true,
    barrierDismissible: true,
    barrierLabel: MaterialLocalizations.of(context).modalBarrierDismissLabel,
    barrierColor: Colors.transparent,
    transitionDuration: _MenuMotion.duration,
    pageBuilder: (context, animation, _) =>
        _TranscriptLineMenu(animation: animation, lineRect: lineRect, preview: preview, actions: actions),
  );
}

/// One row of a menu card in the experimental design. A null [onTap] shows the row dimmed and
/// dead; [startsGroup] puts a hairline above it, between groups of rows.
class GlassMenuEntry {
  const GlassMenuEntry({
    this.key,
    required this.title,
    this.subtitle,
    required this.icon,
    required this.onTap,
    this.destructive = false,
    this.startsGroup = false,
  });

  final Key? key;
  final String title;
  final String? subtitle;
  final Widget icon;
  final VoidCallback? onTap;
  final bool destructive;
  final bool startsGroup;
}

/// The same menu for a button (experimental design, iPhone): the page blurs and dims and the
/// actions are listed on a card under [anchor], ending on its right edge. A tap anywhere else
/// closes it. A list taller than the screen scrolls.
Future<void> showGlassButtonMenu(
  BuildContext context, {
  required Rect anchor,
  required List<GlassMenuEntry> entries,
}) {
  return showGeneralDialog<void>(
    context: context,
    useRootNavigator: true,
    barrierDismissible: true,
    barrierLabel: MaterialLocalizations.of(context).modalBarrierDismissLabel,
    barrierColor: Colors.transparent,
    transitionDuration: _MenuMotion.duration,
    pageBuilder: (context, animation, _) => _GlassButtonMenu(animation: animation, anchor: anchor, entries: entries),
  );
}

class _GlassButtonMenu extends StatelessWidget {
  const _GlassButtonMenu({required this.animation, required this.anchor, required this.entries});

  final Animation<double> animation;
  final Rect anchor;
  final List<GlassMenuEntry> entries;

  static const double _menuWidth = 260;
  static const double _gap = 8;

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    final curved = _MenuMotion.cards(animation);
    final top = (anchor.bottom + _gap).clamp(media.padding.top + _gap, media.size.height);
    final bottom = media.padding.bottom + _gap;
    // The card ends where the button ends, never closer to the screen edge than the menu's gap.
    final right = (media.size.width - anchor.right).clamp(_gap, media.size.width);
    return Material(
      type: MaterialType.transparency,
      child: Stack(
        children: [
          _MenuScrim(key: const Key('glass_button_menu_scrim'), animation: _MenuMotion.scrim(animation)),
          Positioned(
            top: top,
            right: right,
            bottom: bottom,
            width: _menuWidth.clamp(0.0, media.size.width - right - _gap),
            child: Align(
              alignment: Alignment.topRight,
              child: FadeTransition(
                opacity: curved,
                child: ScaleTransition(
                  alignment: Alignment.topRight,
                  scale: Tween<double>(begin: 0.86, end: 1).animate(curved),
                  child: _MenuCard(key: const Key('glass_button_menu'), entries: entries),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// How a menu opens and closes. The cards answer the hold at once on a fast curve; the page behind
/// blurs on its own, slower and even ramp. Blur is seen most at low strength (text is unreadable at
/// a fifth of the full value), so on the cards' curve the page looked blurred within three frames.
abstract final class _MenuMotion {
  /// The whole opening, which is the blur's ramp; closing runs on the same clock.
  static const Duration duration = Duration(milliseconds: 350);

  // The cards open in the first 220 ms; everything closes in the last 200 ms of the way back.
  static const double _cardsEnd = 220 / 350;
  static const double _closeStart = 150 / 350;

  static Animation<double> cards(Animation<double> route) => CurvedAnimation(
        parent: route,
        curve: const Interval(0, _cardsEnd, curve: Curves.easeOutCubic),
        reverseCurve: const Interval(_closeStart, 1, curve: Curves.easeIn),
      );

  static Animation<double> scrim(Animation<double> route) =>
      CurvedAnimation(parent: route, curve: Curves.linear, reverseCurve: const Interval(_closeStart, 1));
}

/// The blurred, dimmed page behind a menu; a tap on it closes the menu.
class _MenuScrim extends StatelessWidget {
  const _MenuScrim({super.key, required this.animation});

  final Animation<double> animation;

  @override
  Widget build(BuildContext context) {
    final dark = Theme.of(context).brightness == Brightness.dark;
    return Positioned.fill(
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: () => Navigator.of(context).pop(),
        child: AnimatedBuilder(
          animation: animation,
          // omi-perf-allow: blur-filter -- a transient menu route over a still page, closed by any tap; nothing scrolls under it
          builder: (context, _) => BackdropFilter(
            // omi-perf-allow: blur-filter -- same transient menu route
            filter: ImageFilter.blur(sigmaX: 18 * animation.value, sigmaY: 18 * animation.value),
            // The dimming settles a little ahead of the blur, so the page darkens without a step.
            child: ColoredBox(
              color: Colors.black.withValues(
                alpha: (dark ? 0.45 : 0.18) * Curves.easeOut.transform(animation.value.clamp(0.0, 1.0)),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The card of actions: a glyph, then the title. Rows of one group follow each other with no
/// line; a hairline, inset the same from both edges of the card, parts one group from the next.
class _MenuCard extends StatelessWidget {
  const _MenuCard({super.key, required this.entries});

  final List<GlassMenuEntry> entries;

  static const double rowHeight = 46;
  static const double _tallRowHeight = 58;
  // The glyph sits further in than the group hairline, and close to its title.
  static const double _iconLead = 20;
  static const double _iconSlot = 22;
  static const double _iconGap = 10;
  static const double _rowInset = 16;
  static const double _groupRuleSpace = 4;

  /// Room above the first row and under the last, so neither sits in the card's round corners.
  static const double edgeSpace = 8;

  /// The corner of a menu card, rounder than the app's largest radius token.
  static const BorderRadius corners = BorderRadius.all(Radius.circular(32));

  static BoxShadow shadowFor(bool dark) => GlassStyle.shadow(56, dark: dark, raised: true);

  @override
  Widget build(BuildContext context) {
    final dark = Theme.of(context).brightness == Brightness.dark;
    return Container(
      clipBehavior: Clip.antiAlias,
      decoration: BoxDecoration(
        color: GlassStyle.pressedFill(dark),
        borderRadius: _MenuCard.corners,
        boxShadow: [shadowFor(dark)],
      ),
      child: Material(
        type: MaterialType.transparency,
        child: SingleChildScrollView(
          padding: const EdgeInsets.symmetric(vertical: edgeSpace),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              for (var index = 0; index < entries.length; index++) ...[
                if (index > 0 && entries[index].startsGroup)
                  Container(
                    key: Key('glass_menu_group_rule_$index'),
                    height: 0.5,
                    margin: const EdgeInsets.symmetric(horizontal: _rowInset, vertical: _groupRuleSpace),
                    color: OmiColors.textPrimary.withValues(alpha: 0.16),
                  ),
                _row(context, entries[index]),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _row(BuildContext context, GlassMenuEntry entry) {
    final ink = entry.destructive ? OmiColors.danger : OmiColors.textPrimary;
    final height = entry.subtitle == null ? rowHeight : _tallRowHeight;
    final onTap = entry.onTap;
    return InkWell(
      key: entry.key,
      onTap: onTap == null
          ? null
          : () {
              Navigator.of(context).pop();
              onTap();
            },
      child: Opacity(
        opacity: onTap == null ? 0.4 : 1,
        child: SizedBox(
          height: height,
          child: Row(
            children: [
              // The glyph leads, in a slot of its own so the titles line up.
              const SizedBox(width: _iconLead),
              SizedBox(
                width: _iconSlot,
                child: Center(
                  child: IconTheme.merge(data: IconThemeData(color: ink), child: entry.icon),
                ),
              ),
              const SizedBox(width: _iconGap),
              Expanded(
                child: Container(
                  height: height,
                  alignment: AlignmentDirectional.centerStart,
                  margin: const EdgeInsetsDirectional.only(end: _rowInset),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        entry.title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: OmiType.body.copyWith(color: ink),
                      ),
                      if (entry.subtitle case final subtitle?)
                        Text(
                          subtitle,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
                        ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _TranscriptLineMenu extends StatelessWidget {
  const _TranscriptLineMenu({
    required this.animation,
    required this.lineRect,
    required this.preview,
    required this.actions,
  });

  final Animation<double> animation;
  final Rect lineRect;
  final Widget preview;
  final List<TranscriptLineAction> actions;

  static const double _gap = 8;
  static const double _cardPadding = 12;
  static const double _menuWidth = 196;

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    final dark = Theme.of(context).brightness == Brightness.dark;
    final curved = _MenuMotion.cards(animation);
    final menuHeight = actions.length * _MenuCard.rowHeight + _MenuCard.edgeSpace * 2;
    final top = media.padding.top + 8;
    final bottom = media.size.height - media.padding.bottom - 8;
    // The card is the line with a margin; a very long line is cut to what leaves room for the menu.
    final cardHeight = (lineRect.height + _cardPadding * 2).clamp(0.0, bottom - top - menuHeight - _gap);
    final cardTop = (lineRect.top - _cardPadding).clamp(top, bottom - cardHeight - _gap - menuHeight);
    final cardLeft = (lineRect.left - _cardPadding).clamp(8.0, media.size.width);
    final cardWidth = (lineRect.width + _cardPadding * 2).clamp(0.0, media.size.width - cardLeft - 8);
    // The design's raised-control fill and shadow (GlassStyle), opaque enough to read text on.
    final surface = GlassStyle.pressedFill(dark);
    final shadow = _MenuCard.shadowFor(dark);

    // A route has no Material above it; without one the text draws with the debug underline.
    return Material(
      type: MaterialType.transparency,
      child: Stack(
        children: [
          _MenuScrim(key: const Key('transcript_line_menu_scrim'), animation: _MenuMotion.scrim(animation)),
          Positioned(
            top: cardTop,
            left: cardLeft,
            width: cardWidth,
            child: FadeTransition(
              opacity: curved,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  ScaleTransition(
                    scale: Tween<double>(begin: 1, end: 1.02).animate(curved),
                    child: Container(
                      key: const Key('transcript_line_menu_preview'),
                      width: double.infinity,
                      constraints: BoxConstraints(maxHeight: cardHeight),
                      clipBehavior: Clip.antiAlias,
                      padding: const EdgeInsets.all(_cardPadding),
                      decoration: BoxDecoration(color: surface, borderRadius: _MenuCard.corners, boxShadow: [shadow]),
                      // The scrim below takes the taps: the copy of the line is for reading only.
                      child: IgnorePointer(
                        child: SingleChildScrollView(physics: const NeverScrollableScrollPhysics(), child: preview),
                      ),
                    ),
                  ),
                  const SizedBox(height: _gap),
                  SizedBox(
                    width: _menuWidth.clamp(0.0, cardWidth),
                    child: ScaleTransition(
                      alignment: Alignment.topLeft,
                      scale: Tween<double>(begin: 0.86, end: 1).animate(curved),
                      child: _MenuCard(
                        entries: [
                          for (final action in actions)
                            GlassMenuEntry(
                              key: action.key,
                              title: action.title,
                              icon: FaIcon(action.icon, size: 17),
                              onTap: action.onTap,
                            ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
