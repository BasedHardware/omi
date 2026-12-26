import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:flutter_svg/flutter_svg.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/ui/components/omi_nav_buttons.dart';
import 'package:omi/ui/omi_theme.dart';
import 'package:omi/ui/omi_tokens.dart';

/// Marks everything below it as drawn in the omi.me look ([OmiFresh]), whatever the app's own look is.
/// Screens shared with today's onboarding ask [of] in `build` and lay themselves out for it.
class OmiFreshScope extends InheritedWidget {
  const OmiFreshScope({super.key, required super.child});

  static bool of(BuildContext context) => context.dependOnInheritedWidgetOfExactType<OmiFreshScope>() != null;

  @override
  bool updateShouldNotify(OmiFreshScope oldWidget) => false;
}

/// What a flow puts around each of its pages: where the reader is, the way back, and the control in
/// the top corner. A page draws it through [OmiFreshPage].
class OmiFreshChrome extends InheritedWidget {
  const OmiFreshChrome(
      {super.key, this.progress, this.onBack, this.trailing, this.notice, this.top, required super.child});

  /// 0 to 1; null draws no bar.
  final double? progress;
  final VoidCallback? onBack;
  final Widget? trailing;

  /// One line under the row, about something the page cannot do right now.
  final Widget? notice;

  /// Replaces the whole row.
  final Widget? top;

  static OmiFreshChrome? of(BuildContext context) => context.dependOnInheritedWidgetOfExactType<OmiFreshChrome>();

  @override
  bool updateShouldNotify(OmiFreshChrome oldWidget) =>
      progress != oldWidget.progress ||
      onBack != oldWidget.onBack ||
      trailing != oldWidget.trailing ||
      notice != oldWidget.notice ||
      top != oldWidget.top;
}

/// Where the soft colour wash sits on a page.
enum OmiAura { none, top, bottom }

/// The colour wash of the omi.me look, fading into the page.
class OmiAuraWash extends StatelessWidget {
  const OmiAuraWash({super.key, required this.at, this.opacity = 0.85});

  final OmiAura at;
  final double opacity;

