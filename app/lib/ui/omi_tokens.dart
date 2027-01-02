import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:omi/gen/fonts.gen.dart';

/// Omi colour tokens resolve to the selected light or dark appearance.
///
/// Surfaces step up from the page: surface0 is the page, surface1 holds cards and sheets,
/// surface2 holds controls on cards, and surface3 is the selected or pressed fill. The dark
/// palette retains the original iOS dark greys exactly. The light palette uses the iOS grouped
/// background (#F2F2F7), white cards, and neutral light greys.
///
/// Accents and primary actions are neutral: white on black in dark mode, black on white in light mode.
/// Omi is monochrome, and colour only ever means state (David, 2026-12-01). Status colours use the
/// corresponding iOS light and dark system variants, and each has one meaning:
///
/// - [OmiPalette.danger]: failed, destructive, or data lost. The only red. Never a recording mark.
/// - [OmiPalette.warning]: the person must act, or something will be lost. Rare by design.
/// - [OmiPalette.success]: a confirmation the person just caused (saved, connected, learned).
/// - [OmiPalette.live]: the recording or live mark. It is the accent, never red.
/// - [OmiPalette.highlight]: the current search match.
///
/// Rules:
/// - If the data is safe and there is nothing to do (pending, waiting, slow, retrying, offline but
///   buffered), use no status colour: neutral text with a neutral glyph or spinner.
/// - Colour the glyph, dot or outline, not the sentence. A failure line may use [OmiPalette.danger].
/// - Tags ("Beta") and meters (battery, goals, signal) are neutral until critical.
/// - Categories (folders, avatars, permission kinds, syntax) take [OmiColors.categorical], never a
///   status colour.
/// - No hard-coded colours in app/lib outside this file; `test/unit/color_token_guard_test.dart`
///   holds the allow-list.
///
/// `AppStyles` and `ResponsiveHelper` predate these tokens. Do not add new uses of them.
///
/// Resolved values for one appearance. The dark values are the original Omi tokens.
@immutable
class OmiPalette {
  const OmiPalette(
      {required this.surface0,
      required this.surface1,
      required this.surface2,
      required this.surface3,
      required this.chipSurface,
      required this.messageSurface,
      required this.categorySurface,
      required this.conversationCard,
      required this.sourceBadgeSurface,
      required this.border,
      required this.textPrimary,
      required this.textSecondary,
      required this.textTertiary,
      required this.textDisabled,
      required this.accent,
      required this.onAccent,
      required this.success,
      required this.successSurface,
      required this.warning,
      required this.danger,
      required this.dangerSurface,
      required this.live,
      required this.highlight});

  final Color surface0;
  final Color surface1;
  final Color surface2;
  final Color surface3;

  /// Controls on the page, which need a stronger light fill than [surface2].
  final Color chipSurface;
  final Color messageSurface;
  final Color categorySurface;
  final Color conversationCard;
  final Color sourceBadgeSurface;
  final Color border;
  final Color textPrimary;
  final Color textSecondary;
  final Color textTertiary;
  final Color textDisabled;
  final Color accent;
  final Color onAccent;
  final Color success;
  final Color successSurface;
  final Color warning;
  final Color danger;
  final Color dangerSurface;

  /// The recording or live mark: the accent, so a recording never reads as an error.
  final Color live;

  /// Background of the current search match, as in iOS Find.
  final Color highlight;

  static const dark = OmiPalette(
    surface0: Color(0xFF000000),
    surface1: Color(0xFF1C1C1E),
    surface2: Color(0xFF2C2C2E),
    surface3: Color(0xFF3A3A3C),
    chipSurface: Color(0xFF2C2C2E),
    messageSurface: Color(0xFF1C1C1E),
    categorySurface: Color(0xFF35343B),
    conversationCard: Color(0xFF1F1F25),
    sourceBadgeSurface: Color(0xFF2A2A31),
    border: Color(0xFF3C3C43),
    textPrimary: Color(0xFFFFFFFF),
    textSecondary: Color(0xFFAEAEB2),
    textTertiary: Color(0xFF8E8E93),
    textDisabled: Color(0xFF636366),
    accent: Color(0xFFFFFFFF),
    onAccent: Color(0xFF000000),
    success: Color(0xFF30D158),
    successSurface: Color(0x2630D158),
    warning: Color(0xFFFF9F0A),
    danger: Color(0xFFFF453A),
    dangerSurface: Color(0x26FF453A),
    live: Color(0xFFFFFFFF),
    highlight: Color(0x4DFFD60A),
  );

