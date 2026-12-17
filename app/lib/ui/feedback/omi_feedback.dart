import 'package:clock/clock.dart';
import 'package:flutter/material.dart';

import 'package:omi/ui/omi_tokens.dart';

import 'package:omi/utils/l10n_extensions.dart';

/// How long each kind of feedback stays up (docs/ux-contract.md §6).
abstract final class OmiFeedbackTiming {
  /// "Saved", "Copied": the reader just did it and only needs to see it landed.
  static const confirm = Duration(milliseconds: 1500);

  /// Something happened that the reader did not directly cause.
  static const info = Duration(seconds: 4);

  /// Deferred deletes. Providers that hold a server delete back must hold it at least this long.
  static const undo = Duration(seconds: 5);

  /// An offer the reader may take ("Update"): long enough to reach the action.
  static const offer = Duration(seconds: 6);

  /// Errors carry a close button and stay this long unless dismissed.
  static const error = Duration(seconds: 8);

  /// Ongoing work ("Exporting…"); replaced by the result, or gone after this.
  static const progress = Duration(minutes: 1);
}

enum OmiFeedbackKind { confirm, info, error, undo, progress, offer }

Color get _successIconColor => OmiColors.success;
Color get _errorIconColor => OmiColors.danger;
Color get _infoIconColor => OmiColors.textSecondary;

/// The app's one toast system: a floating, neutral snackbar with a small coloured status icon.
///
/// * One at a time: showing feedback hides whatever is up (an [undo] being replaced resolves
///   "not undone", so its caller commits).
/// * The surface stays neutral (the theme's snackbar colour); colour lives on the icon only, so
///   text keeps its contrast.
/// * Floating, clear of the root screen's bottom controls via [bottomClearance], and of a
///   pushed page's pinned bottom action via [OmiFeedbackClearance].
///
/// ```dart
/// OmiFeedback.confirm(context, l10n.memoryUpdated);
/// final undone = await OmiFeedback.undo(context, l10n.actionItemDeleted, onUndo: restore);
/// if (!undone) await provider.commitDelete(id);
/// ```
abstract final class OmiFeedback {
  /// Extra space the root screen needs above the safe area while it is the visible route: the home
  /// shell's tab bar and chat bar, the sign-in screen's buttons. Set through [claimBottomClearance];
  /// ignored whenever another route is on top.
  static double Function(BuildContext context)? bottomClearance;

  /// Sets [bottomClearance] for a root screen, from `initState`; call the release from `dispose`.
  /// The release clears only its own clearance, because the next root screen mounts before the old
  /// one is disposed (Home is replaced by sign-in when a session expires).
  static VoidCallback claimBottomClearance(double Function(BuildContext context) clearance) {
    bottomClearance = clearance;
    return () {
      if (identical(bottomClearance, clearance)) bottomClearance = null;
    };
  }

  static int _infoOwners = 0;

  /// A guided surface renders explanatory notices itself. The release is
  /// idempotent so disposing that surface always restores normal info feedback.
  static VoidCallback ownInfoFeedback() {
    _infoOwners++;
    var released = false;
    return () {
      if (released) return;
      released = true;
      _infoOwners--;
    };
  }

  /// Confirms something the reader just did. 1.5 s.
  static void confirm(BuildContext context, String message) =>
      _show(context, message, kind: OmiFeedbackKind.confirm, duration: OmiFeedbackTiming.confirm);

  /// Tells the reader something they did not directly cause. 4 s.
  static void info(BuildContext context, String message) {
    if (_infoOwners > 0) return;
    _show(context, message, kind: OmiFeedbackKind.info, duration: OmiFeedbackTiming.info);
  }

  /// Offers something the reader did not ask for but may want now (a new app version), with one
  /// action. 6 s; resolves once it is gone, `true` if the reader took the action.
  static Future<bool> offer(
    BuildContext context,
    String message, {
    required String actionLabel,
    required VoidCallback onAction,
    IconData? icon,
  }) async {
    final controller = _show(
      context,
      message,
      kind: OmiFeedbackKind.offer,
      duration: OmiFeedbackTiming.offer,
      actionLabel: actionLabel,
      onAction: onAction,
      icon: icon,
    );
    if (controller == null) return false;
    return await controller.closed == SnackBarClosedReason.action;
  }

  /// Reports a failure. Stays 8 s with a close button, or until [onAction] ("Try Again").
  static void error(BuildContext context, String message, {String? actionLabel, VoidCallback? onAction}) => _show(
        context,
        message,
        kind: OmiFeedbackKind.error,
        duration: OmiFeedbackTiming.error,
        actionLabel: actionLabel,
        onAction: onAction,
        showClose: true,
      );