  @override
  Widget build(BuildContext context) {
    if (at == OmiAura.none) return const SizedBox.shrink();
    final top = at == OmiAura.top;
    final media = MediaQuery.of(context);
    return ExcludeSemantics(
      child: IgnorePointer(
        child: Align(
          alignment: top ? Alignment.topCenter : Alignment.bottomCenter,
          child: SizedBox(
            width: double.infinity,
            height: media.size.height * 0.4,
            child: ShaderMask(
              blendMode: BlendMode.dstIn,
              shaderCallback: (rect) => LinearGradient(
                begin: top ? Alignment.topCenter : Alignment.bottomCenter,
                end: top ? Alignment.bottomCenter : Alignment.topCenter,
                colors: [Colors.white, Colors.white, Colors.white.withValues(alpha: 0)],
                stops: const [0, 0.3, 1],
              ).createShader(rect),
              child: Image.asset(
                Assets.onboarding.aura.path,
                fit: BoxFit.cover,
                opacity: AlwaysStoppedAnimation(opacity),
                gaplessPlayback: true,
                frameBuilder: (context, image, frame, wasLoaded) => wasLoaded
                    ? image
                    : AnimatedOpacity(
                        opacity: frame == null ? 0 : 1,
                        duration: OmiMotion.of(context).standard,
                        child: image,
                      ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The page colour and the wash behind Home while the app wears the look; [child] alone otherwise.
/// The child keeps its place in the tree, so switching the look does not restart Home.
class HomeBackdrop extends StatelessWidget {
  const HomeBackdrop({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) => Stack(
        fit: StackFit.expand,
        children: [
          if (OmiColors.isFresh) ...[
            const ColoredBox(color: OmiFresh.page),
            const OmiAuraWash(at: OmiAura.top),
          ],
          KeyedSubtree(key: const ValueKey('home'), child: child),
        ],
      );
}

/// A page in the omi.me look.
///
/// The top row (progress, back, the corner control) and [footer] stay; the rest scrolls when it does
/// not fit. [content] starts under the top row. With a [hero] the picture is centred in the free space
/// and [content] sits under it, above the buttons. At the accessibility text sizes the footer scrolls
/// too, so every line stays reachable on a small phone.
class OmiFreshPage extends StatelessWidget {
  const OmiFreshPage({
    super.key,
    required this.content,
    this.footer = const [],
    this.hero,
    this.header = const [],
    this.aura = OmiAura.none,
  });

  final List<Widget> content;
  final List<Widget> footer;
  final Widget? hero;

  /// Words above [hero], for a page whose lower half another window covers.
  final List<Widget> header;
  final OmiAura aura;

  static const double gutter = 24;

  @override
  Widget build(BuildContext context) {
    final insets = MediaQuery.paddingOf(context);
    final scrollFooter = MediaQuery.textScalerOf(context).scale(1) > 1.6;
    const side = EdgeInsets.symmetric(horizontal: gutter);
    final foot = Padding(
      padding: side,
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: footer),
    );
    return OmiFreshScope(
      child: Theme(
        data: buildOmiTheme(brightness: Brightness.light, fresh: true),
        child: AnnotatedRegion<SystemUiOverlayStyle>(
          value: OmiFresh.systemBars,
          child: Scaffold(
            backgroundColor: OmiFresh.page,
            body: DefaultTextStyle.merge(
              style: const TextStyle(fontFamily: OmiFresh.text, color: OmiFresh.ink),
              child: Stack(
                children: [
                  if (aura != OmiAura.none) Positioned.fill(child: OmiAuraWash(at: aura)),
                  // Keyed, like the content below: a page that gains or loses its wash or its picture keeps
                  // the state of what is on it (a running search, a text field).
                  Column(
                    key: const ValueKey('page'),
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      SizedBox(height: insets.top),
                      OmiFreshChrome.of(context)?.top ?? const _TopRow(),
                      Expanded(
                        child: LayoutBuilder(
                          builder: (context, box) => SingleChildScrollView(
                            child: ConstrainedBox(
                              constraints: BoxConstraints(minHeight: box.maxHeight),
                              child: Column(
                                mainAxisAlignment:
                                    hero == null ? MainAxisAlignment.start : MainAxisAlignment.spaceBetween,
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                children: [
                                  if (header.isNotEmpty)
                                    Padding(
                                      padding: side.copyWith(top: OmiSpacing.sm),
                                      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: header),
                                    )
                                  // Splits the free space around a centred picture.
                                  else if (hero != null)
                                    const SizedBox.shrink(),
                                  if (hero != null)
                                    Padding(
                                      padding: const EdgeInsets.symmetric(vertical: OmiSpacing.md),
                                      child: Center(child: hero),
                                    ),
                                  Padding(
                                    key: const ValueKey('content'),
                                    padding: side.copyWith(top: hero == null ? OmiSpacing.sm : 0),
                                    child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: content),
                                  ),
                                  if (scrollFooter) foot,
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                      if (!scrollFooter) foot,
                      SizedBox(height: math.max(insets.bottom, OmiSpacing.md)),
                    ],
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _TopRow extends StatelessWidget {
  const _TopRow();

  @override
  Widget build(BuildContext context) {
    final chrome = OmiFreshChrome.of(context);
    final progress = chrome?.progress;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(OmiFreshPage.gutter, 6, OmiFreshPage.gutter, 6),
          child: progress == null ? const SizedBox(height: 3) : OmiFreshProgress(value: progress),
        ),
        ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 48),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 14),
            child: Row(
              children: [
                if (chrome?.onBack != null)
                  OmiBackButton(key: const Key('onboarding_back'), onPressed: chrome!.onBack, color: OmiFresh.ink),
                const Spacer(),
                if (chrome?.trailing != null) chrome!.trailing!,
              ],
            ),
          ),
        ),
        if (chrome?.notice != null)
          // It does not scroll with the page, so at the largest text it must not take the page's room.
          MediaQuery.withClampedTextScaling(
            maxScaleFactor: 1.6,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiFreshPage.gutter),
              child: chrome!.notice,
            ),
          ),
      ],
    );
  }
}

/// How far the reader is, as one thin bar.
class OmiFreshProgress extends StatelessWidget {
  const OmiFreshProgress({super.key, required this.value});

  final double value;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      value: '${(value * 100).round()}%',
      child: ClipRRect(
        borderRadius: OmiRadius.pillAll,
        child: TweenAnimationBuilder<double>(
          tween: Tween(end: value),
          duration: OmiMotion.of(context).emphasized,
          curve: OmiMotion.emphasizedCurve,
          builder: (context, value, _) => SizedBox(
            height: 3,
            child: Stack(
              fit: StackFit.expand,
              children: [
                const ColoredBox(color: OmiFresh.track),
                FractionallySizedBox(
                  alignment: AlignmentDirectional.centerStart,
                  widthFactor: value.clamp(0, 1),
                  child: const ColoredBox(color: OmiFresh.blue),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// A page's opening: a small blue word for where the reader is, the headline, and at most one line.
class OmiFreshHead extends StatelessWidget {
  const OmiFreshHead({super.key, this.kicker, required this.title, this.body, this.titleKey, this.size = 31});

  final String? kicker;
  final String title;
  final String? body;
  final Key? titleKey;
  final double size;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (kicker != null) ...[OmiFreshKicker(kicker!), const SizedBox(height: OmiSpacing.sm)],
        Semantics(header: true, child: OmiFreshHeadline(title, key: titleKey, size: size)),
        if (body != null) ...[const SizedBox(height: 10), Text(body!, style: OmiFresh.body)],
      ],
    );
  }
}

class OmiFreshKicker extends StatelessWidget {
  const OmiFreshKicker(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) {
    final family = OmiFresh.displayFamily(context);
    return Text(
      text.toUpperCase(),
      style: TextStyle(
        fontFamily: family,
        fontFamilyFallback: const [OmiFresh.text],
        fontSize: 11.5,
        height: 1.4,
        letterSpacing: family == OmiFresh.display ? 2.76 : 1.2,
        color: OmiFresh.blue,
      ),
    );
  }
}

/// A headline. Digits are always set in Geist: Electrolize's read as another typeface next to them.
class OmiFreshHeadline extends StatelessWidget {
  const OmiFreshHeadline(this.text, {super.key, this.size = 31, this.color = OmiFresh.ink});

  final String text;
  final double size;
  final Color color;

  static final _digits = RegExp(r'[0-9%×$]+');

  @override
  Widget build(BuildContext context) {
    final style = TextStyle(
      fontFamily: OmiFresh.displayFamily(context),
      fontFamilyFallback: const [OmiFresh.text],
      fontSize: size,
      height: 1.2,
      letterSpacing: -0.2,
      color: color,
    );
    final spans = <TextSpan>[];
    text.splitMapJoin(
      _digits,
      onMatch: (match) {
        spans.add(TextSpan(text: match[0], style: const TextStyle(fontFamily: OmiFresh.text)));
        return '';
      },
      onNonMatch: (words) {
        if (words.isNotEmpty) spans.add(TextSpan(text: words));
        return '';
      },
    );
    return Text.rich(
      TextSpan(children: spans),
      style: style,
      textScaler: MediaQuery.textScalerOf(context).clamp(maxScaleFactor: 1.6),
    );
  }
}

/// One line icon of the look's set (Lucide, ISC), by file name.
class OmiFreshIcon extends StatelessWidget {
  const OmiFreshIcon(this.name, {super.key, this.size = 21, this.color = OmiFresh.ink});

  final String name;
  final double size;
  final Color color;

  @override
  Widget build(BuildContext context) => SvgPicture.asset(
        'assets/onboarding/$name.svg',
        width: size,
        height: size,
        colorFilter: ColorFilter.mode(color, BlendMode.srcIn),
        excludeFromSemantics: true,
      );
}
