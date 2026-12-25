part of 'omi_panes.dart';

/// [media] as a page occupying [rect] of the window sees it: its size, and only the insets and
/// folds that touch it. Pages that size themselves from [MediaQuery] need no pane code.
MediaQueryData _mediaIn(MediaQueryData media, Rect rect) {
  final window = Offset.zero & media.size;
  final inner = media.removeDisplayFeatures(rect.intersect(window));
  return inner.copyWith(
    size: rect.size,
    displayFeatures: [
      for (final feature in inner.displayFeatures)
        DisplayFeature(bounds: feature.bounds.shift(-rect.topLeft), type: feature.type, state: feature.state),
    ],
  );
}

/// Puts one route in its pane and slides it when the pane changes. A resize never slides: folding
/// only changes rectangles.
class _PaneFrame extends StatefulWidget {
  const _PaneFrame({required this.panes, required this.route, this.host = false, required this.child});

  final OmiPanesController? panes;
  final Route<dynamic> route;

  /// Inside [OmiPaneHost]: places Home's page. Home's route itself holds both panes, so it stays whole.
  final bool host;
  final Widget child;

  @override
  State<_PaneFrame> createState() => _PaneFrameState();
}

class _PaneFrameState extends State<_PaneFrame> with SingleTickerProviderStateMixin {
  // The page moves between wrappers as the window folds; the key moves its state along.
  final GlobalKey _content = GlobalKey(debugLabel: 'pane content');
  late final AnimationController _slide;
  OmiPaneGeometry _geometry = OmiPaneGeometry.off;
  OmiPaneSlot _slot = OmiPaneSlot.window;
  double _from = 0;
  double _to = 0;
  bool _placed = false;

  @override
  void initState() {
    super.initState();
    _slide = AnimationController(vsync: this, value: 1)..addStatusListener(_onSlide);
  }

  OmiPaneRoute<dynamic>? get _paneRoute {
    final route = widget.route;
    return route is OmiPaneRoute ? route : null;
  }

  bool get _isHome => widget.panes?.isHome(widget.route) ?? false;

  OmiPaneSlot get _current {
    if (_isHome && !widget.host) return OmiPaneSlot.window;
    return _paneRoute?.paneSlot ?? widget.panes?.slotOf(widget.route) ?? _slot;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final geometry = OmiPanes.geometryOf(context);
    final slot = geometry.twoPane || !_current.docked ? _current : OmiPaneSlot.single;
    final resized = !_placed || geometry != _geometry;
    if (!resized && slot == _slot) return;
    final slides = !resized && slot.docked && _slot.docked;
    final here = slides ? _left : 0.0;
    _geometry = geometry;
    _slot = slot;
    _placed = true;
    if (!slot.docked) return;
    final direction = Directionality.of(context);
    _to = _leftOf(slot, direction);
    _from = slides ? here : _to;
    final motion = OmiMotion.of(context);
    if (!slides || motion.emphasized == Duration.zero) {
      _slide.value = 1;
      SchedulerBinding.instance.addPostFrameCallback((_) => _paneRoute?._arrived());
      return;
    }
    // In step with the page arriving beside it.
    _slide
      ..duration = _platformSlides ? CupertinoRouteTransitionMixin.kTransitionDuration : motion.emphasized
      ..forward(from: 0);
  }

  bool get _platformSlides =>
      widget.route is CupertinoRouteTransitionMixin || defaultTargetPlatform == TargetPlatform.iOS;

  double _leftOf(OmiPaneSlot slot, TextDirection direction) {
    final leading = _geometry.leading(direction);
    return switch (slot) {
      OmiPaneSlot.trailing => _geometry.trailing(direction).left,
      OmiPaneSlot.hidden => direction == TextDirection.ltr ? leading.left - leading.width : leading.right,
      _ => leading.left,
    };
  }

  double get _left {
    final t = _slide.value;
    if (t >= 1) return _to;
    final curve = _platformSlides ? Curves.fastEaseInToSlowEaseOut : Curves.easeOutCubic;
    return _from + (_to - _from) * curve.transform(t);
  }

  void _onSlide(AnimationStatus status) {
    // Set while building, a placement without a slide reports itself after the frame.
    if (status != AnimationStatus.completed ||
        SchedulerBinding.instance.schedulerPhase == SchedulerPhase.persistentCallbacks) {
      return;
    }
    _paneRoute?._arrived();
    setState(() {});
  }

