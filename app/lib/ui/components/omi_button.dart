import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/ui/components/omi_readable_width.dart';
import 'package:omi/ui/components/omi_spinner.dart';
import 'package:omi/ui/omi_fresh.dart';
import 'package:omi/ui/omi_tokens.dart';

/// What a button does, which decides how loud it is.
enum OmiButtonVariant {
  /// The one main action on a screen or sheet: neutral accent fill and inverse label.
  primary,

  /// Other actions next to a primary, or the only action on a quiet surface (empty/error states).
  secondary,

  /// Deletes, disconnects, signs out of something that cannot be undone: red label on a red tint.
  destructive,

  /// Low-emphasis text action ("Skip", "Learn More", a dialog's Cancel): no fill.
  tertiary,

  /// A labelled action inside a row of [OmiIconButton.filled] circles (a page header): the same
  /// surface-1 fill and primary-text label and glyph, so the row reads as one calm set.
  toolbar,
}

/// Button heights. Both keep a touch target of at least 44pt.
enum OmiButtonSize {
  /// 48pt tall: page and sheet actions.
  regular,

  /// 36pt visual inside a 48pt touch target: rows, cards, empty/error states, headers.
  compact,
}

/// Explicit colours for a legacy call site whose look is not yet a variant.
///
/// Migration escape hatch only (it served the retired `AnimatedLoadingButton`). New code picks a
/// [OmiButtonVariant].
@immutable
class OmiButtonColors {
  const OmiButtonColors({required this.background, required this.foreground});

  final Color background;
  final Color foreground;
}

/// The app's text button.
///
/// ```dart
/// OmiButton(label: l10n.save, onPressed: _save)                       // primary, 48pt
/// OmiButton.secondary(label: l10n.tryAgain, onPressed: _retry, size: OmiButtonSize.compact)
/// OmiButton.destructive(label: l10n.deleteAccount, onPressed: _confirmDelete, expand: true)
/// OmiButton.tertiary(label: l10n.skip, onPressed: _skip)
/// ```
///
/// When [onPressed] returns a [Future], the button shows a spinner and ignores taps until it
/// completes — also when it throws: the error is reported through [reportOnPressedError] and
/// the button becomes tappable again. Pass [isLoading] to drive the spinner from outside.
/// A handler that must not spin for the whole future (a confirm dialog in front of the button)
/// should stay synchronous and report detached failures with [reportOnPressedError].
/// A null [onPressed] disables the button.
///
/// Labels are Title Case verbs ("Save", "Try Again", "Delete Conversation").
class OmiButton extends StatefulWidget {
  const OmiButton({
    super.key,
    required this.label,
    required this.onPressed,
    this.variant = OmiButtonVariant.primary,
    this.size = OmiButtonSize.regular,
    this.icon,
    this.leading,
    this.isLoading = false,
    this.expand = false,
    this.pill = false,
    this.colors,
    this.width,
    this.height,
    this.labelStyle,
    this.maxLines = 1,
    this.haptic,
  });

  const OmiButton.secondary({
    super.key,
    required this.label,
    required this.onPressed,
    this.size = OmiButtonSize.regular,
    this.icon,
    this.leading,
    this.isLoading = false,
    this.expand = false,
    this.pill = false,
    this.maxLines = 1,
    this.haptic,
  })  : variant = OmiButtonVariant.secondary,
        colors = null,
        width = null,
        height = null,
        labelStyle = null;

  const OmiButton.destructive({
    super.key,
    required this.label,
    required this.onPressed,
    this.size = OmiButtonSize.regular,
    this.icon,
    this.leading,
    this.isLoading = false,
    this.expand = false,
    this.pill = false,
    this.maxLines = 1,
    this.haptic,
  })  : variant = OmiButtonVariant.destructive,
        colors = null,
        width = null,
        height = null,
        labelStyle = null;

