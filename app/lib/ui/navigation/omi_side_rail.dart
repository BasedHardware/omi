// Page controls in iPhone Duo's side strip: the space model, the rail and its buttons.
part of 'omi_panes.dart';

/// The free part of the strip iPhone Duo keeps beside a page for its camera, clock and signal
/// (docs/ux-contract.md §1, "Side rail").
@immutable
class OmiRailSpace {
  const OmiRailSpace._({required this.onRight, required this.width, required this.usualItemsEnd});

  /// The strip is 84 pt. An ordinary phone's side inset (its island, held sideways) is about 60 pt.
  static const double minWidth = 72;

  /// Room for the system's own items and a page's full set of controls.
  static const double minHeight = 480;

  /// Where the system's items end when it has not said so ([systemItemsEnd]), measured on an iPhone
  /// Duo: the unfolded screen has its island above the clock, the closed one only a camera.
  static const double closedItemsEnd = 174;
  static const double unfoldedItemsEnd = 244;
  static const double _closedWidth = 466;

  /// What a page beside the strip keeps clear at its foot. iOS asks for 34 pt, as on a tall phone,
  /// where the corners need it too; the home bar itself ends 13 pt above the edge.
  static const double homeBarInset = 20;

  /// Where the camera, clock and signal end, from the top of the window, as iOS reports it. It moves:
  /// a Live Activity makes the island taller. Null before iOS 27.1 and until the first report.
  static final ValueNotifier<double?> systemItemsEnd = ValueNotifier(null);

  static const _channel = MethodChannel('com.omi/side_strip');

  /// Follows `OmiFlutterViewController`. Called once at startup.
  static void listenToSystem() {
    if (defaultTargetPlatform != TargetPlatform.iOS) return;
    void set(Object? end) => systemItemsEnd.value = end is num && end > 0 ? end.toDouble() : null;
    _channel.setMethodCallHandler((call) async {
      if (call.method == 'systemItemsEnd') set(call.arguments);
    });
    _channel.invokeMethod<Object?>('systemItemsEnd').then(set, onError: (_) {});
  }

  /// Null where there is no strip: an ordinary phone, an unfolded Duo held upright, the pane that
  /// does not touch it, or the kill switch.
  static OmiRailSpace? _of(MediaQueryData media, OmiPaneGeometry geometry) {
    if (!geometry.enabled || defaultTargetPlatform != TargetPlatform.iOS) return null;
    if (media.size.height < minHeight) return null;
    final onRight = media.padding.right >= media.padding.left;
    final width = onRight ? media.padding.right : media.padding.left;
    if (width < minWidth) return null;
    return OmiRailSpace._(
      onRight: onRight,
      width: width,
      usualItemsEnd: media.size.width > _closedWidth ? unfoldedItemsEnd : closedItemsEnd,
    );
  }

  /// The hardware decides the side, so it stays put in right-to-left languages.
  final bool onRight;
  final double width;
  final double usualItemsEnd;

  @override
  bool operator ==(Object other) =>
      other is OmiRailSpace && other.onRight == onRight && other.width == width && other.usualItemsEnd == usualItemsEnd;

  @override
  int get hashCode => Object.hash(onRight, width, usualItemsEnd);
}

/// Above a page that draws its own [OmiSideRail] and has a strip to draw it in.
class _RailScope extends InheritedWidget {
  const _RailScope({required this.space, required this.content, required super.child});

  final OmiRailSpace space;

  /// Where the page's content goes in the pane.
  final Rect content;

  @override
  bool updateShouldNotify(_RailScope oldWidget) => oldWidget.space != space || oldWidget.content != content;
}

/// Puts a page's controls in iPhone Duo's side strip, within the reach of the hand that holds it.
///
/// One rule for every page: [leave] at the top, [actions] below it, [foot] at the bottom, nearest
/// the thumb, where Ask Omi always is. Symbols only: a control that needs its words stays in the page.
///
/// Without a strip this is only [child], and the page draws its usual header and footer: ask
/// [shownIn] which. Most pages never build one: their [OmiPageBar] fills it. A page that does opts in
/// through its route (`OmiPanePage.sideRail`) and must put one around everything it builds, since its
/// content is no longer inset for it.
class OmiSideRail extends StatefulWidget {
  const OmiSideRail({
    super.key,
    this.leave,
    this.actions = const [],
    this.foot = const [],
    required this.child,
  });

