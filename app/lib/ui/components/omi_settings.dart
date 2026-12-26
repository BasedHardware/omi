import 'package:flutter/cupertino.dart';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/ui/components/omi_action_row.dart';
import 'package:omi/ui/omi_tokens.dart';

/// The on/off control for a setting. Neutral colours (INV-UI-1): on uses the palette accent.
///
/// Adaptive: a [CupertinoSwitch] on Apple platforms (inverse accent thumb), a Material
/// [Switch] elsewhere (styled by the app theme). Checkboxes are only for picking items out of a
/// list, never for a setting. Platform switches give their own haptic feedback.
///
/// Inside a settings row use `OmiSettingsRow.toggle`, which makes the whole row the target.
class OmiSwitch extends StatelessWidget {
  const OmiSwitch({super.key, required this.value, required this.onChanged});

  final bool value;

  /// Null disables the switch.
  final ValueChanged<bool>? onChanged;

  @override
  Widget build(BuildContext context) {
    switch (Theme.of(context).platform) {
      case TargetPlatform.iOS:
      case TargetPlatform.macOS:
        return CupertinoSwitch(
          value: value,
          onChanged: onChanged,
          activeTrackColor: OmiColors.accent,
          thumbColor: OmiColors.onAccent,
          inactiveThumbColor: OmiColors.textPrimary,
          inactiveTrackColor: OmiColors.surface3,
        );
      case TargetPlatform.android:
      case TargetPlatform.fuchsia:
      case TargetPlatform.linux:
      case TargetPlatform.windows:
        return Switch(value: value, onChanged: onChanged);
    }
  }
}

/// A section title above a group of rows or cards: 20pt semibold, optional supporting line and a
/// trailing control (e.g. a compact "Add" button).
class OmiSectionHeader extends StatelessWidget {
  const OmiSectionHeader(this.title, {super.key, this.subtitle, this.trailing});

  final String title;
  final String? subtitle;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(left: OmiSpacing.xxs, right: OmiSpacing.xxs, bottom: OmiSpacing.sm),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          OmiActionRow(
            gap: 0,
            // Two buttons wrap rather than break the title beside them.
            action: trailing == null || isLargeText(context)
                ? trailing
                : ConstrainedBox(
                    constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * 0.55),
                    child: trailing,
                  ),
            child: Semantics(header: true, child: Text(title, style: OmiType.title3)),
          ),
          if (subtitle != null) ...[
            const SizedBox(height: 6),
            Text(subtitle!, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
          ],
        ],
      ),
    );
  }
}

/// A rounded [OmiColors.surface1] card holding [OmiSettingsRow]s, separated by hairlines.
///
/// ```dart
/// OmiSettingsGroup(
///   header: l10n.account,
///   children: [
///     OmiSettingsRow(leading: const Icon(Icons.person), title: l10n.name, value: name, onTap: _editName),
///     OmiSettingsRow.toggle(title: l10n.autoSync, value: autoSync, onChanged: _setAutoSync),
///   ],
/// )
/// ```
class OmiSettingsGroup extends StatelessWidget {
  const OmiSettingsGroup({super.key, required this.children, this.header, this.headerSubtitle, this.footer});

  final List<Widget> children;

  /// Optional [OmiSectionHeader] title drawn above the card.
  final String? header;
  final String? headerSubtitle;

  /// Optional explanatory text under the card.
  final String? footer;

  @override
  Widget build(BuildContext context) {
    final rows = <Widget>[];
    for (var i = 0; i < children.length; i++) {
      if (i > 0) rows.add(Divider(height: 1, thickness: 1, color: OmiColors.border));
      rows.add(children[i]);
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        if (header != null) OmiSectionHeader(header!, subtitle: headerSubtitle),
        ClipRRect(
          borderRadius: OmiRadius.lgAll,
          child: Material(color: OmiColors.surface1, child: Column(mainAxisSize: MainAxisSize.min, children: rows)),
        ),
        if (footer != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, 0),
            child: Text(footer!, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
          ),
      ],
    );
  }
}