  @override
  void dispose() {
    _slide.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final page = KeyedSubtree(key: _content, child: widget.child);
    if (!_slot.docked) return page;
    final direction = Directionality.of(context);
    final trailing = _slot == OmiPaneSlot.trailing;
    final rect = trailing ? _geometry.trailing(direction) : _geometry.leading(direction);
    final besideRoute = widget.panes?.besideOf(widget.route);

    Widget content = page;
    if (_slot == OmiPaneSlot.leading && besideRoute != null) {
      // Both pages' scaffolds would show every toast. The leading one keeps its own; the rest,
      // including those raised without a page, show in the trailing pane.
      content = ScaffoldMessenger(child: content);
    }
    content = MediaQuery(data: _mediaIn(MediaQuery.of(context), rect), child: ClipRect(child: content));
    return Stack(
      fit: StackFit.expand,
      children: [
        // Once this pane hides what is below it, the other half would be empty while its page is
        // swiped away.
        if (!trailing && !_isHome && _slide.isCompleted) ColoredBox(color: OmiColors.surface0),
        Positioned(
          left: rect.left,
          top: rect.top,
          width: rect.width,
          height: rect.height,
          child: AnimatedBuilder(
            animation: _slide,
            builder: (context, child) => Transform.translate(offset: Offset(_left - rect.left, 0), child: child),
            child: content,
          ),
        ),
        if (trailing) _PaneDivider(rect: rect),
        if (besideRoute != null && Theme.of(context).platform == TargetPlatform.iOS)
          _WindowEdgeSwipe(rect: rect, onBack: () => widget.route.navigator?.maybePop()),
      ],
    );
  }
}

/// The line between two panes, on the trailing one's inner edge.
class _PaneDivider extends StatelessWidget {
  const _PaneDivider({required this.rect});

  final Rect rect;

  @override
  Widget build(BuildContext context) => Positioned(
        left: Directionality.of(context) == TextDirection.ltr ? rect.left : rect.right - 1,
        top: 0,
        bottom: 0,
        width: 1,
        child: IgnorePointer(child: ColoredBox(color: OmiColors.border)),
      );
}

/// The screen's own edge still goes back one step, as it does in one pane, although the page it
/// closes is in the other half. The trailing page has its own swipe on its own edge.
class _WindowEdgeSwipe extends StatefulWidget {
  const _WindowEdgeSwipe({required this.rect, required this.onBack});

  final Rect rect;
  final VoidCallback onBack;

  @override
  State<_WindowEdgeSwipe> createState() => _WindowEdgeSwipeState();
}

class _WindowEdgeSwipeState extends State<_WindowEdgeSwipe> {
  double _dragged = 0;

  @override
  Widget build(BuildContext context) {
    final sign = Directionality.of(context) == TextDirection.ltr ? 1 : -1;
    return PositionedDirectional(
      start: 0,
      top: 0,
      bottom: 0,
      width: 20 + (sign > 0 ? MediaQuery.paddingOf(context).left : MediaQuery.paddingOf(context).right),
      child: GestureDetector(
        behavior: HitTestBehavior.translucent,
        excludeFromSemantics: true,
        onHorizontalDragStart: (_) => _dragged = 0,
        onHorizontalDragUpdate: (details) => _dragged += details.delta.dx * sign,
        onHorizontalDragEnd: (details) {
          final velocity = (details.primaryVelocity ?? 0) * sign;
          if (_dragged >= widget.rect.width * .33 && velocity > -700 || _dragged >= 32 && velocity >= 700) {
            widget.onBack();
          }
        },
      ),
    );
  }
}

/// Keeps a lone page's content in a readable column when the window is wider than one pane needs
/// and too narrow for two. The page's own background carries on to both edges.
class _ReadableColumn extends StatelessWidget {
  const _ReadableColumn({required this.route, this.host = false, required this.child});

  final Route<dynamic> route;
  final bool host;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final scope = OmiPanes._watch(context);
    final readable = scope?.geometry.readable;
    if (scope == null || readable == null) return child;
    final route = this.route;
    final slot = route is OmiPaneRoute ? route.paneSlot : scope.controller.slotOf(route);
    // A sheet keeps the whole window: its blurred page must not show as strips beside it.
    if (slot != OmiPaneSlot.single || (route is OmiPaneRoute && route.floats)) return child;
    if (scope.controller.isHome(route) && !host) return child;
    return ColoredBox(
      color: OmiColors.surface0,
      child: Align(
        alignment: Alignment.topCenter,
        child: SizedBox(
          width: readable.width,
          child: MediaQuery(data: _mediaIn(MediaQuery.of(context), readable), child: child),
        ),
      ),
    );
  }
}