  final Widget? leave;
  final List<Widget> actions;

  /// Hidden while the keyboard is up.
  final List<Widget> foot;
  final Widget child;

  static const double gap = 8;

  /// Whether the page [context] is in has a rail, so it leaves out the controls it moved there.
  static bool shownIn(BuildContext context) => context.dependOnInheritedWidgetOfExactType<_RailScope>() != null;

  @override
  State<OmiSideRail> createState() => _OmiSideRailState();
}

class _OmiSideRailState extends State<OmiSideRail> {
  // Folding adds and removes the rail; the key moves the page's state along.
  final GlobalKey _content = GlobalKey(debugLabel: 'side rail content');

  /// Centres the rail under the clock, which stands 48.5 pt from the edge of the screen.
  static const double _edge = 13;

  /// Between the system's items and the page's, so the two read as separate groups.
  static const double _systemGap = 14;

  @override
  Widget build(BuildContext context) {
    final page = KeyedSubtree(key: _content, child: widget.child);
    final scope = context.dependOnInheritedWidgetOfExactType<_RailScope>();
    if (scope == null) return page;
    final media = MediaQuery.of(context);
    final keyboard = media.viewInsets.bottom;
    final space = scope.space;
    final content = scope.content;
    return Stack(
      fit: StackFit.expand,
      children: [
        _SideSpace(
          left: content.left,
          right: media.size.width - content.right,
          child: _Inside(rect: content, child: page),
        ),
        ValueListenableBuilder<double?>(
          valueListenable: OmiRailSpace.systemItemsEnd,
          builder: (context, systemEnd, child) => Positioned(
            left: space.onRight ? null : _edge,
            right: space.onRight ? _edge : null,
            width: space.width - _edge,
            top: (systemEnd ?? space.usualItemsEnd) + _systemGap,
            // Level with the bars at the foot of a page.
            bottom: keyboard > 0 ? keyboard : media.viewPadding.bottom,
            child: child!,
          ),
          child: Semantics(
            container: true,
            explicitChildNodes: true,
            // The rail stands beside the page's Scaffold, not in it.
            child: Material(
                type: MaterialType.transparency,
                child: Column(
                  children: [
                    // Scrolls only when a tall island leaves too little room.
                    Expanded(
                      child: SingleChildScrollView(
                        primary: false,
                        child: _stacked([if (widget.leave != null) widget.leave!, ...widget.actions]),
                      ),
                    ),
                    if (keyboard <= 0 && widget.foot.isNotEmpty) _stacked(widget.foot),
                  ],
                )),
          ),
        ),
      ],
    );
  }

  static Widget _stacked(List<Widget> controls) => SizedBox(
        width: double.infinity,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          spacing: OmiSideRail.gap,
          children: controls,
        ),
      );
}

/// What a page's [OmiPageBar] has asked the page's rail to show.
class _RailControls extends ChangeNotifier {
  Object? _bar;
  Widget? leave;
  List<Widget> actions = const [];

  /// Whether [OmiPanes.railFoot] stands at the foot. Not before the page has a bar: a page that keeps
  /// its own controls has an empty strip, not half a rail.
  bool foot = false;

  void show(Object bar, {required Widget? leave, required List<Widget> actions, required bool foot}) {
    _bar = bar;
    this.leave = leave;
    this.actions = actions;
    this.foot = foot;
    notifyListeners();
  }

  /// The page dropped [bar] and has no other yet (it went from its content to an error). Back stays.
  void release(Object bar) {
    if (_bar != bar) return;
    _bar = null;
    actions = const [];
    notifyListeners();
  }
}

class _AutoRailScope extends InheritedWidget {
  const _AutoRailScope({required this.rail, required super.child});

  final _AutoRailState rail;