  const OmiButton.tertiary({
    super.key,
    required this.label,
    required this.onPressed,
    this.size = OmiButtonSize.regular,
    this.icon,
    this.leading,
    this.isLoading = false,
    this.expand = false,
    this.pill = false,
    this.maxLines = 1,
    this.haptic,
  })  : variant = OmiButtonVariant.tertiary,
        colors = null,
        width = null,
        height = null,
        labelStyle = null;

  /// See [OmiButtonVariant.toolbar].
  const OmiButton.toolbar({
    super.key,
    required this.label,
    required this.onPressed,
    this.size = OmiButtonSize.regular,
    this.icon,
    this.leading,
    this.isLoading = false,
    this.expand = false,
    this.pill = false,
    this.maxLines = 1,
    this.haptic,
  })  : variant = OmiButtonVariant.toolbar,
        colors = null,
        width = null,
        height = null,
        labelStyle = null;

  final String label;

  /// Tap handler. May return a [Future]; the button shows a spinner until it completes.
  final FutureOr<void> Function()? onPressed;

  final OmiButtonVariant variant;
  final OmiButtonSize size;

  /// Optional leading icon from [Icons].
  final IconData? icon;

  /// Optional leading icon widget, for glyphs that are not a Material [IconData] — for example
  /// `FaIcon(FontAwesomeIcons.comments)` so a button can use the same glyph as the tab bar. It is
  /// sized and coloured like [icon] through [IconTheme]. Takes precedence over [icon].
  final Widget? leading;

  /// Shows the spinner and ignores taps, independent of [onPressed]'s future.
  final bool isLoading;

  /// Fill the available width, up to [OmiReadableWidth.control].
  final bool expand;

  /// Use the pill radius for a compact action.
  final bool pill;

  /// Legacy colour override; see [OmiButtonColors]. Wins over [variant].
  final OmiButtonColors? colors;

  /// Legacy fixed width. Prefer [expand] or intrinsic width.
  final double? width;

  /// Legacy visual height. The touch target never shrinks below 44pt.
  final double? height;

  /// Legacy label style. Its colour is ignored; the foreground colour always wins.
  final TextStyle? labelStyle;

  /// Lines before the label ellipsizes; null wraps the full label without truncation.
  final int? maxLines;

  /// Haptic feedback played on tap. Defaults to [OmiHaptic.light] for [OmiButtonVariant.primary]
  /// and [OmiHaptic.none] for all other variants so low-emphasis actions ("Skip", "Cancel") stay quiet.
  final OmiHaptic? haptic;

  /// Reports [error] the same way a thrown [onPressed] future is reported.
  ///
  /// Use this when the handler must not return that future — a confirm dialog would
  /// otherwise spin the button until it closes — but the failure must not escape the zone.
  static void reportOnPressedError(Object error, StackTrace stack, {required String label}) {
    FlutterError.reportError(FlutterErrorDetails(
      exception: error,
      stack: stack,
      library: 'omi ui',
      context: ErrorDescription('while running OmiButton "$label" onPressed'),
    ));
  }

  @override
  State<OmiButton> createState() => _OmiButtonState();
}

class _OmiButtonState extends State<OmiButton> {
  bool _running = false;

  bool get _loading => widget.isLoading || _running;

  Future<void> _handlePressed() async {
    if (_loading) return;
    final haptic = widget.haptic ?? (widget.variant == OmiButtonVariant.primary ? OmiHaptic.light : OmiHaptic.none);
    if (haptic != OmiHaptic.none) unawaited(OmiHaptics.play(haptic));
    final FutureOr<void> result;
    try {
      result = widget.onPressed!();
    } catch (error, stack) {
      _report(error, stack);
      return;
    }
    if (result is! Future) return;
    setState(() => _running = true);
    try {
      await result;
    } catch (error, stack) {
      _report(error, stack);
    } finally {
      if (mounted) setState(() => _running = false);
    }
  }

  void _report(Object error, StackTrace stack) {
    OmiButton.reportOnPressedError(error, stack, label: widget.label);
  }