  static const light = OmiPalette(
    surface0: Color(0xFFF2F2F7),
    surface1: Color(0xFFFFFFFF),
    surface2: Color(0xFFE5E5EA),
    surface3: Color(0xFFD1D1D6),
    chipSurface: Color(0xFFE5E5EA),
    messageSurface: Color(0xFFE5E5EA),
    categorySurface: Color(0xFFF2F2F7),
    conversationCard: Color(0xFFFFFFFF),
    sourceBadgeSurface: Color(0xFFE5E5EA),
    border: Color(0xFFC6C6C8),
    textPrimary: Color(0xFF000000),
    textSecondary: Color(0x993C3C43),
    textTertiary: Color(0xFF636366),
    textDisabled: Color(0xFFAEAEB2),
    accent: Color(0xFF000000),
    onAccent: Color(0xFFFFFFFF),
    success: Color(0xFF34C759),
    successSurface: Color(0x2634C759),
    warning: Color(0xFFFF9500),
    danger: Color(0xFFFF3B30),
    dangerSurface: Color(0x26FF3B30),
    live: Color(0xFF000000),
    highlight: Color(0x61FFD60A),
  );

  /// The light palette of the omi.me look (`fresh_look`): the same roles on a cooler, greener page,
  /// with softer hairlines. White cards, black actions and every status colour stay as in [light].
  static const fresh = OmiPalette(
    surface0: Color(0xFFF6F8F7),
    surface1: Color(0xFFFFFFFF),
    surface2: Color(0xFFEBEEED),
    surface3: Color(0xFFD9DDDC),
    chipSurface: Color(0xFFE9ECEB),
    messageSurface: Color(0xFFE9ECEB),
    categorySurface: Color(0xFFF0F3F2),
    conversationCard: Color(0xFFFFFFFF),
    sourceBadgeSurface: Color(0xFFE9ECEB),
    border: Color(0xFFD3D7D6),
    textPrimary: Color(0xFF0E0E0E),
    textSecondary: Color(0xFF6E7176),
    textTertiary: Color(0xFF6E7176),
    textDisabled: Color(0xFFA9ADB2),
    accent: Color(0xFF0E0E0E),
    onAccent: Color(0xFFFFFFFF),
    success: Color(0xFF34C759),
    successSurface: Color(0x2634C759),
    warning: Color(0xFFFF9500),
    danger: Color(0xFFFF3B30),
    dangerSurface: Color(0x26FF3B30),
    live: Color(0xFF0E0E0E),
    highlight: Color(0x61FFD60A),
  );
}

/// Colors for the resolved appearance. Read during build, after the root updates [active].
abstract final class OmiColors {
  static OmiPalette active = OmiPalette.light;

  /// [fresh] is the omi.me look (`fresh_look`); it is a light look, so dark mode is the same with it.
  static OmiPalette forBrightness(Brightness brightness, {bool fresh = false}) => brightness == Brightness.dark
      ? OmiPalette.dark
      : fresh
          ? OmiPalette.fresh
          : OmiPalette.light;

  /// Either light palette. Ask this, not which palette is [active].
  static bool get isLight => !identical(active, OmiPalette.dark);

  /// The omi.me look is on: raised pill buttons ([OmiButton]) and the colour wash behind Home.
  static bool get isFresh => identical(active, OmiPalette.fresh);

  /// The outline of a card on the page. The omi.me look has none: its white cards stand on the page alone.
  static BoxBorder? get cardOutline => isFresh ? null : Border.all(color: border);