  @override
  bool updateShouldNotify(_AutoRailScope oldWidget) => rail != oldWidget.rail;
}

/// Above a control drawn in the rail, so an icon button takes the rail's size and circle whatever it
/// looks like in a top bar.
class OmiInRail extends InheritedWidget {
  const OmiInRail({super.key, required super.child});

  static bool of(BuildContext context) => context.dependOnInheritedWidgetOfExactType<OmiInRail>() != null;

  @override
  bool updateShouldNotify(OmiInRail oldWidget) => false;
}

/// The rail of a page that does not build its own [OmiSideRail]: its [OmiPageBar] fills it.
class _AutoRail extends StatefulWidget {
  const _AutoRail({required this.space, required this.content, required this.child});

  final OmiRailSpace space;
  final Rect content;
  final Widget child;

  @override
  State<_AutoRail> createState() => _AutoRailState();
}

class _AutoRailState extends State<_AutoRail> {
  final _RailControls _controls = _RailControls();

  @override
  void dispose() {
    _controls.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => _RailScope(
        space: widget.space,
        content: widget.content,
        child: _AutoRailScope(
          rail: this,
          child: ListenableBuilder(
            listenable: _controls,
            child: widget.child,
            builder: (context, child) => OmiSideRail(
              leave: _controls.leave == null ? null : OmiInRail(child: _controls.leave!),
              actions: [for (final action in _controls.actions) OmiInRail(child: action)],
              foot: _controls.foot ? OmiPanes._railFootOf(context) : const [],
              child: child!,
            ),
          ),
        ),
      );
}

/// A top bar action that is a symbol alone, so [OmiPageBar] can put it in the side rail.
/// [OmiIconButton] is one. Wrap anything else that is drawn as one symbol (a menu around an icon
/// button, a spinner in its place) in [OmiSymbol].
abstract interface class OmiSymbolAction implements Widget {}

/// See [OmiSymbolAction].
class OmiSymbol extends StatelessWidget implements OmiSymbolAction {
  const OmiSymbol({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) => child;
}

/// A symbol that belongs beside the title it acts on (the arrows of a day), so it stays in the page.
class OmiStaysInPage extends StatelessWidget {
  const OmiStaysInPage({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) => child;
}

/// The top bar of a pushed page (docs/ux-contract.md §1). Use it, never a bare [AppBar], in
/// `lib/pages`: on an ordinary phone it is exactly that [AppBar].
///
/// Beside iPhone Duo's strip, [leading] and the actions that are symbols ([OmiSymbolAction]) stand in
/// the side rail, with Home, Tasks and Ask Omi at its foot. The title, [bottom] and actions with words
/// stay in the page. The rail is outside the page, so an action must not look up a provider the page
/// itself creates; its callbacks may.
class OmiPageBar extends StatefulWidget implements PreferredSizeWidget {
  const OmiPageBar({
    super.key,
    this.leading,
    this.title,
    this.actions,
    this.bottom,
    this.backgroundColor,
    this.elevation,
    this.automaticallyImplyLeading = true,
    this.centerTitle,
    this.titleSpacing,
    this.scrolledUnderElevation,
    this.surfaceTintColor,
    this.forceMaterialTransparency = false,
    this.clipBehavior,
    this.isStep = false,
  });

  final Widget? leading;
  final Widget? title;
  final List<Widget>? actions;
  final PreferredSizeWidget? bottom;
  final Color? backgroundColor;
  final double? elevation;
  final bool automaticallyImplyLeading;
  final bool? centerTitle;
  final double? titleSpacing;
  final double? scrolledUnderElevation;
  final Color? surfaceTintColor;
  final bool forceMaterialTransparency;
  final Clip? clipBehavior;

  /// One step of something the reader is in the middle of (a setup, a form, leaving Omi). Its rail
  /// has no Home, Tasks or Ask Omi, so a stray tap does not end it.
  final bool isStep;

  @override
  Size get preferredSize => Size.fromHeight(kToolbarHeight + (bottom?.preferredSize.height ?? 0));

