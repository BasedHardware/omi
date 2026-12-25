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
  const OmiFreshChrome({super.key, this.progress, this.onBack, this.trailing, this.top, required super.child});

  /// 0 to 1; null draws no bar.
  final double? progress;
  final VoidCallback? onBack;
  final Widget? trailing;

  /// Replaces the whole row.
  final Widget? top;

  static OmiFreshChrome? of(BuildContext context) => context.dependOnInheritedWidgetOfExactType<OmiFreshChrome>();

  @override
  bool updateShouldNotify(OmiFreshChrome oldWidget) =>
      progress != oldWidget.progress ||
      onBack != oldWidget.onBack ||
      trailing != oldWidget.trailing ||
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
          value: SystemUiOverlayStyle.dark,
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
        SizedBox(
          height: 48,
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

/// White, lifted, hairline edge; [selected] wears the blue outline.
class OmiFreshCard extends StatelessWidget {
  const OmiFreshCard({
    super.key,
    required this.child,
    this.selected = false,
    this.padding = EdgeInsets.zero,
    this.radius = 22,
    this.onTap,
  });

  final Widget child;
  final bool selected;
  final EdgeInsets padding;
  final double radius;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final corners = BorderRadius.circular(radius);
    return AnimatedContainer(
      duration: OmiMotion.of(context).quick,
      decoration: BoxDecoration(
        color: selected ? Colors.white : OmiFresh.card,
        borderRadius: corners,
        boxShadow: selected ? OmiFresh.selectedShadow : OmiFresh.cardShadow,
      ),
      // In front of the content, so the outline changes width without moving it.
      foregroundDecoration: BoxDecoration(
        borderRadius: corners,
        border: Border.all(color: selected ? OmiFresh.blue : OmiFresh.hairline, width: selected ? 2 : 1),
      ),
      child: Material(
        type: MaterialType.transparency,
        borderRadius: corners,
        clipBehavior: Clip.antiAlias,
        child: InkWell(onTap: onTap, child: Padding(padding: padding, child: child)),
      ),
    );
  }
}

/// A short state in a capsule: "Connected".
class OmiFreshPill extends StatelessWidget {
  const OmiFreshPill({super.key, required this.leading, required this.label});

  final Widget leading;
  final String label;

  @override
  Widget build(BuildContext context) => OmiFreshCard(
        radius: OmiRadius.pill,
        padding: const EdgeInsets.fromLTRB(10, 8, 14, 8),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            ExcludeSemantics(child: leading),
            const SizedBox(width: 8),
            Flexible(child: Text(label, style: OmiFresh.label)),
          ],
        ),
      );
}

/// A square with an icon, at the start of a row.
class OmiFreshTile extends StatelessWidget {
  const OmiFreshTile({super.key, this.icon, this.text, this.selected = false, this.size = 44});

  final String? icon;

  /// "1×", "3s": how the button is pressed.
  final String? text;
  final bool selected;
  final double size;

  @override
  Widget build(BuildContext context) {
    final color = selected ? OmiFresh.blue : OmiFresh.ink;
    return ExcludeSemantics(
      child: Container(
        width: size,
        height: size,
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: selected ? OmiFresh.blueWash : OmiFresh.tile,
          borderRadius: BorderRadius.circular(size * 0.32),
        ),
        child: icon != null
            ? OmiFreshIcon(icon!, color: color)
            : MediaQuery.withNoTextScaling(child: Text(text ?? '', style: OmiFresh.rowTitle.copyWith(color: color))),
      ),
    );
  }
}

/// The round mark at the end of a choice.
class OmiFreshCheck extends StatelessWidget {
  const OmiFreshCheck({super.key, required this.on, this.size = 24});

  final bool on;
  final double size;

  @override
  Widget build(BuildContext context) => AnimatedContainer(
        duration: OmiMotion.of(context).quick,
        width: size,
        height: size,
        alignment: Alignment.center,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          color: on ? OmiFresh.blue : Colors.transparent,
          border: on ? null : Border.all(color: OmiFresh.faint, width: 1.5),
        ),
        child: on ? Icon(Icons.check_rounded, size: size * 0.7, color: Colors.white) : null,
      );
}

/// One of a few answers, each with a line of what it does.
class OmiFreshOption extends StatelessWidget {
  const OmiFreshOption({
    super.key,
    required this.icon,
    required this.title,
    required this.detail,
    required this.selected,
    required this.onTap,
    this.tag,
  });

  final String icon;
  final String title;
  final String detail;
  final bool selected;
  final VoidCallback onTap;

