import 'dart:async';
import 'dart:math' as math;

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
    final messenger = ScaffoldMessenger.maybeOf(context);
    if (messenger == null) return false;
    final open = _OpenUndo(
      messenger: messenger,
      message: message,
      actionLabel: context.l10n.undo,
      icon: icon,
      onUndo: onUndo,
      clearance: _extraBottom(context),
    );
    _openUndo = null;
    messenger.hideCurrentSnackBar();
    open.show(context, OmiFeedbackTiming.undo);
    _openUndo = open;
    final reason = await open.closed;
    if (identical(_openUndo, open)) _openUndo = null;
    open.waiting.forEach(_afterUndo);
    return reason == SnackBarClosedReason.action;
  }

  static _OpenUndo? _openUndo;

  /// Returns a call that shows [message] as an error, for a failure found after the page or sheet that
  /// caused it may be gone. It waits behind an Undo still open, never taking its place, and then sits
  /// clear of the buttons of the screen showing by then ([OmiUndoAbove]).
  static VoidCallback errorAfterUndo(BuildContext context, String message) {
    final messenger = ScaffoldMessenger.maybeOf(context);
    final own = _extraBottom(context);
    return () => _afterUndo(() {
          if (messenger == null || !messenger.mounted) return;
          messenger.showSnackBar(
            buildSnackBar(
              messenger.context,
              message,
              kind: OmiFeedbackKind.error,
              duration: OmiFeedbackTiming.error,
              showClose: true,
              clearance: _OmiUndoAboveState.showing?.clearance ?? own,
            ),
          );
        });
  }

  static void _afterUndo(VoidCallback show) {
    final open = _openUndo;
    if (open != null && open.messenger.mounted) {
      open.waiting.add(show);
    } else {
      show();
    }
  }

  /// How far above the safe area a toast must sit to clear the widget at [context] (a page's pinned
  /// buttons), from its place on the page now. 0 before it is laid out.
  static double clearanceAbove(BuildContext context) {
    final page = _pageOf(context);
    return page == null ? 0 : _heightAbove(context, page).clamp(0, page.size.height / 2).toDouble();
  }

  static RenderBox? _pageOf(BuildContext context) {
    final page = Scaffold.maybeOf(context)?.context.findRenderObject();
    return page is RenderBox && page.hasSize ? page : null;
  }

  /// From the top of the widget at [context] down to where toasts start: the safe area, or the keyboard.
  static double _heightAbove(BuildContext context, RenderBox page) {
    final box = context.findRenderObject();
    if (box is! RenderBox || !box.hasSize) return 0;
    // Measured inside the page, so a page still sliding or zooming in gives its final place.
    final top = box.localToGlobal(Offset.zero, ancestor: page).dy;
    final media = MediaQuery.of(Scaffold.of(context).context);
    return page.size.height - top - math.max(media.viewPadding.bottom, media.viewInsets.bottom);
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
    VoidCallback? onVisible,
  }) {
    return SnackBar(
      onVisible: onVisible,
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

/// The one Undo on screen, whichever toast shows it: a new screen can take the toast down and put it up
/// again above its own buttons.
class _OpenUndo {
  _OpenUndo({
    required this.messenger,
    required this.message,
    required this.actionLabel,
    required this.icon,
    required this.onUndo,
    required this.clearance,
  });

  final ScaffoldMessengerState messenger;
  final String message;
  final String actionLabel;
  final IconData? icon;
  final VoidCallback onUndo;
  double clearance;

  /// When it goes, wherever it is: callers commit by themselves soon after (memories after 8 s).
  final DateTime end = clock.now().add(OmiFeedbackTiming.undo);

  /// Toasts held until this Undo is over.
  final List<VoidCallback> waiting = [];

  /// Undo was tapped: the toast is on its way out and never shows again.
  bool _used = false;

  /// The toast finished sliding in. Until then another one may still be leaving in front of it.
  bool _visible = false;
  _OmiUndoAboveState? _liftWhenVisible;

  /// The screen that last moved it; the one it was asked for on leaves it alone.
  _OmiUndoAboveState? _placedBy;

  final _closed = Completer<SnackBarClosedReason>();
  int _shown = 0;

  Future<SnackBarClosedReason> get closed => _closed.future;

  void show(BuildContext context, Duration duration) {
    _visible = false;
    final turn = ++_shown;
    final controller = messenger.showSnackBar(
      OmiFeedback.buildSnackBar(
        context,
        message,
        kind: OmiFeedbackKind.undo,
        duration: duration,
        actionLabel: actionLabel,
        onAction: () {
          _used = true;
          onUndo();
        },
        icon: icon,
        clearance: clearance,
        onVisible: _onVisible,
      ),
    );
    controller.closed.then((reason) {
      // A toast taken down to be put up elsewhere is not an answer.
      if (turn == _shown && !_closed.isCompleted) _closed.complete(reason);
    });
  }

  void _onVisible() {
    _visible = true;
    final screen = _liftWhenVisible;
    if (screen == null) return;
    _liftWhenVisible = null;
    // Not from inside the toast's own animation.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (screen.mounted) liftAbove(screen);
    });
    WidgetsBinding.instance.scheduleFrame();
  }

  void liftAbove(_OmiUndoAboveState screen) {
    if (_used || _closed.isCompleted || !messenger.mounted) return;
    if (!identical(ScaffoldMessenger.maybeOf(screen.context), messenger)) return;
    if (!_visible) {
      _liftWhenVisible = screen;
      return;
    }
    _placedBy = screen;
    final place = screen.clearance;
    if ((place - clearance).abs() < 1) return;
    clearance = place;
    final left = end.difference(clock.now());
    if (left <= Duration.zero) {
      messenger.removeCurrentSnackBar();
      return;
    }
    _shown++;
    messenger.removeCurrentSnackBar();
    show(screen.context, left);
  }
}

