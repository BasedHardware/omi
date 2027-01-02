import 'dart:ui' show ImageFilter;

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/providers/message_provider.dart';

import 'package:omi/pages/chat/page.dart';
import 'package:omi/ui/navigation/omi_edge_swipe.dart';
import 'package:omi/ui/ui.dart';

/// How long the chat sheet takes to rise; it falls a little faster.
const Duration kChatSheetRiseDuration = Duration(milliseconds: 420);
const Duration kChatSheetFallDuration = Duration(milliseconds: 280);

/// Opens chat the way every entry point does (docs/ux-contract.md D1): the page underneath blurs
/// and dims while the chat sheet rises from the bottom edge. The sheet carries an OmiCloseButton,
/// closes on a swipe down on its header, and system back closes it.
///
/// With room for two panes the same chat docks beside the page it was opened from: nothing is
/// blurred or dimmed, and it closes on its X, a swipe from its edge, or system back.
Future<T?> openChatSheet<T>(BuildContext context, ChatPage page) {
  final sessionId = page.initialChatContext?.conversationSessionId;
  return OmiPanes.push<T>(context, ChatSheetRoute<T>(builder: (context) {
    if (sessionId == null) return page;
    // Install before the first frame so even the sheet entrance cannot paint Home.
    return ChangeNotifierProvider<MessageProvider>(
      create: (context) => context.read<MessageProvider>().forConversation(sessionId),
      child: page,
    );
  }));
}

/// The chat sheet's route: not opaque, so the page underneath stays painted behind the blur.
class ChatSheetRoute<T> extends PageRoute<T> with OmiEdgeSwipeRoute<T>, OmiPaneRoute<T> {
  ChatSheetRoute({required this.builder, super.settings}) : super(fullscreenDialog: true);

  final WidgetBuilder builder;
  NavigatorState? _gestureNavigator;
  bool _dragging = false;
  bool _reduceMotion = false;
  double _extent = 1;

  @override
  bool get floats => true;

  @override
  bool get isChat => true;

  @override
  bool get sideRail => true;

  /// Two chat composers never stand side by side.
  @override
  Object get paneGroup => 'chat';

  @override
  bool get barrierDismissible => false;

  @override
  Color? get barrierColor => null;

  @override
  String? get barrierLabel => null;

  @override
  bool get maintainState => true;

  @override
  Duration get transitionDuration => kChatSheetRiseDuration;

  @override
  Duration get reverseTransitionDuration => kChatSheetFallDuration;

  @override
  Widget buildPage(BuildContext context, Animation<double> animation, Animation<double> secondaryAnimation) {
    return wrapEdgeSwipe(context, builder(context));
  }

  @override
  Widget buildTransitions(
    BuildContext context,
    Animation<double> animation,
    Animation<double> secondaryAnimation,
    Widget child,
  ) =>
      buildPaneTransitions(context, animation, secondaryAnimation, child, _rise);

  Widget _rise(
    BuildContext context,
    Animation<double> animation,
    Animation<double> secondaryAnimation,
    Widget child,
  ) {
    if ((MediaQuery.maybeDisableAnimationsOf(context) ?? false) && !edgeSwipeInProgress) {
      return child;
    }
    return ChatSheetTransition(
      animation: animation,
      linearMotion: _gestureNavigator != null || edgeSwipeInProgress,
      horizontalMotion: edgeSwipeInProgress,
      docked: docked,
      child: child,
    );
  }

  bool startDismissDrag({required double extent, required bool reduceMotion}) {
    if (!isCurrent ||
        isFirst ||
        docked ||
        willHandlePopInternally ||
        popDisposition != RoutePopDisposition.pop ||
        _gestureNavigator != null ||
        edgeSwipeInProgress ||
        controller?.status != AnimationStatus.completed ||
        extent <= 0) {
      return false;
    }
    _extent = extent;
    _reduceMotion = reduceMotion;
    _dragging = true;
    _gestureNavigator = navigator!..didStartUserGesture();
    return true;
  }

  void updateDismissDrag(double delta) {
    if (!_dragging) return;
    controller!.value = (controller!.value - delta / _extent).clamp(0.0, 1.0);
  }

  void finishDismissDrag(double velocity, {bool cancelled = false}) {
    if (!_dragging) return;
    _dragging = false;
    final progress = controller!;
    final distance = (1 - progress.value) * _extent;
    final dismiss = isCurrent
        ? !cancelled &&
            !willHandlePopInternally &&
            popDisposition == RoutePopDisposition.pop &&
            ((distance >= _extent * .22 && velocity > -700) || (distance >= 32 && velocity >= 900))
        : !isActive;
    final travel = dismiss ? progress.value : 1 - progress.value;
    final duration = _reduceMotion ? Duration.zero : Duration(milliseconds: (180 + 140 * travel).round());
    if (dismiss && isCurrent) navigator!.pop();
    final settling = dismiss
        ? progress.animateBack(0, duration: duration, curve: Curves.easeOutCubic)
        : progress.animateTo(1, duration: duration, curve: Curves.easeOutCubic);
    settling.whenCompleteOrCancel(_finishGesture);
  }

  void _finishGesture() {
    final owner = _gestureNavigator;
    _gestureNavigator = null;
    if (owner?.mounted ?? false) owner!.didStopUserGesture();
  }

  @override
  void dispose() {
    _dragging = false;
    final owner = _gestureNavigator;
    _gestureNavigator = null;
    if (owner != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (owner.mounted) owner.didStopUserGesture();
      });
    }
    disposeEdgeSwipe();
    super.dispose();
  }
}

/// The rise itself, separate from the route so tests and the visual audit can pump one frame of it.
class ChatSheetTransition extends StatelessWidget {
  const ChatSheetTransition({
    super.key,
    required this.animation,
    required this.child,
    this.linearMotion = false,
    this.horizontalMotion = false,
    this.docked = false,
  });

  final Animation<double> animation;
  final Widget child;
  final bool linearMotion;

  final bool horizontalMotion;

  /// Beside a page instead of over it: arrives from the side like any other step, and leaves the
  /// page beside it sharp.
  final bool docked;

  @override
  Widget build(BuildContext context) {
    // A soft landing: fast out of the bottom edge, settling without a bounce.
    final Animation<double> rise = linearMotion
        ? animation
        : CurvedAnimation(parent: animation, curve: Curves.easeOutQuart, reverseCurve: Curves.easeInCubic);
    final Animation<double> backdrop = linearMotion
        ? animation
        : CurvedAnimation(parent: animation, curve: Curves.easeOut, reverseCurve: Curves.easeIn);
    if (docked) {
      return SlideTransition(
        textDirection: Directionality.of(context),
        position: Tween<Offset>(begin: const Offset(1, 0), end: Offset.zero).animate(rise),
        child: child,
      );
    }
    return Stack(
      fit: StackFit.expand,
      children: [
        // The page underneath goes soft and dim; it stays visible through the empty sheet.
        IgnorePointer(
          child: AnimatedBuilder(
            animation: backdrop,
            builder: (context, _) {
              final t = backdrop.value;
              return BackdropFilter(
                filter: ImageFilter.blur(sigmaX: 18 * t, sigmaY: 18 * t),
                child: ColoredBox(color: OmiColors.surface0.withValues(alpha: 0.55 * t)),
              );
            },
          ),
        ),
        SlideTransition(
          position: Tween<Offset>(begin: horizontalMotion ? const Offset(1, 0) : const Offset(0, 1), end: Offset.zero)
              .animate(rise),
          child: FadeTransition(opacity: Tween<double>(begin: 0.6, end: 1).animate(rise), child: child),
        ),
      ],
    );
  }
}