  /// The omi.me look: a pill, black and white ones raised by a gradient and a shadow. Null in today's look, for
  /// a legacy colour override, and for the variants that stay flat.
  BoxDecoration? _raised(bool fresh, bool enabled) {
    if (!fresh || !enabled || widget.colors != null) return null;
    final compact = widget.size == OmiButtonSize.compact;
    return switch (widget.variant) {
      OmiButtonVariant.primary => BoxDecoration(
          gradient: OmiFresh.primaryFill,
          borderRadius: OmiRadius.pillAll,
          boxShadow: compact ? null : OmiFresh.primaryShadow,
        ),
      OmiButtonVariant.secondary => BoxDecoration(
          gradient: OmiFresh.secondaryFill,
          borderRadius: OmiRadius.pillAll,
          border: Border.all(color: OmiFresh.hairline),
          boxShadow: compact ? null : OmiFresh.secondaryShadow,
        ),
      _ => null,
    };
  }

  ({Color background, Color foreground}) _colors(bool fresh, bool enabled) {
    final override = widget.colors;
    if (override != null) return (background: override.background, foreground: override.foreground);
    if (fresh) {
      final tertiary = widget.variant == OmiButtonVariant.tertiary;
      if (!enabled) {
        return (background: tertiary ? Colors.transparent : OmiFresh.disabledFill, foreground: OmiFresh.disabledText);
      }
      if (widget.variant == OmiButtonVariant.primary) {
        return (background: Colors.transparent, foreground: OmiPalette.fresh.onAccent);
      }
      if (widget.variant == OmiButtonVariant.secondary || tertiary) {
        return (background: Colors.transparent, foreground: OmiFresh.ink);
      }
    }
    if (!enabled) {
      return switch (widget.variant) {
        OmiButtonVariant.tertiary => (background: Colors.transparent, foreground: OmiColors.textDisabled),
        _ => (background: OmiColors.surface2, foreground: OmiColors.textDisabled),
      };
    }
    return switch (widget.variant) {
      OmiButtonVariant.primary => (background: OmiColors.accent, foreground: OmiColors.onAccent),
      OmiButtonVariant.secondary => (background: OmiColors.surface2, foreground: OmiColors.textPrimary),
      OmiButtonVariant.destructive => (background: OmiColors.dangerSurface, foreground: OmiColors.danger),
      OmiButtonVariant.tertiary => (background: Colors.transparent, foreground: OmiColors.textPrimary),
      OmiButtonVariant.toolbar => (background: OmiColors.surface1, foreground: OmiColors.textPrimary),
    };
  }