  static Color get surface0 => active.surface0;
  static Color get surface1 => active.surface1;
  static Color get surface2 => active.surface2;
  static Color get surface3 => active.surface3;
  static Color get chipSurface => active.chipSurface;
  static Color get messageSurface => active.messageSurface;
  static Color get categorySurface => active.categorySurface;
  static Color get conversationCard => active.conversationCard;
  static Color get sourceBadgeSurface => active.sourceBadgeSurface;
  static Color get border => active.border;
  static Color get textPrimary => active.textPrimary;
  static Color get textSecondary => active.textSecondary;
  static Color get textTertiary => active.textTertiary;
  static Color get textDisabled => active.textDisabled;
  static Color get accent => active.accent;
  static Color get onAccent => active.onAccent;
  static Color get success => active.success;
  static Color get successSurface => active.successSurface;
  static Color get warning => active.warning;
  static Color get danger => active.danger;
  static Color get dangerSurface => active.dangerSurface;
  static Color get live => active.live;
  static Color get highlight => active.highlight;

  /// Colours for categories: folders, avatars, permission kinds, syntax. They leave out red, orange,
  /// yellow and green so a category never reads as a status, and anything off-brand
  /// (INV-UI-1). The same in both appearances: blue, teal, mint, brown, grey.
  static const List<Color> categorical = [
    Color(0xFF007AFF), // blue
    Color(0xFF30B0C7), // teal
    Color(0xFF00C7BE), // mint
    Color(0xFFA2845E), // brown
    Color(0xFF8E8E93), // grey
  ];
}

/// The omi.me look: headlines in Electrolize, text in Geist, blue for the reader's own choice and for
/// progress. First run is drawn with it in every appearance, always light; the rest of the app takes
/// its palette ([OmiPalette.fresh]) and its buttons when `fresh_look` is on.
abstract final class OmiFresh {
  static const Color page = Color(0xFFF6F8F7);
  static const Color card = Color(0xF0FFFFFF);
  static const Color ink = Color(0xFF0E0E0E);
  static const Color muted = Color(0xFF6E7176);
  static const Color faint = Color(0xFFA9ADB2);
  static const Color blue = Color(0xFF3A59D8);
  static const Color blueWash = Color(0x1A3A59D8);
  static const Color blueHalo = Color(0x243A59D8);
  static const Color hairline = Color(0x170E0E0E);
  static const Color track = Color(0x1A0E0E0E);
  static const Color tile = Color(0xFFF0F3F2);
  static const Color danger = Color(0xFFD93A32);

  /// The night behind the sign-in photograph.
  static const Color night = Color(0xFF06080C);
  static const Color onNight = Color(0xFFFFFFFF);
  static const Color nightGlass = Color(0xD126272B);
  static const Color nightEdge = Color(0x38FFFFFF);

  static const Color _shade = Color(0xFF0A0E1E);

  /// Android's status and navigation bars take the page's colour; iOS reads only the icon brightness.
  static const SystemUiOverlayStyle systemBars = SystemUiOverlayStyle(
    statusBarColor: Colors.transparent,
    statusBarIconBrightness: Brightness.dark,
    statusBarBrightness: Brightness.light,
    systemNavigationBarColor: page,
    systemNavigationBarIconBrightness: Brightness.dark,
  );

  /// Raised black, lit from above.
  static const LinearGradient primaryFill = LinearGradient(
    begin: Alignment.topCenter,
    end: Alignment.bottomCenter,
    colors: [Color(0xFF2A2B2D), Color(0xFF121213), Color(0xFF0B0B0C)],
    stops: [0, 0.46, 1],
  );
  static const LinearGradient secondaryFill = LinearGradient(
    begin: Alignment.topCenter,
    end: Alignment.bottomCenter,
    colors: [Color(0xFFFFFFFF), Color(0xFFFBFCFC)],
  );

  /// Opaque: a button pinned over a scrolling page must not show the page through it.
  static const Color disabledFill = Color(0xFFE8EAE9);
  static const Color disabledText = Color(0x700E0E0E);

