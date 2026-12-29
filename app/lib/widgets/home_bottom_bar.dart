import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/ui/navigation/omi_panes.dart';
import 'package:omi/ui/omi_tokens.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/footer_glass.dart';

/// The two-bubbles glyph (FontAwesome `comments`, regular weight) that marks Ask Omi everywhere it
/// appears, so every entry point reads as one family.
const FaIconData kAskOmiGlyph = FontAwesomeIcons.comments;

/// The Home shell has no tab bar: Home and Tasks are switched at the top of the screen, and the only
/// thing at the bottom is Home's floating Ask Omi bar. These helpers are the one source of the space
/// that bar and the system inset take, so nothing positions itself with a literal.

/// Height of the fade that dissolves list content just above the chat bar. Paint only.
const double kHomeBottomFadeHeight = 20;

/// Height of Home's floating chat bar: as tall as the bar of the Listening and conversation pages
/// (`detailFloatingBarHeight`), so the bottom bar is one bar across the three.
const double kHomeChatBarHeight = 56;

/// Space every Home-shell page leaves below its last row so it can scroll clear of the screen edge.
const double kHomeScrollEndPadding = 24;

/// The bottom inset the shell reserves for system chrome.
///
/// viewPadding, not padding: the home Scaffold sets resizeToAvoidBottomInset: false, and
/// padding.bottom collapses to zero while a keyboard is open.
double homeBottomInset(BuildContext context) => MediaQuery.viewPaddingOf(context).bottom;

/// Distance from the bottom of the screen that a Home-shell page without the chat bar (Tasks)
/// clears: the system inset plus a little air.
double homeBottomClearance(BuildContext context) => homeBottomInset(context) + kHomeScrollEndPadding;

/// Offset from the bottom of the screen to the bottom edge of Home's chat bar: where the Listening
/// and conversation pages' bar rests (`detailFloatingBarBottom`), so Ask Omi does not jump between
/// Home and those pages.
double homeChatBarOffset(BuildContext context) =>
    OmiPanes.besideStrip(context) ? homeBottomInset(context) : math.max(32, homeBottomInset(context));

/// Distance from the bottom of the screen that Home content clears to stay out from under the
/// floating chat bar, with a little air above it.
double homeChatBarClearance(BuildContext context) => homeChatBarOffset(context) + kHomeChatBarHeight + 20;

/// Interpolate the light fade through transparent page-coloured pixels. A zero-alpha black stop
/// darkens intermediate gradient colours and shows up as a grey band against the light page.
Color get _fadeStart => OmiColors.isLight ? OmiColors.surface0.withValues(alpha: 0) : Colors.transparent;

/// The backdrop behind Home's floating [Ask Omi | record] row: solid page colour from the screen
/// edge up through the row, fading out above it, so list content never shows between the chat bar
/// and the record button or around them. Paint only; a [Stack] child placed before the row.
class HomeChatBarBackdrop extends StatelessWidget {
  const HomeChatBarBackdrop({super.key});

  @override
  Widget build(BuildContext context) {
    // Glass needs the list behind it; a solid block would leave it nothing to refract. Still a
    // Positioned: an unpositioned child would size Home's footer Stack to itself (nothing), and the
    // row of controls is laid out against that Stack.
    if (ExperimentalDesign.of(context)) return const Positioned.fill(child: SizedBox.shrink());
    final solid = homeChatBarOffset(context) + kHomeChatBarHeight;
    final height = solid + kHomeBottomFadeHeight;
    return Positioned(
      left: 0,
      right: 0,
      bottom: 0,
      height: height,
      child: IgnorePointer(
        child: DecoratedBox(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              stops: [0.0, kHomeBottomFadeHeight / height, 1.0],
              colors: [_fadeStart, OmiColors.surface0, OmiColors.surface0],
            ),
          ),
        ),
      ),
    );
  }
}

/// The footer capsules hold their label up to this scale; past it the label stops growing instead of
/// clipping, as the system's own tab bars do.
TextScaler footerLabelScaler(BuildContext context) => MediaQuery.textScalerOf(context).clamp(maxScaleFactor: 1.8);

/// Home's bottom bar: the Listening page's Ask Omi pill at full width, with no Pause or End beside
/// it (a live recording's controls stay behind its Home row). Opens the chat.
class HomeAskOmiButton extends StatelessWidget {
  final VoidCallback? onTap;

  const HomeAskOmiButton({super.key, this.onTap});

  @override
  Widget build(BuildContext context) {
    final label = context.l10n.askOmi;
    // One button node with the label once: the Text inside would repeat it.
    return Semantics(
      container: true,
      button: true,
      label: label,
      onTap: onTap,
      excludeSemantics: true,
      child: GestureDetector(
        key: const ValueKey('home_ask_omi_bar'),
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: FooterGlassSurface(
          height: kHomeChatBarHeight,
          raised: true,
          onTap: onTap,
          child: Text(
            label,
            maxLines: 1,
            style: OmiType.headline,
            textAlign: TextAlign.center,
            textScaler: footerLabelScaler(context),
          ),
        ),
      ),
    );
  }
}