double _measure(BuildContext context, String text, TextStyle style, double Function(TextPainter) read) {
  final painter = TextPainter(
    text: TextSpan(text: text, style: DefaultTextStyle.of(context).style.merge(style)),
    textDirection: Directionality.of(context),
    textScaler: MediaQuery.textScalerOf(context),
  )..layout();
  final result = read(painter);
  painter.dispose();
  return result;
}

/// A title drawn a little smaller, by up to a quarter, when its longest word would otherwise break.
class _WholeWords extends StatelessWidget {
  const _WholeWords(this.text, {required this.style});

  final String text;
  final TextStyle style;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final word = _measure(context, text, style, (painter) => painter.minIntrinsicWidth);
        final fit = (constraints.maxWidth / word).clamp(0.75, 1.0);
        return Text(text, style: fit < 1 ? style.copyWith(fontSize: style.fontSize! * fit) : style);
      },
    );
  }
}

/// A still 8pt dot saying what state a connection is in: pass a status colour, or
/// [OmiColors.textTertiary] when there is nothing to do. For something live now use `OmiLiveDot`.
class OmiStatusDot extends StatelessWidget {
  const OmiStatusDot(this.color, {super.key});

  final Color color;

  @override
  Widget build(BuildContext context) => Container(
        width: 8,
        height: 8,
        decoration: BoxDecoration(color: color, shape: BoxShape.circle),
      );
}

/// One settings row: leading icon, title, optional subtitle, and one trailing element — a chevron
/// (navigates), a switch ([OmiSettingsRow.toggle]), a value text, or a custom widget.
///
/// The whole row is the touch target (at least 48pt tall) and one accessibility node. A row with
/// [onTap] and no other trailing element shows a chevron.
///
/// Place rows in an [OmiSettingsGroup]; a lone row paints no background of its own.
class OmiSettingsRow extends StatelessWidget {
  const OmiSettingsRow({
    super.key,
    required this.title,
    this.leading,
    this.status,
    this.subtitle,
    this.subtitleLeading,
    this.value,
    this.trailing,
    this.onTap,
    this.showChevron,
    this.isDestructive = false,
  })  : toggleValue = null,
        onToggle = null;

  /// A row whose trailing element is an [OmiSwitch]; tapping anywhere on the row flips it.
  const OmiSettingsRow.toggle({
    super.key,
    required this.title,
    required bool value,
    required ValueChanged<bool>? onChanged,
    this.leading,
    this.subtitle,
  })  : toggleValue = value,
        onToggle = onChanged,
        status = null,
        subtitleLeading = null,
        value = null,
        trailing = null,
        onTap = null,
        showChevron = false,
        isDestructive = false;

  final String title;

  /// Usually an [Icon] (20pt [OmiColors.textTertiary] by default through [IconTheme]); an app
  /// avatar (32pt) also fits.
  final Widget? leading;

  /// A status line under the title, above [subtitle].
  final Widget? status;

  final String? subtitle;

  /// A small state mark (an [OmiStatusDot] or a 14pt icon) before [subtitle]. Decorative: the
  /// subtitle says the state in words.
  final Widget? subtitleLeading;

  /// Current value shown trailing in secondary text ("English", "Off"). Ellipsized at 60% of the row;
  /// under the title when that would still break a word of it.
  final String? value;

  /// Custom trailing widget; wins over [value].
  final Widget? trailing;

  final VoidCallback? onTap;

  /// Force the chevron on or off. Defaults to on when the row has [onTap] and no [trailing].
  final bool? showChevron;

  /// Red title and icon, for rows like "Delete Account" or "Sign Out".
  final bool isDestructive;

  final bool? toggleValue;
  final ValueChanged<bool>? onToggle;

  bool get _isToggle => toggleValue != null;

