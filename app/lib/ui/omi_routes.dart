import 'package:flutter/cupertino.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:omi/ui/navigation/omi_panes.dart';

/// A page route that keeps the platform's own transition and back gesture: a
/// [CupertinoPageRoute] on iOS (edge-swipe back works) and a [MaterialPageRoute] elsewhere.
///
/// Pushing a page: call `routeToPage(context, page)` (utils/other/temp.dart), which picks the same
/// routes. Use [omiPageRoute] only where code needs a [Route] object — `pushReplacement`,
/// `pushAndRemoveUntil`, a route returned from a navigator callback.
///
/// Never build a `PageRouteBuilder` for a push: it has no iOS back-swipe. Custom transitions are
/// only for modals that carry an explicit `OmiCloseButton`. Set [fullscreenDialog] for a
/// full-screen modal (slides up, has no back swipe, and its header uses a close X, not a back
/// chevron).
///
/// On a window with room for two panes the route is one step of the path and stands beside the step
/// before it (`navigation/omi_panes.dart`). [fullWindow] keeps it over the whole window: a call, a
/// paywall, a firmware update, a viewer. A [fullscreenDialog] always is.
Route<T> omiPageRoute<T>({
  required WidgetBuilder builder,
  RouteSettings? settings,
  bool fullscreenDialog = false,
  bool maintainState = true,
  bool fullWindow = false,
  OmiPanePage? page,
}) {
  switch (defaultTargetPlatform) {
    case TargetPlatform.iOS:
    case TargetPlatform.macOS:
      return _OmiCupertinoPageRoute<T>(
        builder: builder,
        settings: settings,
        fullscreenDialog: fullscreenDialog,
        maintainState: maintainState,
        fullWindow: fullWindow || fullscreenDialog,
        page: page,
      );
    case TargetPlatform.android:
    case TargetPlatform.fuchsia:
    case TargetPlatform.linux:
    case TargetPlatform.windows:
      return _OmiMaterialPageRoute<T>(
        builder: builder,
        settings: settings,
        fullscreenDialog: fullscreenDialog,
        maintainState: maintainState,
        fullWindow: fullWindow || fullscreenDialog,
        page: page,
      );
  }
}

/// Covers a page that embeds a Superwall view on iOS. The plugin reloads the view when it leaves the
/// window, which an opaque route causes: the reader's place in it is lost and the SDK counts another
/// presentation. This route keeps the page below on stage, with the Cupertino transition and back swipe.
class OmiSuperwallCoverRoute<T> extends PageRoute<T> with CupertinoRouteTransitionMixin<T> {
  OmiSuperwallCoverRoute({required this.builder});

  final WidgetBuilder builder;

  @override
  String? get title => null;

  @override
  bool get maintainState => true;

  @override
  bool get opaque => false;

  @override
  Widget buildContent(BuildContext context) => builder(context);

  @override
  DelegatedTransitionBuilder? get delegatedTransition => CupertinoPageTransition.delegatedTransition;
}

class _OmiCupertinoPageRoute<T> extends CupertinoPageRoute<T> with OmiPaneRoute<T> {
  _OmiCupertinoPageRoute({
    required super.builder,
    super.settings,
    super.fullscreenDialog,
    super.maintainState,
    required this.fullWindow,
    this.page,
  });

  @override
  final bool fullWindow;
  final OmiPanePage? page;

  @override
  Object? get paneGroup => page?.paneGroup;

  @override
  Object? get paneKey => page?.paneKey;

  @override
  bool get sideRail => page?.sideRail ?? false;
}

class _OmiMaterialPageRoute<T> extends MaterialPageRoute<T> with OmiPaneRoute<T> {
  _OmiMaterialPageRoute({
    required super.builder,
    super.settings,
    super.fullscreenDialog,
    super.maintainState,
    required this.fullWindow,
    this.page,
  });

  @override
  final bool fullWindow;
  final OmiPanePage? page;

  @override
  Object? get paneGroup => page?.paneGroup;

  @override
  Object? get paneKey => page?.paneKey;

  @override
  bool get sideRail => page?.sideRail ?? false;
}