  static List<BoxShadow> get primaryShadow => [
        BoxShadow(color: _shade.withValues(alpha: 0.34), blurRadius: 20, spreadRadius: -8, offset: const Offset(0, 12)),
        BoxShadow(color: _shade.withValues(alpha: 0.14), blurRadius: 5, offset: const Offset(0, 2)),
      ];
  static List<BoxShadow> get secondaryShadow => [
        BoxShadow(color: _shade.withValues(alpha: 0.16), blurRadius: 16, spreadRadius: -8, offset: const Offset(0, 8)),
        BoxShadow(color: _shade.withValues(alpha: 0.05), blurRadius: 2, offset: const Offset(0, 1)),
      ];
  static List<BoxShadow> get cardShadow => [
        BoxShadow(
            color: _shade.withValues(alpha: 0.14), blurRadius: 28, spreadRadius: -14, offset: const Offset(0, 16)),
        BoxShadow(color: _shade.withValues(alpha: 0.03), blurRadius: 2, offset: const Offset(0, 1)),
      ];
  static List<BoxShadow> get selectedShadow =>
      [BoxShadow(color: blue.withValues(alpha: 0.24), blurRadius: 24, spreadRadius: -10, offset: const Offset(0, 14))];

  static const String text = FontFamily.geist;
  static const String display = FontFamily.electrolize;

  /// Languages every letter of which Electrolize has; the rest set headlines in Geist, so a word is
  /// never half in one face and half in another.
  static const Set<String> _displayLanguages = {
    'en',
    'es',
    'fr',
    'de',
    'it',
    'pt',
    'nl',
    'da',
    'no',
    'nb',
    'sv',
    'fi',
    'id',
    'ms',
    'ca',
    'tl',
    'fil'
  };

  static String displayFamily(BuildContext context) =>
      _displayLanguages.contains(Localizations.localeOf(context).languageCode) ? display : text;

  static const TextStyle body = TextStyle(fontFamily: text, fontSize: 16, height: 1.5, color: muted);

  /// A row's title and the line under it.
  static const TextStyle rowTitle = TextStyle(
      fontFamily: text, fontSize: 16.5, height: 1.33, letterSpacing: -0.15, fontWeight: FontWeight.w600, color: ink);
  static const TextStyle rowDetail = TextStyle(fontFamily: text, fontSize: 14, height: 1.36, color: muted);

  /// Words heard or said, and what is typed into a field.
  static const TextStyle speech = TextStyle(
      fontFamily: text, fontSize: 18.5, height: 1.46, letterSpacing: -0.15, fontWeight: FontWeight.w500, color: ink);
  static const TextStyle small = TextStyle(fontFamily: text, fontSize: 13, height: 1.4, color: muted);
  static const TextStyle label =
      TextStyle(fontFamily: text, fontSize: 13, height: 1.2, fontWeight: FontWeight.w600, color: ink);

  /// Brand marks on "How did you find us?".
  static const Color youtube = Color(0xFFFF0000);
  static const Color instagram = Color(0xFFD6337C);
  static const Color reddit = Color(0xFFFF4500);
  static const Color linkedIn = Color(0xFF0A66C2);
  static const Color appStore = Color(0xFF0D84FF);
  static const Color google = Color(0xFF4285F4);
}

/// Omi's type ramp, modelled on iOS text styles so that sizes land where the app's text already
/// sat (16 is `callout`, 17 is `body`, 20 is `title3`).
///
/// Every style carries [OmiColors.textPrimary]; override with `copyWith(color: ...)`.
abstract final class OmiType {
  /// 11 — badges, timestamps in dense rows.
  static TextStyle get caption => TextStyle(fontSize: 11, fontWeight: FontWeight.w400, color: OmiColors.textPrimary);

  /// 13 — secondary lines under a row title, footers, hints.
  static TextStyle get footnote => TextStyle(fontSize: 13, fontWeight: FontWeight.w400, color: OmiColors.textPrimary);

  /// 15 — descriptions, compact button labels, search text.
  static TextStyle get subhead => TextStyle(fontSize: 15, fontWeight: FontWeight.w400, color: OmiColors.textPrimary);

  /// 16 — button labels, snack bars, dense body copy.
  static TextStyle get callout => TextStyle(fontSize: 16, fontWeight: FontWeight.w400, color: OmiColors.textPrimary);

  /// 17 — row titles and reading text.
  static TextStyle get body => TextStyle(fontSize: 17, fontWeight: FontWeight.w400, color: OmiColors.textPrimary);