  @override
  State<OmiPageBar> createState() => _OmiPageBarState();
}

class _OmiPageBarState extends State<OmiPageBar> {
  /// Above the content of a page with nothing left in its bar, as on the conversation page.
  static const double _emptyHeight = 16;

  _AutoRailState? _rail;

  /// The control itself, without what placed it in a horizontal bar.
  static Widget _bare(Widget control) => switch (control) {
        Center(:final child?) => _bare(child),
        Padding(:final child?) => _bare(child),
        _ => control,
      };

  static bool _isSpacer(Widget action) => action is SizedBox && action.child == null;

  void _fillRail() {
    final rail = _rail;
    if (rail == null) return;
    final leave = widget.leading == null ? null : _bare(widget.leading!);
    final actions = [
      for (final action in widget.actions ?? const <Widget>[])
        if (_bare(action) case final OmiSymbolAction symbol) symbol,
    ];
    final foot = !widget.isStep;
    // The rail is an ancestor, already built in this frame.
    SchedulerBinding.instance.addPostFrameCallback((_) {
      if (mounted && rail.mounted && identical(rail, _rail)) {
        rail._controls.show(this, leave: leave, actions: actions, foot: foot);
      }
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _rail = context.dependOnInheritedWidgetOfExactType<_AutoRailScope>()?.rail;
    _fillRail();
  }

  @override
  void didUpdateWidget(OmiPageBar oldWidget) {
    super.didUpdateWidget(oldWidget);
    _fillRail();
  }

  @override
  void dispose() {
    final rail = _rail;
    if (rail != null) {
      SchedulerBinding.instance.addPostFrameCallback((_) {
        if (rail.mounted) rail._controls.release(this);
      });
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_rail == null) return _bar(widget.leading, widget.title, widget.actions);
    final words = [
      for (final action in widget.actions ?? const <Widget>[])
        if (_bare(action) is! OmiSymbolAction && !_isSpacer(action)) action,
    ];
    final title = widget.title;
    if (title == null && words.isEmpty && widget.bottom == null) {
      return SizedBox(height: _emptyHeight + MediaQuery.paddingOf(context).top);
    }
    return _bar(
      null,
      title == null
          ? null
          : DefaultTextStyle.merge(
              style: TextStyle(fontSize: OmiType.title1.fontSize, fontWeight: OmiType.title1.fontWeight),
              child: title,
            ),
      words,
      rail: true,
    );
  }

  Widget _bar(Widget? leading, Widget? title, List<Widget>? actions, {bool rail = false}) => AppBar(
        leading: leading,
        automaticallyImplyLeading: !rail && widget.automaticallyImplyLeading,
        title: title,
        actions: actions,
        bottom: widget.bottom,
        backgroundColor: widget.backgroundColor,
        elevation: widget.elevation,
        centerTitle: rail ? false : widget.centerTitle,
        titleSpacing: rail ? OmiSpacing.md : widget.titleSpacing,
        scrolledUnderElevation: widget.scrolledUnderElevation,
        surfaceTintColor: widget.surfaceTintColor,
        forceMaterialTransparency: widget.forceMaterialTransparency,
        clipBehavior: widget.clipBehavior,
      );
}

/// Fades a row that scrolls sideways where the strip begins. On an ordinary phone such a row runs off
/// the glass; beside the strip the same cut is in the middle of the screen and reads as a mistake.
/// The row's own end padding should be at least [width], so its last item is never faded at rest.
class OmiStripEdgeFade extends StatelessWidget {
  const OmiStripEdgeFade({super.key, required this.child});

  static const double width = OmiSpacing.md;

  final Widget child;

  @override
  Widget build(BuildContext context) {
    final onRight = context.dependOnInheritedWidgetOfExactType<_RailScope>()?.space.onRight;
    if (onRight == null) return child;
    return ShaderMask(
      blendMode: BlendMode.dstIn,
      shaderCallback: (bounds) => LinearGradient(
        begin: onRight ? Alignment.centerRight : Alignment.centerLeft,
        end: onRight ? Alignment.centerLeft : Alignment.centerRight,
        colors: const [Colors.transparent, Colors.black],
        stops: [0, bounds.width <= width ? 1 : width / bounds.width],
      ).createShader(bounds),
      child: child,
    );
  }
}

/// The rail's main control, at its foot: a 56 pt circle in the accent colour.
class OmiRailPrimaryButton extends StatelessWidget {
  const OmiRailPrimaryButton({super.key, required this.icon, required this.label, required this.onPressed});

  static const double diameter = 56;

  final Widget icon;
  final String label;

  /// Null disables it.
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) => _RailCircle(
        icon: icon,
        label: label,
        onPressed: onPressed,
        fill: onPressed == null ? OmiColors.surface1 : OmiColors.accent,
        ink: onPressed == null ? OmiColors.textTertiary : OmiColors.onAccent,
      );
}

/// A second control at the rail's foot, as large as [OmiRailPrimaryButton] and quieter: Pause.
class OmiRailSecondaryButton extends StatelessWidget {
  const OmiRailSecondaryButton({super.key, required this.icon, required this.label, required this.onPressed});