  /// Shows ongoing work until the next feedback replaces it (at most a minute).
  static void progress(BuildContext context, String message) =>
      _show(context, message, kind: OmiFeedbackKind.progress, duration: OmiFeedbackTiming.progress);

  /// Offers Undo for 5 s. Resolves `true` if the reader tapped Undo (after [onUndo] ran), `false`
  /// when it timed out, was swiped away or was replaced — the caller commits the delete then.
  ///
  /// There is deliberately no close button: nothing on an undo toast means "destroy this sooner".
  /// [icon] replaces the delete glyph when the deferred action is not a delete (a label, a mark).
  ///
  /// A screen opened meanwhile can lift the toast above its own buttons ([OmiUndoAbove]); it is still
  /// this one Undo, for what is left of its 5 s.
  static Future<bool> undo(BuildContext context, String message, {required VoidCallback onUndo, IconData? icon}) async {
    final open = _OpenUndo(message: message, icon: icon, onUndo: onUndo, clearance: _extraBottom(context));
    var controller = _show(
      context,
      message,
      kind: OmiFeedbackKind.undo,
      duration: OmiFeedbackTiming.undo,
      actionLabel: context.l10n.undo,
      onAction: open.use,
      icon: icon,
    );
    if (controller == null) return false;
    _openUndo = open;
    while (true) {
      final reason = await controller!.closed;
      final lifted = open.lifted;
      if (lifted == null) {
        if (identical(_openUndo, open)) _openUndo = null;
        return reason == SnackBarClosedReason.action;
      }
      open.lifted = null;
      controller = lifted;
    }
  }

  static _OpenUndo? _openUndo;

  /// Shows an Undo that is still up again, [clearance] above the safe area; does nothing without one.
  /// It keeps its own end: callers commit by themselves soon after it (memories after 8 s).
  static void _liftUndo(BuildContext context, double clearance) {
    final open = _openUndo;
    if (open == null || open.used || (open.clearance - clearance).abs() < 1) return;
    final messenger = ScaffoldMessenger.maybeOf(context);
    if (messenger == null) return;
    open.clearance = clearance;
    messenger.removeCurrentSnackBar();
    final left = open.end.difference(clock.now());
    if (left <= Duration.zero) return;
    open.lifted = messenger.showSnackBar(
      buildSnackBar(
        context,
        open.message,
        kind: OmiFeedbackKind.undo,
        duration: left,
        actionLabel: context.l10n.undo,
        onAction: open.use,
        icon: open.icon,
        clearance: clearance,
      ),
    );
  }

  /// How far above the safe area a toast must sit to clear the widget at [context] (a page's pinned
  /// buttons), from its place on the page now. 0 before it is laid out.
  static double clearanceAbove(BuildContext context) {
    final scaffold = Scaffold.maybeOf(context)?.context;
    final page = scaffold?.findRenderObject();
    final buttons = context.findRenderObject();
    if (page is! RenderBox || buttons is! RenderBox || !page.hasSize || !buttons.hasSize) return 0;
    // Measured inside the page, so a page still sliding or zooming in gives its final place.
    final top = buttons.localToGlobal(Offset.zero, ancestor: page).dy;
    final below = page.size.height - top - MediaQuery.viewPaddingOf(scaffold!).bottom;
    return below.clamp(0, page.size.height / 2).toDouble();
  }

  /// Hides whatever feedback is showing.
  static void hide(BuildContext context) => ScaffoldMessenger.maybeOf(context)?.hideCurrentSnackBar();

  static ScaffoldFeatureController<SnackBar, SnackBarClosedReason>? _show(
    BuildContext context,
    String message, {
    required OmiFeedbackKind kind,
    required Duration duration,
    String? actionLabel,
    VoidCallback? onAction,
    bool showClose = false,
    IconData? icon,
  }) {
    final messenger = ScaffoldMessenger.maybeOf(context);
    if (messenger == null) return null;
    _openUndo = null;
    messenger.hideCurrentSnackBar();
    return messenger.showSnackBar(
      buildSnackBar(
        context,
        message,
        kind: kind,
        duration: duration,
        actionLabel: actionLabel,
        onAction: onAction,
        showClose: showClose,
        icon: icon,
      ),
    );
  }