  /// 17 semibold — app bar titles, sheet titles, emphasised row titles.
  static TextStyle get headline => TextStyle(fontSize: 17, fontWeight: FontWeight.w600, color: OmiColors.textPrimary);

  /// 20 semibold — section headers.
  static TextStyle get title3 => TextStyle(fontSize: 20, fontWeight: FontWeight.w600, color: OmiColors.textPrimary);

  /// 24 semibold — in-body page headings (tab roots).
  static TextStyle get title2 => TextStyle(fontSize: 24, fontWeight: FontWeight.w600, color: OmiColors.textPrimary);

  /// 28 bold — hero headings (onboarding, empty hero).
  static TextStyle get title1 => TextStyle(fontSize: 28, fontWeight: FontWeight.w700, color: OmiColors.textPrimary);

  /// 34 bold — the largest display text; one per screen at most.
  static TextStyle get largeTitle => TextStyle(fontSize: 34, fontWeight: FontWeight.w700, color: OmiColors.textPrimary);
}

/// Corner radii. Pick by the size of the thing being rounded, not by taste.
abstract final class OmiRadius {
  /// 8 — chips, tags, small inline fills.
  static const double sm = 8;

  /// 12 — buttons, text fields, list cards, snack bars.
  static const double md = 12;

  /// 16 — grouped settings cards, dialogs, large cards.
  static const double lg = 16;

  /// 24 — bottom sheet top corners, search fields.
  static const double xl = 24;

  /// Fully rounded ends (capsules, avatars).
  static const double pill = 999;

  static const BorderRadius smAll = BorderRadius.all(Radius.circular(sm));
  static const BorderRadius mdAll = BorderRadius.all(Radius.circular(md));
  static const BorderRadius lgAll = BorderRadius.all(Radius.circular(lg));
  static const BorderRadius xlAll = BorderRadius.all(Radius.circular(xl));
  static const BorderRadius pillAll = BorderRadius.all(Radius.circular(pill));

  /// Top corners of a bottom sheet.
  static const BorderRadius sheetTop = BorderRadius.vertical(top: Radius.circular(xl));
}

/// The accessibility text sizes, where a row of text and controls no longer fits side by side.
bool isLargeText(BuildContext context) => MediaQuery.textScalerOf(context).scale(1) >= 1.6;

/// Spacing steps. Page gutters are [md] (16) or [lg] (20); stack gaps come from this list.
abstract final class OmiSpacing {
  static const double xxs = 4;
  static const double xs = 8;
  static const double sm = 12;
  static const double md = 16;
  static const double lg = 20;
  static const double xl = 24;
  static const double xxl = 32;
}

/// Animation durations and curves that honour the system's Reduce Motion setting.
///
/// Read durations through [OmiMotion.of] so that `MediaQuery.disableAnimations` (iOS Reduce
/// Motion, Android "Remove animations") turns them into [Duration.zero]:
///
/// ```dart
/// AnimatedOpacity(duration: OmiMotion.of(context).standard, curve: OmiMotion.standardCurve, ...)
/// ```
class OmiMotion {
  const OmiMotion._({required this.quick, required this.standard, required this.emphasized});

  /// Small state changes: a checkmark, a fade of a label, a pressed state.
  final Duration quick;

  /// Most transitions: expanding a row, swapping content, showing a banner.
  final Duration standard;

  /// Large movements that need to be followed by the eye: a panel sliding in.
  final Duration emphasized;

  static const Duration quickDuration = Duration(milliseconds: 150);
  static const Duration standardDuration = Duration(milliseconds: 250);
  static const Duration emphasizedDuration = Duration(milliseconds: 400);

  static const Curve standardCurve = Curves.easeInOut;
  static const Curve emphasizedCurve = Curves.easeOutCubic;

  static const OmiMotion _full =
      OmiMotion._(quick: quickDuration, standard: standardDuration, emphasized: emphasizedDuration);
  static const OmiMotion _reduced =
      OmiMotion._(quick: Duration.zero, standard: Duration.zero, emphasized: Duration.zero);