/// Around a screen's pinned buttons ([child]) when the screen can open while an Undo from the one
/// before is still showing: moves that Undo clear of them, so both can be tapped. Draws nothing itself
/// and does nothing when no Undo is showing.
///
/// [card], when given, is the bottom card the buttons belong to: with room over it the Undo sits above
/// the whole card and covers nothing; otherwise just above the buttons.
class OmiUndoAbove extends StatefulWidget {
  const OmiUndoAbove({super.key, required this.child, this.card});

  final Widget child;
  final BuildContext? card;

  /// Where a toast clears the buttons of the screen showing now, 0 when it wraps none: for a sheet about
  /// to open over that screen ([OmiFeedbackClearance]). Right above the buttons, never the card: the
  /// sheet's keyboard may still be up when the toast comes.
  static double get clearanceNow {
    final screen = _OmiUndoAboveState.showing;
    return screen == null ? 0 : OmiFeedback.clearanceAbove(screen.context);
  }

  @override
  State<OmiUndoAbove> createState() => _OmiUndoAboveState();
}

class _OmiUndoAboveState extends State<OmiUndoAbove> with WidgetsBindingObserver {
  static final List<_OmiUndoAboveState> _mounted = [];

  /// The one on the page the reader sees, if any.
  static _OmiUndoAboveState? get showing {
    for (final state in _mounted.reversed) {
      if (ModalRoute.isCurrentOf(state.context) ?? true) return state;
    }
    return null;
  }

  @override
  void initState() {
    super.initState();
    _mounted.add(this);
    WidgetsBinding.instance.addObserver(this);
    _liftAfterLayout();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _keyboardUp ??= View.of(context).viewInsets.bottom > 0;
  }

  /// Null until the first build.
  bool? _keyboardUp;

  /// The keyboard raises toasts by its own height: one resting above the whole card would leave the top
  /// of the screen, so it comes down to the buttons before that happens, and goes back after.
  @override
  void didChangeMetrics() {
    if (!mounted || _keyboardUp == null) return;
    final up = View.of(context).viewInsets.bottom > 0;
    if (up == _keyboardUp) return;
    _keyboardUp = up;
    if (!identical(OmiFeedback._openUndo?._placedBy, this)) return;
    if (up) {
      OmiFeedback._openUndo?.liftAbove(this);
    } else {
      _liftAfterLayout();
    }
  }

  /// Where the buttons are is only known once they are laid out.
  void _liftAfterLayout() => WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) OmiFeedback._openUndo?.liftAbove(this);
      });

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _mounted.remove(this);
    super.dispose();
  }

  /// A toast's own height with its margin, at the reader's text size, and a little air.
  static const double _toastRoom = 84;

  double get clearance {
    final card = widget.card;
    final page = OmiFeedback._pageOf(context);
    if (page == null) return 0;
    if (card != null && card.mounted && _keyboardUp != true) {
      final above = OmiFeedback._heightAbove(card, page);
      final box = card.findRenderObject()! as RenderBox;
      final room = box.localToGlobal(Offset.zero, ancestor: page).dy - MediaQuery.paddingOf(card).top;
      final scale = math.max(1, MediaQuery.textScalerOf(card).scale(14) / 14);
      if (above > 0 && room >= _toastRoom * scale) return above;
    }
    return OmiFeedback.clearanceAbove(context);
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