  @override
  Widget build(BuildContext context) {
    final compact = widget.size == OmiButtonSize.compact;
    final enabled = widget.onPressed != null;
    final onFreshPage = OmiFreshScope.of(context);
    final fresh = onFreshPage || OmiColors.isFresh;
    final colors = _colors(fresh, enabled);
    final raised = _raised(fresh, enabled);
    final large = onFreshPage && !compact;
    final tertiary = widget.variant == OmiButtonVariant.tertiary;
    final visualHeight = widget.height ?? (compact ? 36.0 : (large ? (tertiary ? 46.0 : 58.0) : 48.0));
    final baseStyle = compact
        ? OmiType.subhead
        : large
            ? TextStyle(fontSize: tertiary ? 16 : 17, letterSpacing: -0.1)
            : OmiType.callout;
    // A label with no family drops the surrounding face. Keep it so a themed
    // page, and the widget render harness, draw the words in that face.
    final ambient = DefaultTextStyle.of(context).style;
    final textStyle =
        (widget.labelStyle ?? baseStyle.copyWith(fontWeight: large && tertiary ? FontWeight.w500 : FontWeight.w600))
            .copyWith(
      color: colors.foreground,
      fontFamily: widget.labelStyle?.fontFamily ?? ambient.fontFamily,
      fontFamilyFallback: widget.labelStyle?.fontFamilyFallback ?? ambient.fontFamilyFallback,
    );

    // Large text: "Cancel" beside "Save" was cut to "C…". The label wraps instead, at up to twice its
    // size so that a word still fits half a small phone.
    final wraps = widget.maxLines == null || (widget.width == null && isLargeText(context));
    Widget label = Text(
      widget.label,
      style: textStyle,
      maxLines: wraps ? null : widget.maxLines,
      overflow: wraps ? TextOverflow.visible : TextOverflow.ellipsis,
      textAlign: TextAlign.center,
      textScaler: MediaQuery.textScalerOf(context).clamp(maxScaleFactor: 2),
    );
    // A fixed width ("1.5×" on the player) cannot grow with the text: the label shrinks to it.
    if (widget.width != null && widget.maxLines == 1) label = FittedBox(fit: BoxFit.scaleDown, child: label);
    if (widget.leading != null || widget.icon != null) {
      final iconSize = compact ? 16.0 : 18.0;
      label = Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          IconTheme(
            data: IconThemeData(size: iconSize, color: colors.foreground),
            child: widget.leading ?? Icon(widget.icon),
          ),
          const SizedBox(width: OmiSpacing.xs),
          Flexible(child: label),
        ],
      );
    }

    final content = Stack(
      alignment: Alignment.center,
      children: [
        // Keep the label laid out (and announced) while the spinner shows, so the button keeps
        // its width and a screen reader still hears what it does.
        Opacity(opacity: _loading ? 0 : 1, alwaysIncludeSemantics: true, child: label),
        if (_loading) OmiSpinner(size: OmiSpinnerSize.small, color: colors.foreground),
      ],
    );

    // A legacy fixed width owns its own sizing; keep the label from being squeezed by padding.
    final horizontalPadding = widget.width != null
        ? OmiSpacing.xs
        : (compact || (wraps && isLargeText(context)) ? OmiSpacing.md : OmiSpacing.xl);
    Widget button = TextButton(
      onPressed: !enabled ? null : (_loading ? () {} : _handlePressed),
      style: ButtonStyle(
        backgroundColor: WidgetStatePropertyAll(colors.background),
        foregroundColor: WidgetStatePropertyAll(colors.foreground),
        overlayColor: WidgetStatePropertyAll(colors.foreground.withValues(alpha: 0.12)),
        elevation: const WidgetStatePropertyAll(0),
        // A label that may wrap keeps space above and below its lines. One line still fits inside the
        // minimum height, so single-line buttons are unchanged.
        padding: WidgetStatePropertyAll(EdgeInsets.symmetric(
          horizontal: horizontalPadding,
          vertical: wraps ? (compact ? OmiSpacing.xs : OmiSpacing.sm) : 0,
        )),
        minimumSize: WidgetStatePropertyAll(Size(widget.width ?? visualHeight, visualHeight)),
        fixedSize: widget.width != null ? WidgetStatePropertyAll(Size(widget.width!, visualHeight)) : null,
        shape: WidgetStatePropertyAll(
          RoundedRectangleBorder(borderRadius: widget.pill || fresh ? OmiRadius.pillAll : OmiRadius.mdAll),
        ),
        // A visual under 44pt gets padded out to a 48pt target; a 48pt button needs no padding.
        tapTargetSize: visualHeight < 44 ? MaterialTapTargetSize.padded : MaterialTapTargetSize.shrinkWrap,
        textStyle: WidgetStatePropertyAll(textStyle),
        // Painted behind the label and the press highlight, at the button's visual size.
        backgroundBuilder: raised == null
            ? null
            : (context, states, child) => DecoratedBox(decoration: raised, child: child ?? const SizedBox.shrink()),
        // The shadow falls outside the button.
        splashFactory: raised == null ? null : InkRipple.splashFactory,
      ),
      clipBehavior: Clip.none,
      child: content,
    );

    if (widget.expand) {
      button = OmiReadableWidth(maxWidth: OmiReadableWidth.control, child: button);
    }
    return button;
  }
}