  /// The durations for this context: all [Duration.zero] when the user asked the system to remove
  /// animations.
  static OmiMotion of(BuildContext context) {
    final reduce = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    return reduce ? _reduced : _full;
  }
}

/// Semantic haptic styles backed by [OmiHaptics].
enum OmiHaptic {
  /// Silent (explicitly suppress a default haptic).
  none,

  /// Moving between places: a tab, a segment, a picker value.
  selection,

  /// Gentle, rounded pulse for soft acknowledgements.
  soft,

  /// Subtle crisp tap: primary buttons, flipping a custom toggle.
  light,

  /// Sharp mechanical detent: choice chips, preference rows, mode cards.
  rigid,

  /// Firm confirmation: onboarding forward CTAs, starting or stopping a recording.
  medium,

  /// Strong physical impact for weighty moments.
  heavy,

  /// Native double-tap confirmation (saved, permission granted, connected, first memory).
  success,

  /// Native two-beat warning cue.
  warning,

  /// Native triple-tap failure/refusal cue.
  error,

  /// 3-beat rising tactile crescendo for onboarding complete and major wins.
  celebration,
}

/// The haptic vocabulary. Use these instead of calling [HapticFeedback] directly so each kind of
/// moment always feels the same.
///
/// Backed by native iOS (`UINotificationFeedbackGenerator`, `UIImpactFeedbackGenerator`,
/// `CoreHaptics`) and Android (`VibrationEffect`) over `com.omi/haptics`, with graceful fallback
/// to Flutter's [HapticFeedback] when the native plugin is absent (tests, desktop, web).
abstract final class OmiHaptics {
  @visibleForTesting
  static const MethodChannel channel = MethodChannel('com.omi/haptics');

  /// Plays [haptic], or does nothing for [OmiHaptic.none].
  static Future<void> play(OmiHaptic haptic) => switch (haptic) {
        OmiHaptic.none => Future<void>.value(),
        OmiHaptic.selection => selection(),
        OmiHaptic.soft => soft(),
        OmiHaptic.light => light(),
        OmiHaptic.rigid => rigid(),
        OmiHaptic.medium => medium(),
        OmiHaptic.heavy => heavy(),
        OmiHaptic.success => success(),
        OmiHaptic.warning => warning(),
        OmiHaptic.error => error(),
        OmiHaptic.celebration => celebration(),
      };

  static Future<void> _invoke(String method, Future<void> Function() fallback) async {
    try {
      await channel.invokeMethod<void>(method);
    } on MissingPluginException {
      await fallback();
    } on PlatformException {
      await fallback();
    }
  }

  /// Moving between places: a tab, a segment, a picker value.
  static Future<void> selection() => _invoke('selection', HapticFeedback.selectionClick);

  /// Gentle, rounded pulse for soft acknowledgements.
  static Future<void> soft() => _invoke('soft', HapticFeedback.lightImpact);

  /// Subtle crisp tap: primary buttons, flipping a custom toggle. (Platform switches give their own feedback.)
  static Future<void> light() => _invoke('light', HapticFeedback.lightImpact);

  /// Sharp mechanical detent: choice chips, preference rows, mode cards.
  static Future<void> rigid() => _invoke('rigid', HapticFeedback.lightImpact);

  /// Starting or stopping a recording, finishing a long action, or committing a forward onboarding step.
  static Future<void> medium() => _invoke('medium', HapticFeedback.mediumImpact);

  /// Strong physical impact.
  static Future<void> heavy() => _invoke('heavy', HapticFeedback.heavyImpact);

  /// An action completed and the user should notice (saved, sent, permission granted, connected).
  static Future<void> success() => _invoke('success', HapticFeedback.mediumImpact);

  /// A recoverable caution state.
  static Future<void> warning() => _invoke('warning', HapticFeedback.mediumImpact);

  /// An action failed or was refused.
  static Future<void> error() => _invoke('error', HapticFeedback.heavyImpact);

  /// A rising 3-beat tactile crescendo for grand-finale completions (e.g., finishing onboarding).
  static Future<void> celebration() => _invoke('celebration', HapticFeedback.heavyImpact);
}