  /// "Recommended", on the card's top edge.
  final String? tag;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      selected: selected,
      child: Stack(
        clipBehavior: Clip.none,
        children: [
          OmiFreshCard(
            selected: selected,
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
            onTap: onTap,
            child: Row(
              children: [
                OmiFreshTile(icon: icon, selected: selected),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(title, style: OmiFresh.rowTitle),
                      const SizedBox(height: 2),
                      Text(detail, style: OmiFresh.rowDetail),
                    ],
                  ),
                ),
                const SizedBox(width: OmiSpacing.sm),
                OmiFreshCheck(on: selected),
              ],
            ),
          ),
          if (tag != null)
            PositionedDirectional(
              end: 18,
              top: -10,
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
                decoration: BoxDecoration(color: OmiFresh.ink, borderRadius: BorderRadius.circular(7)),
                child: Text(
                  tag!.toUpperCase(),
                  textScaler: MediaQuery.textScalerOf(context).clamp(maxScaleFactor: 1.3),
                  style: const TextStyle(
                    fontFamily: OmiFresh.text,
                    fontSize: 9.5,
                    height: 1.3,
                    letterSpacing: 1.1,
                    fontWeight: FontWeight.w600,
                    color: Colors.white,
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

/// A short answer in a grid ([OmiFreshChipGrid]).
class OmiFreshChip extends StatelessWidget {
  const OmiFreshChip(
      {super.key, required this.leading, required this.label, required this.selected, required this.onTap});

  final Widget leading;
  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Semantics(
        button: true,
        selected: selected,
        child: OmiFreshCard(
          selected: selected,
          radius: 18,
          onTap: onTap,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 56),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
              child: Row(
                children: [
                  ExcludeSemantics(child: SizedBox(width: 22, child: Center(child: leading))),
                  const SizedBox(width: 10),
                  Expanded(child: Text(label, style: OmiFresh.rowTitle.copyWith(fontSize: 16))),
                ],
              ),
            ),
          ),
        ),
      );
}

/// Two columns; one at large text or on a very narrow screen.
class OmiFreshChipGrid extends StatelessWidget {
  const OmiFreshChipGrid({super.key, required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, box) {
        const gap = 10.0;
        final columns = MediaQuery.textScalerOf(context).scale(1) > 1.3 || box.maxWidth < 280 ? 1 : 2;
        final width = ((box.maxWidth - gap * (columns - 1)) / columns).floorToDouble();
        return Wrap(
          spacing: gap,
          runSpacing: gap,
          children: [for (final child in children) SizedBox(width: width, child: child)],
        );
      });
}

/// A row in a card ([OmiFreshRows]).
class OmiFreshRow extends StatelessWidget {
  const OmiFreshRow({
    super.key,
    this.leading,
    required this.title,
    this.detail,
    this.trailing,
    this.onTap,
    this.color = OmiFresh.ink,
    this.weight = FontWeight.w600,
    this.vertical = 13,
  });

  final Widget? leading;
  final String title;
  final String? detail;

  /// A chevron when the row opens something and nothing is given here.
  final Widget? trailing;
  final VoidCallback? onTap;
  final Color color;
  final FontWeight weight;
  final double vertical;

  @override
  Widget build(BuildContext context) {
    final end =
        trailing ?? (onTap == null ? null : const OmiFreshIcon('chevron-right', size: 20, color: OmiFresh.faint));
    final row = ConstrainedBox(
      constraints: const BoxConstraints(minHeight: kMinInteractiveDimension),
      child: Padding(
        padding: EdgeInsets.symmetric(horizontal: 16, vertical: vertical),
        child: Row(
          children: [
            if (leading != null) ...[ExcludeSemantics(child: leading), const SizedBox(width: 14)],
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: OmiFresh.rowTitle.copyWith(color: color, fontWeight: weight)),
                  if (detail != null) ...[const SizedBox(height: 1), Text(detail!, style: OmiFresh.rowDetail)],
                ],
              ),
            ),
            if (end != null) ...[const SizedBox(width: OmiSpacing.sm), end],
          ],
        ),
      ),
    );
    if (onTap == null) return MergeSemantics(child: row);
    return Semantics(button: true, child: InkWell(onTap: onTap, child: row));
  }
}

/// Rows in one card, a hairline between them.
class OmiFreshRows extends StatelessWidget {
  const OmiFreshRows({super.key, required this.children, this.divided = true});

  final List<Widget> children;
  final bool divided;

  @override
  Widget build(BuildContext context) => OmiFreshCard(
        padding: const EdgeInsets.symmetric(vertical: 4),
        child: Column(
          children: [
            for (final (index, child) in children.indexed) ...[
              if (index > 0 && divided)
                const Padding(
                  padding: EdgeInsets.symmetric(horizontal: 16),
                  child: Divider(height: 1, thickness: 1, color: OmiFresh.hairline),
                ),
              child,
            ],
          ],
        ),
      );
}

/// What to do with the Omi in the reader's hand: how to press, and what happens then.
class OmiFreshAction extends StatelessWidget {
  const OmiFreshAction({super.key, required this.press, required this.title, required this.detail});

  /// "1×" or "3s".
  final String press;
  final String title;
  final String detail;

  @override
  Widget build(BuildContext context) => OmiFreshCard(
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 16),
        child: Row(
          children: [
            ExcludeSemantics(
              child: Container(
                width: 52,
                height: 52,
                alignment: Alignment.center,
                decoration: const BoxDecoration(shape: BoxShape.circle, gradient: OmiFresh.primaryFill),
                child: MediaQuery.withNoTextScaling(
                  child: Text(
                    press,
                    style: const TextStyle(fontFamily: OmiFresh.text, fontSize: 19, height: 1, color: Colors.white),
                  ),
                ),
              ),
            ),
            const SizedBox(width: 16),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: OmiFresh.rowTitle),
                  const SizedBox(height: 2),
                  Text(detail, style: OmiFresh.rowDetail),
                ],
              ),
            ),
          ],
        ),
      );
}

