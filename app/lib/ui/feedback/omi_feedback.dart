import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:omi/ui/navigation/omi_panes.dart';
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
  /// ignored whenever another route covers it.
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

  /// Confirms something the reader just did. 1.5 s; [toRead], for a message of a sentence or two that they must be
  /// able to read, stays as long as an error and has a close button.
  static void confirm(BuildContext context, String message, {bool toRead = false}) => _show(context, message,
      kind: OmiFeedbackKind.confirm,
      duration: toRead ? OmiFeedbackTiming.error : OmiFeedbackTiming.confirm,
      showClose: toRead);

  /// Tells the reader something they did not directly cause. 4 s.
  static void info(BuildContext context, String message, {String? actionLabel, VoidCallback? onAction}) {
    if (_infoOwners > 0) return;
    _show(context, message,
        kind: OmiFeedbackKind.info, duration: OmiFeedbackTiming.info, actionLabel: actionLabel, onAction: onAction);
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

  /// Reports a failure. Stays 8 s with a close button, or until [onAction] ("Try Again"). The result
  /// takes this message down early, and does nothing once it is gone or another one replaced it.
  /// [icon] replaces the red mark with a neutral glyph when nothing was lost (a refresh that failed).
  static VoidCallback error(
    BuildContext context,
    String message, {
    String? actionLabel,
    VoidCallback? onAction,
    IconData? icon,
  }) {
    final messenger = ScaffoldMessenger.maybeOf(context);
    final shown = _show(
      context,
      message,
      kind: OmiFeedbackKind.error,
      duration: OmiFeedbackTiming.error,
      actionLabel: actionLabel,
      onAction: onAction,
      showClose: true,
      icon: icon,
    );
    var gone = shown == null;
    shown?.closed.then((_) => gone = true);
    return () {
      if (gone || !identical(_latest, shown) || !messenger!.mounted) return;
      gone = true;
      // Clears rather than hides: the message can still be queued behind one that is animating out.
      messenger.clearSnackBars();
    };
  }

  /// Shows ongoing work until the next feedback replaces it (at most a minute).
  static void progress(BuildContext context, String message) =>
      _show(context, message, kind: OmiFeedbackKind.progress, duration: OmiFeedbackTiming.progress);

  /// Offers Undo for 5 s. Resolves `true` if the reader tapped Undo (after [onUndo] ran), `false`
  /// when it timed out, was swiped away or was replaced — the caller commits the delete then.
  ///
  /// There is deliberately no close button: nothing on an undo toast means "destroy this sooner".
  /// [icon] replaces the delete glyph when the deferred action is not a delete (a label, a mark).
  static Future<bool> undo(BuildContext context, String message, {required VoidCallback onUndo, IconData? icon}) async {
    final controller = _show(
      context,
      message,
      kind: OmiFeedbackKind.undo,
      duration: OmiFeedbackTiming.undo,
      actionLabel: context.l10n.undo,
      onAction: onUndo,
      icon: icon,
    );
    if (controller == null) return false;
    final messenger = ScaffoldMessenger.of(context);
    void commit() {
      if (messenger.mounted) messenger.removeCurrentSnackBar();
    }

    _commitUndo = commit;
    final reason = await controller.closed;
    if (_commitUndo == commit) _commitUndo = null;
    return reason == SnackBarClosedReason.action;
  }

  static VoidCallback? _commitUndo;

  /// Ends an [undo] offer at once as "not undone", so its caller commits. For the app leaving the
  /// screen: the held delete lives in memory and would be lost.
  static void commitUndo() => _commitUndo?.call();

  /// Hides whatever feedback is showing.
  static void hide(BuildContext context) => ScaffoldMessenger.maybeOf(context)?.hideCurrentSnackBar();

  static ScaffoldFeatureController<SnackBar, SnackBarClosedReason>? _latest;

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
    messenger.hideCurrentSnackBar();
    return _latest = messenger.showSnackBar(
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
  /// must show it themselves.
  static SnackBar buildSnackBar(
    BuildContext context,
    String message, {
    required OmiFeedbackKind kind,
    required Duration duration,
    String? actionLabel,
    VoidCallback? onAction,
    bool showClose = false,
    IconData? icon,
  }) {
    final action = actionLabel != null && onAction != null
        ? SnackBarAction(label: actionLabel, textColor: OmiColors.accent, onPressed: onAction)
        : null;
    final large = isLargeText(context);
    final side = _sideMargin(context);
    return SnackBar(
      behavior: SnackBarBehavior.floating,
      margin: EdgeInsets.fromLTRB(side, 0, side, 12 + _extraBottom(context)),
      duration: duration,
      // Flutter persists any snackbar with an action unless told otherwise; ours time out, or an
      // Undo would never commit its delete.
      persist: false,
      showCloseIcon: showClose,
      dismissDirection: DismissDirection.down,
      content: Semantics(
        liveRegion: true,
        child: Row(
          children: [
            _icon(kind, icon),
            const SizedBox(width: 12),
            Expanded(child: large ? _largeMessage(context, message, action) : Text(message)),
          ],
        ),
      ),
      action: large ? null : action,
    );
  }

  /// A page over the whole of a wide window keeps its toasts a readable width. A docked page's toast,
  /// and one raised without a page, shows in a pane, which is narrow already.
  static double _sideMargin(BuildContext context) {
    final overWindow = ModalRoute.of(context) is PageRoute && !OmiPanes.isDocked(context);
    final width = overWindow ? MediaQuery.maybeSizeOf(context)?.width ?? 0 : 0;
    return math.max(16, (width - 568) / 2);
  }

  static double _extraBottom(BuildContext context) {
    final local = context.getInheritedWidgetOfExactType<OmiFeedbackClearance>();
    if (local != null) return local.bottom;
    final clearance = bottomClearance;
    if (clearance == null) return 0;
    final navigator = Navigator.maybeOf(context, rootNavigator: true);
    if (navigator == null) return 0;
    // Home keeps its bar while another page stands beside it.
    final onRoot = (ModalRoute.isFirstOf(context) ?? false) && OmiPanes.isVisible(context);
    if (navigator.canPop() && !onRoot) return 0;
    return clearance(navigator.context);
  }

  /// At the accessibility text sizes the action beside the message left it a few letters wide, and a
  /// long message ran off the top of a small phone. The action goes under the message, the words grow
  /// to twice their size, and the message scrolls when it still needs most of the screen.
  static Widget _largeMessage(BuildContext context, String message, SnackBarAction? action) {
    final scaler = MediaQuery.textScalerOf(context).clamp(maxScaleFactor: 2);
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: math.max(120, MediaQuery.sizeOf(context).height * 0.6 - _extraBottom(context)),
          ),
          child: SingleChildScrollView(primary: false, child: Text(message, textScaler: scaler)),
        ),
        if (action != null) MediaQuery(data: MediaQuery.of(context).copyWith(textScaler: scaler), child: action),
      ],
    );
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