  /// The snackbar [OmiFeedback] shows; public for tests and for [ScaffoldMessenger] owners that
  /// must show it themselves. [clearance] replaces the page's own ([OmiFeedbackClearance]).
  static SnackBar buildSnackBar(
    BuildContext context,
    String message, {
    required OmiFeedbackKind kind,
    required Duration duration,
    String? actionLabel,
    VoidCallback? onAction,
    bool showClose = false,
    IconData? icon,
    double? clearance,
  }) {
    return SnackBar(
      behavior: SnackBarBehavior.floating,
      margin: EdgeInsets.fromLTRB(16, 0, 16, 12 + (clearance ?? _extraBottom(context))),
      duration: duration,
      // Flutter persists any snackbar with an action unless told otherwise; ours time out, or an
      // Undo would never commit its delete.
      persist: false,
      showCloseIcon: showClose,
      closeIconColor: Colors.white70,
      dismissDirection: DismissDirection.down,
      content: Semantics(
        liveRegion: true,
        child: Row(
          children: [
            _icon(kind, icon),
            const SizedBox(width: 12),
            Expanded(child: Text(message)),
          ],
        ),
      ),
      action: actionLabel != null && onAction != null
          ? SnackBarAction(label: actionLabel, textColor: OmiColors.accent, onPressed: onAction)
          : null,
    );
  }

  static double _extraBottom(BuildContext context) {
    final local = context.getInheritedWidgetOfExactType<OmiFeedbackClearance>();
    if (local != null) return local.bottom;
    final clearance = bottomClearance;
    if (clearance == null) return 0;
    final navigator = Navigator.maybeOf(context, rootNavigator: true);
    if (navigator == null || navigator.canPop()) return 0;
    return clearance(navigator.context);
  }

  static Widget _icon(OmiFeedbackKind kind, IconData? icon) {
    if (icon != null) return Icon(icon, size: 20, color: _infoIconColor);
    return switch (kind) {
      OmiFeedbackKind.confirm => Icon(Icons.check_circle_rounded, size: 20, color: _successIconColor),
      OmiFeedbackKind.error => Icon(Icons.error_rounded, size: 20, color: _errorIconColor),
      OmiFeedbackKind.undo => Icon(Icons.delete_outline_rounded, size: 20, color: _infoIconColor),
      OmiFeedbackKind.info ||
      OmiFeedbackKind.offer =>
        Icon(Icons.info_outline_rounded, size: 20, color: _infoIconColor),
      OmiFeedbackKind.progress => SizedBox.square(
          dimension: 20,
          child: Padding(
            padding: const EdgeInsets.all(2),
            child: CircularProgressIndicator(strokeWidth: 2, color: _infoIconColor),
          ),
        ),
    };
  }
}

/// Lifts toasts shown from inside [child] by [bottom] points, clear of a pinned bottom action the
/// page draws over its content (the conversation page's Ask Omi bar). Takes precedence over
/// [OmiFeedback.bottomClearance] for those toasts. A sheet shown from the page is not inside it; pass
/// the page's context to [OmiFeedback] when such a toast lands on the page.
class OmiFeedbackClearance extends InheritedWidget {
  const OmiFeedbackClearance({super.key, required this.bottom, required super.child});

  /// Extra space above the safe area.
  final double bottom;

  @override
  bool updateShouldNotify(OmiFeedbackClearance oldWidget) => bottom != oldWidget.bottom;
}

/// The Undo on screen: what it takes to show it again somewhere else.
class _OpenUndo {
  _OpenUndo({required this.message, required this.icon, required VoidCallback onUndo, required this.clearance})
      : _onUndo = onUndo;

  final String message;
  final IconData? icon;
  final VoidCallback _onUndo;
  double clearance;

  /// When the toast goes, wherever it is.
  final DateTime end = clock.now().add(OmiFeedbackTiming.undo);

  /// Undo was tapped: the toast is on its way out and never shows again.
  bool used = false;

  /// The toast that took this one's place when a new screen lifted it.
  ScaffoldFeatureController<SnackBar, SnackBarClosedReason>? lifted;

  void use() {
    used = true;
    _onUndo();
  }
}

/// Around a screen's pinned buttons ([child]) when the screen can open while an Undo from the one
/// before is still showing: lifts that Undo above them, so both can be tapped. Draws nothing itself
/// and does nothing when no Undo is showing.
class OmiUndoAbove extends StatefulWidget {
  const OmiUndoAbove({super.key, required this.child});

  final Widget child;

  @override
  State<OmiUndoAbove> createState() => _OmiUndoAboveState();
}

class _OmiUndoAboveState extends State<OmiUndoAbove> {
  @override
  void initState() {
    super.initState();
    // After layout: where the buttons are is only known then.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) OmiFeedback._liftUndo(context, OmiFeedback.clearanceAbove(context));
    });
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