  final Widget icon;
  final String label;

  /// Null disables it.
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) => _RailCircle(
        icon: icon,
        label: label,
        onPressed: onPressed,
        fill: OmiColors.surface3,
        ink: OmiColors.textPrimary.withValues(alpha: onPressed == null ? 0.38 : 1),
      );
}

class _RailCircle extends StatelessWidget {
  const _RailCircle({
    required this.icon,
    required this.label,
    required this.onPressed,
    required this.fill,
    required this.ink,
  });

  final Widget icon;
  final String label;
  final VoidCallback? onPressed;
  final Color fill;
  final Color ink;

  @override
  Widget build(BuildContext context) => Tooltip(
        message: label,
        excludeFromSemantics: true,
        child: Semantics(
          button: true,
          enabled: onPressed != null,
          label: label,
          child: Material(
            color: fill,
            shape: const CircleBorder(),
            clipBehavior: Clip.antiAlias,
            child: InkWell(
              onTap: onPressed,
              child: SizedBox.square(
                dimension: OmiRailPrimaryButton.diameter,
                child: Center(
                  child: IconTheme.merge(
                    data: IconThemeData(color: ink, size: 24),
                    child: ExcludeSemantics(child: icon),
                  ),
                ),
              ),
            ),
          ),
        ),
      );
}

/// One place in [OmiRailTabs].
class OmiRailTab {
  const OmiRailTab({this.key, required this.icon, required this.selectedIcon, required this.label});

  final Key? key;
  final IconData icon;
  final IconData selectedIcon;
  final String label;
}

/// The shell's tabs as symbols in a capsule, the selected one filled.
class OmiRailTabs extends StatelessWidget {
  const OmiRailTabs({super.key, required this.tabs, required this.selected, required this.onTap});

  final List<OmiRailTab> tabs;
  final int selected;
  final ValueChanged<int> onTap;

  @override
  Widget build(BuildContext context) => DecoratedBox(
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.pillAll),
        child: Padding(
          padding: const EdgeInsets.all(4),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            spacing: 4,
            children: [for (final (index, tab) in tabs.indexed) _tab(tab, index)],
          ),
        ),
      );

  Widget _tab(OmiRailTab tab, int index) {
    final on = index == selected;
    void tap() => onTap(index);
    return Tooltip(
      message: tab.label,
      excludeFromSemantics: true,
      child: Semantics(
        button: true,
        selected: on,
        label: tab.label,
        excludeSemantics: true,
        onTap: tap,
        child: GestureDetector(
          key: tab.key,
          behavior: HitTestBehavior.opaque,
          onTap: tap,
          child: Container(
            width: 48,
            height: 48,
            alignment: Alignment.center,
            decoration: BoxDecoration(shape: BoxShape.circle, color: on ? OmiColors.surface3 : null),
            child: Icon(
              on ? tab.selectedIcon : tab.icon,
              size: 24,
              color: on ? OmiColors.textPrimary : OmiColors.textTertiary,
            ),
          ),
        ),
      ),
    );
  }
}