/// Home. Its page takes the leading pane, and [companion] (Ask Omi at rest) the trailing one until
/// another step covers it. In one pane it is just [primary].
class OmiPaneHost extends StatefulWidget {
  const OmiPaneHost({super.key, required this.primary, required this.companion});

  final Widget primary;
  final WidgetBuilder companion;

  @override
  State<OmiPaneHost> createState() => _OmiPaneHostState();
}

class _OmiPaneHostState extends State<OmiPaneHost> {
  final GlobalKey _primary = GlobalKey(debugLabel: 'pane host primary');
  OmiPanesController? _panes;
  Route<dynamic>? _route;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final panes = OmiPanes._controllerOf(context);
    final route = ModalRoute.of(context);
    if (identical(panes, _panes) && identical(route, _route)) return;
    _release();
    _panes = panes;
    _route = route;
    if (panes != null && route != null) panes._attachHome(route);
  }

  void _release() {
    final route = _route;
    if (route != null) _panes?._detachHome(route);
  }

  @override
  void dispose() {
    _release();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final geometry = OmiPanes.geometryOf(context);
    final panes = _panes;
    final route = _route;
    final primary = KeyedSubtree(key: _primary, child: widget.primary);
    if (panes == null || route == null || !geometry.enabled) return primary;

    final slot = panes.slotOf(route) ?? OmiPaneSlot.single;
    final showsCompanion = geometry.twoPane && slot.docked && !panes._chatOpen;
    final covered = slot != OmiPaneSlot.leading || panes.besideOf(route) != null;
    return Stack(
      fit: StackFit.expand,
      children: [
        ColoredBox(color: OmiColors.surface0),
        if (showsCompanion)
          Positioned.fromRect(
            key: const ValueKey('omi_pane_companion'),
            rect: geometry.trailing(Directionality.of(context)),
            child: MediaQuery(
              data: _mediaIn(MediaQuery.of(context), geometry.trailing(Directionality.of(context))),
              // Covered, it keeps its scroll and draft but is not there for touch, focus or a
              // screen reader. It has its own toasts so Home's do not show twice.
              child: Offstage(
                offstage: slot == OmiPaneSlot.hidden,
                child: TickerMode(
                  enabled: !covered,
                  child: ExcludeFocus(
                    excluding: covered,
                    child: ExcludeSemantics(
                      excluding: covered,
                      child: IgnorePointer(
                        ignoring: covered,
                        child: _PaneAnchorScope(
                          anchor: const OmiPaneAnchor._companion(),
                          child: ScaffoldMessenger(child: ClipRect(child: Builder(builder: widget.companion))),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        if (showsCompanion) _PaneDivider(rect: geometry.trailing(Directionality.of(context))),
        Positioned.fill(
          key: const ValueKey('omi_pane_primary'),
          child: _PaneFrame(
            panes: panes,
            route: route,
            host: true,
            child: _ReadableColumn(route: route, host: true, child: primary),
          ),
        ),
      ],
    );
  }
}

/// Rebuilds [builder] only when the step beside this page starts or stops showing [paneKey].
class OmiPaneSelection extends StatefulWidget {
  const OmiPaneSelection({super.key, required this.paneKey, required this.builder});

  final Object paneKey;
  final Widget Function(BuildContext context, bool selected) builder;

  @override
  State<OmiPaneSelection> createState() => _OmiPaneSelectionState();
}

class _OmiPaneSelectionState extends State<OmiPaneSelection> {
  OmiPanesController? _panes;
  Route<dynamic>? _route;
  bool _selected = false;

  bool _read() {
    final route = _route;
    final beside = route == null ? null : _panes?.besideOf(route);
    return beside is OmiPaneRoute && beside.paneKey == widget.paneKey;
  }

  void _changed() {
    final selected = _read();
    if (mounted && selected != _selected) setState(() => _selected = selected);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final panes = OmiPanes._controllerOf(context);
    _route = ModalRoute.of(context);
    if (!identical(panes, _panes)) {
      _panes?.removeListener(_changed);
      _panes = panes?..addListener(_changed);
    }
    _selected = _read();
  }

  @override
  void didUpdateWidget(OmiPaneSelection oldWidget) {
    super.didUpdateWidget(oldWidget);
    _selected = _read();
  }

  @override
  void dispose() {
    _panes?.removeListener(_changed);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.builder(context, _selected);
}
