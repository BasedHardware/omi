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
/// [shownIn] which. A page with a rail opts in through its route (`OmiPanePage.sideRail`) and must
/// put one around everything it builds, since its content is no longer inset for it.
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
            bottom: keyboard > 0 ? keyboard : math.max(32, media.viewPadding.bottom),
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