  /// The width left for [value] beside [title] on a row [width] wide, with no word of the title broken;
  /// null when the value belongs under the title instead.
  double? _valueWidth(BuildContext context, double width, bool chevron) {
    if (isLargeText(context)) return null;
    final word = _measure(context, title, OmiType.body, (painter) => painter.minIntrinsicWidth);
    final shown = _measure(context, value!, OmiType.subhead, (painter) => painter.width);
    final icon = leading == null ? 0 : 24 + OmiSpacing.md;
    final end = OmiSpacing.xs + (chevron ? OmiSpacing.xxs + 20 : 0);
    final free = math.min(width * 0.6, width - icon - word - end);
    // A value too long for any row is shortened here; one that would fit alone is never cut for the title.
    return shown <= free || (shown > width * 0.6 && free >= 64) ? free : null;
  }

  @override
  Widget build(BuildContext context) {
    final titleColor = isDestructive ? OmiColors.danger : OmiColors.textPrimary;
    final chevron = showChevron ?? (onTap != null && trailing == null);

    Widget? trailingWidget;
    if (_isToggle) {
      trailingWidget = ExcludeSemantics(child: OmiSwitch(value: toggleValue!, onChanged: onToggle));
    } else if (trailing != null) {
      trailingWidget = trailing;
    }

    final showValue = value != null && trailingWidget == null;
    final stackTrailing = OmiActionRow.stacks(context, trailing);
    final row = ConstrainedBox(
      constraints: const BoxConstraints(minHeight: 48),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.md),
        child: LayoutBuilder(
          builder: (context, constraints) {
            final valueWidth = showValue ? _valueWidth(context, constraints.maxWidth, chevron) : null;
            final stackValue = showValue && valueWidth == null;
            return Row(
              children: [
                if (leading != null) ...[
                  IconTheme.merge(
                    data: IconThemeData(
                      size: 20,
                      color: isDestructive ? OmiColors.danger : OmiColors.textTertiary,
                    ),
                    // At least 24pt wide so icons line up; an avatar may be wider.
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(minWidth: 24),
                      child: Center(widthFactor: 1, child: leading),
                    ),
                  ),
                  const SizedBox(width: OmiSpacing.md),
                ],
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      _WholeWords(title, style: OmiType.body.copyWith(color: titleColor)),
                      if (status != null) ...[const SizedBox(height: 2), status!],
                      if (subtitle != null) ...[
                        const SizedBox(height: 2),
                        if (subtitleLeading == null)
                          Text(subtitle!, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary))
                        else
                          Row(
                            children: [
                              ExcludeSemantics(child: subtitleLeading!),
                              const SizedBox(width: 6),
                              Expanded(
                                child: Text(subtitle!, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
                              ),
                            ],
                          ),
                      ],
                      if (stackValue) ...[
                        const SizedBox(height: OmiSpacing.xxs),
                        Text(value!, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
                      ],
                      if (stackTrailing) ...[const SizedBox(height: OmiSpacing.xs), trailing!],
                    ],
                  ),
                ),
                if (valueWidth != null) ...[
                  const SizedBox(width: OmiSpacing.xs),
                  ConstrainedBox(
                    constraints: BoxConstraints(maxWidth: valueWidth),
                    child: Text(
                      value!,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      textAlign: TextAlign.end,
                      style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                    ),
                  ),
                ],
                if (trailingWidget != null && !stackTrailing) ...[
                  const SizedBox(width: OmiSpacing.xs),
                  trailingWidget,
                ],
                if (chevron) ...[
                  const SizedBox(width: OmiSpacing.xxs),
                  ExcludeSemantics(child: Icon(Icons.chevron_right, size: 20, color: OmiColors.textTertiary)),
                ],
              ],
            );
          },
        ),
      ),
    );

    if (_isToggle) {
      final enabled = onToggle != null;
      return MergeSemantics(
        child: Semantics(
          toggled: toggleValue,
          enabled: enabled,
          child: InkWell(onTap: enabled ? () => onToggle!(!toggleValue!) : null, child: row),
        ),
      );
    }
    if (onTap == null) return MergeSemantics(child: row);
    return MergeSemantics(
      child: Semantics(button: true, child: InkWell(onTap: onTap, child: row)),
    );
  }
}
