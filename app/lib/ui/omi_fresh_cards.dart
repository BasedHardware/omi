// What stands on a page of the omi.me look (omi_fresh.dart): cards, rows, choices and the press card.
// Everything interactive here is a button for assistive technology and grows with the text.
import 'package:flutter/material.dart';

import 'package:omi/ui/omi_fresh.dart';
import 'package:omi/ui/omi_tokens.dart';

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
      child: SizedBox.square(
        dimension: size,
        child: DecoratedBox(
          decoration: BoxDecoration(
            color: selected ? OmiFresh.blueWash : OmiFresh.tile,
            borderRadius: BorderRadius.circular(size * 0.32),
          ),
          child: Center(
            child: icon != null
                ? OmiFreshIcon(icon!, color: color)
                : MediaQuery.withNoTextScaling(
                    child: Text(text ?? '', style: OmiFresh.rowTitle.copyWith(color: color))),
          ),
        ),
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
              child: SizedBox.square(
                dimension: 52,
                child: DecoratedBox(
                  decoration: const BoxDecoration(shape: BoxShape.circle, gradient: OmiFresh.primaryFill),
                  child: Center(
                    child: MediaQuery.withNoTextScaling(
                      child: Text(
                        press,
                        style: const TextStyle(fontFamily: OmiFresh.text, fontSize: 19, height: 1, color: Colors.white),
                      ),
                    ),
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