/// The pendant's light.
enum OmiLight { blue, red, off }

/// Omi without its cord, as the light on it looks now. [pressing] shows a press on a loop; [listening]
/// sends rings out. It gives way on a short screen.
class OmiFreshPendant extends StatefulWidget {
  const OmiFreshPendant({
    super.key,
    required this.light,
    this.size = 268,
    this.pressing = false,
    this.listening = false,
  });

  final OmiLight light;
  final double size;
  final bool pressing;
  final bool listening;

  static String asset(OmiLight light) => switch (light) {
        OmiLight.blue => Assets.images.omiWithoutRope.path,
        OmiLight.red => Assets.images.omiWithoutRopeRed.path,
        OmiLight.off => Assets.images.omiWithoutRopeTurnedOff.path,
      };

  @override
  State<OmiFreshPendant> createState() => _OmiFreshPendantState();
}

class _OmiFreshPendantState extends State<OmiFreshPendant> with SingleTickerProviderStateMixin {
  late final AnimationController _loop = AnimationController(vsync: this, duration: const Duration(milliseconds: 1800));

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didUpdateWidget(OmiFreshPendant oldWidget) {
    super.didUpdateWidget(oldWidget);
    _sync();
  }

  void _sync() {
    final moving = (widget.pressing || widget.listening) && !(MediaQuery.maybeDisableAnimationsOf(context) ?? false);
    if (moving && !_loop.isAnimating) _loop.repeat();
    if (!moving && _loop.isAnimating) {
      _loop.stop();
      _loop.value = 0;
    }
  }

  @override
  void dispose() {
    _loop.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final size = math.min(widget.size, MediaQuery.sizeOf(context).height * 0.3);
    final pixels = (size * MediaQuery.devicePixelRatioOf(context)).round();
    final picture = AnimatedSwitcher(
      duration: OmiMotion.of(context).standard,
      child: Image.asset(
        OmiFreshPendant.asset(widget.light),
        key: ValueKey(widget.light),
        width: size,
        height: size,
        cacheWidth: pixels,
        gaplessPlayback: true,
      ),
    );
    return ExcludeSemantics(
      child: AnimatedBuilder(
        animation: _loop,
        child: picture,
        builder: (context, child) {
          final t = _loop.value;
          // In by a third, held a moment, then out.
          final press = !widget.pressing
              ? 0.0
              : t < 0.3
                  ? t / 0.3
                  : (t < 0.45 ? 1.0 : math.max(0.0, 1 - (t - 0.45) / 0.3));
          return Stack(
            alignment: Alignment.center,
            clipBehavior: Clip.none,
            children: [
              if (widget.listening)
                for (var ring = 0; ring < 3; ring++) _ring(size, (t + ring / 3) % 1),
              Transform.scale(scale: 1 - 0.045 * press, child: child),
            ],
          );
        },
      ),
    );
  }

  /// Rings do not take part in layout, so nothing under the picture moves.
  Widget _ring(double size, double at) => Positioned.fill(
        child: Transform.scale(
          scale: 1.06 + 0.5 * at,
          child: DecoratedBox(
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              border: Border.all(color: OmiFresh.blue.withValues(alpha: 0.45 * (1 - at)), width: 1.5),
            ),
          ),
        ),
      );
}

/// Sound as bars. [phase] moves them; still when it stays.
class OmiFreshWave extends StatelessWidget {
  const OmiFreshWave({super.key, required this.color, this.phase = 0, this.level = 1, this.height = 34});

  final Color color;
  final double phase;
  final double level;
  final double height;

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
        child: SizedBox(
          height: height,
          width: double.infinity,
          child: CustomPaint(painter: _WavePainter(color, phase, level)),
        ),
      );
}

class _WavePainter extends CustomPainter {
  const _WavePainter(this.color, this.phase, this.level);

  final Color color;
  final double phase;
  final double level;

  static const _shape = [.2, .35, .6, .3, .75, 1.0, .55, .35, .8, .5, .25, .45, .7, .95, .6, .3, .2, .4, .65, .4, .85];

  @override
  void paint(Canvas canvas, Size size) {
    const bar = 3.0;
    const step = 6.0;
    final paint = Paint()..color = color;
    for (var i = 0; i * step + bar <= size.width; i++) {
      final sway = phase == 0 ? 1.0 : 0.6 + 0.4 * math.sin(phase * 2 * math.pi + i * 0.7).abs();
      final height = math.max(4.0, size.height * _shape[i % _shape.length] * sway * level.clamp(0.0, 1.0));
      canvas.drawRRect(
        RRect.fromRectAndRadius(
          Rect.fromLTWH(i * step, (size.height - height) / 2, bar, height),
          const Radius.circular(2),
        ),
        paint,
      );
    }
  }

  @override
  bool shouldRepaint(_WavePainter old) => old.color != color || old.phase != phase || old.level != level;
}
