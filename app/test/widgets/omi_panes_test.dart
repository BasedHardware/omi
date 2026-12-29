import 'dart:ui' show DisplayFeature, DisplayFeatureState, DisplayFeatureType;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/other/temp.dart';

const _duoClosed = Size(466, 678);
const _duoOpen = Size(890, 626);
const _duoOpenUpright = Size(626, 890);

/// The whole unfolded screen, and the column iOS keeps its clock in at one side of it.
const _duoFull = Size(951, 669);
const _column = 84.0;

/// A page that shows what a real one would lose: a tap count, a draft and a scroll offset.
class _Step extends StatefulWidget {
  const _Step(this.name, {this.dirty = false});

  final String name;

  /// Holds unsaved edits.
  final bool dirty;

  @override
  State<_Step> createState() => _StepState();
}

class _StepState extends State<_Step> {
  int _taps = 0;

  @override
  Widget build(BuildContext context) {
    final width = MediaQuery.sizeOf(context).width;
    return OmiUnsavedChangesGuard(isDirty: widget.dirty, child: _page(width));
  }

  Widget _page(double width) {
    return Scaffold(
      appBar: AppBar(leading: const OmiBackButton(), title: Text(widget.name)),
      body: Column(
        children: [
          Text('${widget.name} width ${width.round()}'),
          TextButton(
            onPressed: () => setState(() => _taps++),
            child: Text('${widget.name} taps $_taps'),
          ),
          if (OmiPanes.askOmiBeside(context)) Text('${widget.name} has Ask Omi beside it'),
          OmiPaneSelection(
            paneKey: 'c1',
            builder: (_, selected) => selected ? Text('${widget.name} opened c1') : const SizedBox.shrink(),
          ),
          TextButton(onPressed: () => omiPop(context), child: Text('${widget.name} close')),
          TextField(key: ValueKey('${widget.name} field')),
          Expanded(
            child: ListView.builder(
              key: ValueKey('${widget.name} list'),
              itemCount: 100,
              itemExtent: 50,
              itemBuilder: (_, i) => Text('${widget.name} row $i'),
            ),
          ),
        ],
      ),
    );
  }
}

class _Harness {
  _Harness({bool enabled = true}) : enabled = ValueNotifier(enabled);

  final OmiPanesController panes = OmiPanesController();
  final ValueNotifier<bool> enabled;
  final GlobalKey<NavigatorState> navigator = GlobalKey<NavigatorState>();

  Widget app({TextDirection direction = TextDirection.ltr}) => MaterialApp(
        navigatorKey: navigator,
        navigatorObservers: [panes],
        theme: buildOmiTheme(brightness: Brightness.dark),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        builder: (context, child) => Directionality(
          textDirection: direction,
          child: OmiPanes(controller: panes, enabled: enabled, child: child!),
        ),
        onGenerateRoute: (_) => omiPageRoute<void>(
          builder: (_) => OmiPaneHost(primary: const _Step('Home'), companion: (_) => const _Step('Rest')),
        ),
      );

  Future<void> pump(
    WidgetTester tester, {
    Size size = _duoOpen,
    TextDirection direction = TextDirection.ltr,
    List<DisplayFeature> features = const [],
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = size;
    addTearDown(tester.view.reset);
    tester.view.displayFeatures = features;
    await tester.pumpWidget(app(direction: direction));
    await tester.pumpAndSettle();
  }

  Route<void> push(String name, {bool fullWindow = false, bool fullscreenDialog = false, OmiPanePage? page}) {
    final route = omiPageRoute<void>(
      builder: (_) => _Step(name),
      fullWindow: fullWindow,
      fullscreenDialog: fullscreenDialog,
      page: page,
    );
    navigator.currentState!.push(route);
    return route;
  }

  void pushChat(String name) => navigator.currentState!.push(ChatSheetRoute<void>(builder: (_) => _Step(name)));
}

class _Page implements OmiPanePage {
  const _Page({this.paneGroup, this.paneKey});

  @override
  final Object? paneGroup;

  @override
  final Object? paneKey;

  @override
  bool get sideRail => false;
}

/// The context of a widget inside the page called [name].
BuildContext _in(WidgetTester tester, String name) => tester.element(find.textContaining('$name width'));

/// Names of the pages on screen, left to right.
List<String> _shown(WidgetTester tester, List<String> names) {
  final shown = [
    for (final name in names)
      if (find.text('$name row 0').hitTestable().evaluate().isNotEmpty) name,
  ];
  return shown..sort((a, b) => _rect(tester, a).left.compareTo(_rect(tester, b).left));
}

Future<void> _resize(WidgetTester tester, Size size) async {
  tester.view.physicalSize = size;
  await tester.pumpAndSettle();
}

Rect _rect(WidgetTester tester, String name) =>
    tester.getRect(find.ancestor(of: find.text('$name row 0'), matching: find.byType(Scaffold)).first);

void main() {
  const both = TargetPlatformVariant({TargetPlatform.iOS, TargetPlatform.android});

  group('spike: one navigator, two live panes', () {
    testWidgets('both panes take touches and both are in the semantics tree', (tester) async {
      final semantics = tester.ensureSemantics();
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();

      expect(_rect(tester, 'Home'), const Rect.fromLTRB(0, 0, 445, 626));
      expect(_rect(tester, 'Detail'), const Rect.fromLTRB(445, 0, 890, 626));
      expect(find.text('Home width 445'), findsOneWidget);
      expect(find.text('Detail width 445'), findsOneWidget);

      await tester.tap(find.text('Home taps 0'));
      await tester.tap(find.text('Detail taps 0'));
      await tester.pump();
      expect(find.text('Home taps 1'), findsOneWidget);
      expect(find.text('Detail taps 1'), findsOneWidget);

      expect(find.semantics.byLabel('Home taps 1'), findsOne);
      expect(find.semantics.byLabel('Detail taps 1'), findsOne);
      // The resting pane is under Detail: a screen reader must not find it.
      expect(find.semantics.byLabel('Rest taps 0'), findsNothing);

      await tester.enterText(find.byKey(const ValueKey('Home field')), 'typed on the left');
      expect(find.text('typed on the left'), findsOneWidget);
      semantics.dispose();
    }, variant: both);

    testWidgets('a third step hides the first and both visible ones stay live', (tester) async {
      final semantics = tester.ensureSemantics();
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();
      app.push('Chat');
      await tester.pumpAndSettle();

      expect(_rect(tester, 'Detail').left, 0);
      expect(_rect(tester, 'Chat').left, 445);
      expect(find.text('Home row 0'), findsNothing, reason: 'offstage under Detail');
      await tester.tap(find.text('Detail taps 0'));
      await tester.pump();
      expect(find.semantics.byLabel('Detail taps 1'), findsOne);
      expect(find.semantics.byLabel('Chat taps 0'), findsOne);
      expect(find.semantics.byLabel('Home taps 0'), findsNothing);
      semantics.dispose();
    }, variant: both);

    testWidgets('Android back closes the trailing pane first', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app
        ..push('Detail')
        ..push('Chat');
      await tester.pumpAndSettle();
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(find.text('Chat row 0'), findsNothing);
      expect(_rect(tester, 'Home').left, 0);
      expect(_rect(tester, 'Detail').left, 445);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(_rect(tester, 'Rest').left, 445);
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('the iOS edge swipe works on the pane edge and on the screen edge', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      for (final start in const [Offset(450, 300), Offset(5, 300)]) {
        app.push('Detail');
        await tester.pumpAndSettle();
        await tester.dragFrom(start, const Offset(300, 0));
        await tester.pumpAndSettle();
        expect(find.text('Detail row 0'), findsNothing, reason: 'swipe from $start');
        expect(_rect(tester, 'Rest').left, 445);
        expect(tester.takeException(), isNull);
      }
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));
  });

  const names = ['Home', 'Rest', 'Detail', 'Chat', 'Cited', 'Other', 'Call'];

  group('geometry', () {
    OmiPaneGeometry of(
      Size size, {
      double text = 1,
      List<DisplayFeature> features = const [],
      EdgeInsets padding = EdgeInsets.zero,
      bool enabled = true,
    }) =>
        OmiPaneGeometry.of(
          MediaQueryData(size: size, textScaler: TextScaler.linear(text), displayFeatures: features, padding: padding),
          enabled: enabled,
        );
    DisplayFeature fold(Rect bounds, [DisplayFeatureState state = DisplayFeatureState.postureFlat]) =>
        DisplayFeature(bounds: bounds, type: DisplayFeatureType.fold, state: state);

    test('two panes need 340 pt each at the reader\'s text size, and 480 pt of height', () {
      expect(of(_duoOpen).twoPane, isTrue);
      expect(of(_duoClosed).twoPane, isFalse);
      expect(of(_duoOpenUpright).twoPane, isFalse);
      expect(of(const Size(680, 480)).twoPane, isTrue);
      expect(of(const Size(679, 480)).twoPane, isFalse);
      expect(of(const Size(956, 440)).twoPane, isFalse, reason: 'an ordinary phone held sideways');
      expect(of(_duoOpen, text: 1.3).twoPane, isTrue);
      expect(of(_duoOpen, text: 1.5).twoPane, isFalse);
      expect(of(_duoOpen, text: .8).left!.width, 445);
      expect(of(const Size(660, 600), text: .8).twoPane, isFalse, reason: 'small text needs no narrower pane');
      expect(of(_duoOpen, enabled: false).twoPane, isFalse);
    });

    test('an upright hinge splits the window when both sides fit, else the middle does', () {
      final hinge = of(const Size(1000, 700), features: [fold(const Rect.fromLTRB(420, 0, 450, 700))]);
      expect(hinge.left, const Rect.fromLTRB(0, 0, 420, 700));
      expect(hinge.right, const Rect.fromLTRB(450, 0, 1000, 700));
      final offCentre = of(const Size(1000, 700), features: [fold(const Rect.fromLTRB(200, 0, 230, 700))]);
      expect(offCentre.left!.right, 500);
      expect(offCentre.right!.left, 500);
    });

    test('a half-open fold across the window is a tabletop; a flat one is not', () {
      const bounds = Rect.fromLTRB(0, 440, 626, 450);
      expect(of(_duoOpenUpright, features: [fold(bounds, DisplayFeatureState.postureHalfOpened)]).tabletopFold, bounds);
      expect(of(_duoOpenUpright, features: [fold(bounds)]).tabletopFold, isNull);
    });

    test('a lone page on a large window gets a 600 pt column', () {
      expect(of(_duoOpenUpright).readable, const Rect.fromLTWH(13, 0, 600, 890));
      expect(of(_duoClosed).readable, isNull);
      expect(of(const Size(956, 440)).readable, isNull);
    });

    test('a side safe area counts against its pane, and does not move the split', () {
      const right = EdgeInsets.only(right: _column);
      const left = EdgeInsets.only(left: _column);
      for (final padding in [right, left]) {
        final duo = of(_duoFull, padding: padding);
        expect(duo.left, const Rect.fromLTRB(0, 0, 475.5, 669));
        expect(duo.right, const Rect.fromLTRB(475.5, 0, 951, 669));
        // 380 a side, 296 of it usable beside the column.
        expect(of(const Size(760, 600), padding: padding).twoPane, isFalse);
        expect(of(const Size(848, 600), padding: padding).twoPane, isTrue);
        expect(of(const Size(847, 600), padding: padding).twoPane, isFalse);
      }
      expect(of(const Size(760, 600), padding: right).readable, const Rect.fromLTWH(38, 0, 600, 600));
      expect(of(const Size(760, 600), padding: left).readable, const Rect.fromLTWH(122, 0, 600, 600));
      expect(of(const Size(669, 951), padding: right).readable, isNull, reason: '585 left');
      expect(of(_duoFull, padding: right) == of(_duoFull, padding: left), isFalse);
    });
  });

  group('panes', () {
    testWidgets('at rest Home stands beside the companion and nothing opens on its own', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      expect(_shown(tester, names), ['Home', 'Rest']);
      expect(find.text('Home has Ask Omi beside it'), findsOneWidget);
      expect(app.navigator.currentState!.canPop(), isFalse);
      await tester.tap(find.text('Rest taps 0'));
      await tester.pump();
      expect(find.text('Rest taps 1'), findsOneWidget);
    });

    testWidgets('Home, Detail, Ask Omi, a citation, and back again', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Detail']);
      expect(find.text('Home has Ask Omi beside it'), findsNothing);
      app.pushChat('Chat');
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Detail', 'Chat']);
      expect(find.text('Detail has Ask Omi beside it'), findsOneWidget);
      expect(find.byType(BackdropFilter), findsNothing, reason: 'docked chat blurs nothing');
      app.push('Cited');
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Chat', 'Cited']);
      for (final pair in [
        ['Detail', 'Chat'],
        ['Home', 'Detail'],
        ['Home', 'Rest'],
      ]) {
        app.navigator.currentState!.pop();
        await tester.pumpAndSettle();
        expect(_shown(tester, names), pair);
      }
      expect(tester.takeException(), isNull);
    }, variant: both);

    testWidgets('folding and unfolding keeps every page, its scroll offset and its draft', (tester) async {
      final app = _Harness();
      await app.pump(tester, size: _duoClosed);
      app.push('Detail');
      await tester.pumpAndSettle();
      app.pushChat('Chat');
      await tester.pumpAndSettle();
      expect(find.byType(BackdropFilter), findsOneWidget, reason: 'one pane: the sheet floats');
      await tester.tap(find.text('Chat taps 0'));
      await tester.enterText(find.byKey(const ValueKey('Chat field')), 'half a question');
      await tester.drag(find.byKey(const ValueKey('Chat list')), const Offset(0, -400));
      await tester.pumpAndSettle();
      double offset(String name) => tester
          .state<ScrollableState>(find.descendant(
            of: find.byKey(ValueKey('$name list'), skipOffstage: false),
            matching: find.byType(Scrollable, skipOffstage: false),
          ))
          .position
          .pixels;
      final scrolled = offset('Chat');
      expect(scrolled, greaterThan(300));

      for (final (size, twoPane) in [
        (_duoOpen, true),
        (_duoOpenUpright, false),
        (const Size(360, 626), false),
        (_duoOpen, true),
      ]) {
        await _resize(tester, size);
        expect(tester.takeException(), isNull, reason: '$size');
        expect(find.text('Chat taps 1').hitTestable(), findsOneWidget, reason: '$size');
        expect(find.text('half a question'), findsOneWidget, reason: '$size');
        expect(offset('Chat'), scrolled, reason: '$size');
        expect(find.text('Detail taps 0').hitTestable(), twoPane ? findsOneWidget : findsNothing, reason: '$size');
        expect(find.byType(BackdropFilter), twoPane ? findsNothing : findsOneWidget, reason: '$size');
      }
      await tester.tap(find.text('Detail taps 0'));
      await tester.pump();
      expect(find.text('Detail taps 1'), findsOneWidget);
    }, variant: both);

    testWidgets('unfolding Home at rest keeps its scroll offset and shows the companion', (tester) async {
      final app = _Harness();
      await app.pump(tester, size: _duoClosed);
      expect(find.text('Rest row 0'), findsNothing);
      expect(find.text('Home has Ask Omi beside it'), findsNothing);
      await tester.tap(find.text('Home taps 0'));
      await tester.enterText(find.byKey(const ValueKey('Home field')), 'draft');
      for (final size in [_duoOpen, _duoOpenUpright, const Size(360, 626), _duoOpen]) {
        await _resize(tester, size);
        expect(find.text('Home taps 1').hitTestable(), findsOneWidget, reason: '$size');
        expect(find.text('draft'), findsOneWidget, reason: '$size');
        expect(find.text('Rest row 0'), size == _duoOpen ? findsOneWidget : findsNothing, reason: '$size');
      }
      expect(tester.takeException(), isNull);
    });

    testWidgets('a lone page on a large window stands in a readable column', (tester) async {
      final app = _Harness();
      await app.pump(tester, size: _duoOpenUpright);
      expect(_rect(tester, 'Home'), const Rect.fromLTWH(13, 0, 600, 890));
      app.push('Detail');
      await tester.pumpAndSettle();
      expect(_rect(tester, 'Detail'), const Rect.fromLTWH(13, 0, 600, 890));
      expect(find.text('Detail width 600'), findsOneWidget);
    }, variant: both);

    testWidgets('omiPop and the back button of the leading page close that page, not the one beside it',
        (tester) async {
      final app = _Harness();
      await app.pump(tester);
      for (final close in [
        () => tester.tap(find.text('Detail close')),
        () => tester.tap(find.descendant(
              of: find.ancestor(of: find.text('Detail row 0'), matching: find.byType(Scaffold)).first,
              matching: find.byType(OmiBackButton),
            )),
      ]) {
        app.push('Detail');
        await tester.pumpAndSettle();
        app.pushChat('Chat');
        await tester.pumpAndSettle();
        await close();
        await tester.pumpAndSettle();
        expect(_shown(tester, names), ['Home', 'Chat']);
        await tester.tap(find.text('Chat close'));
        await tester.pumpAndSettle();
        expect(_shown(tester, names), ['Home', 'Rest']);
      }
    }, variant: both);

    testWidgets('a page opened from the leading pane takes the place of the one beside it', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      final results = <Object?>[];
      routeToPage(_in(tester, 'Home'), const _Step('Detail')).then((r) => results.add(r ?? 'closed'));
      await tester.pumpAndSettle();
      routeToPage(_in(tester, 'Home'), const _Step('Other'));
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Other']);
      expect(results, ['closed'], reason: 'whoever opened Detail hears that it closed');
      app.navigator.currentState!.pop();
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Rest']);
      expect(app.navigator.currentState!.canPop(), isFalse);
      expect(tester.takeException(), isNull);
    }, variant: both);

    testWidgets('unsaved edits are asked about before another page takes their pane', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      final l10n = AppLocalizations.of(_in(tester, 'Home'));
      routeToPage(_in(tester, 'Home'), const _Step('Detail', dirty: true));
      await tester.pumpAndSettle();

      routeToPage(_in(tester, 'Home'), const _Step('Other'));
      await tester.pumpAndSettle();
      await tester.tap(find.text(l10n.keepEditing));
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Detail']);

      routeToPage(_in(tester, 'Home'), const _Step('Other'));
      await tester.pumpAndSettle();
      await tester.tap(find.text(l10n.discard));
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Other']);
      expect(tester.takeException(), isNull);
    });

    testWidgets('a leading page with unsaved edits asks on its own back button', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      final l10n = AppLocalizations.of(_in(tester, 'Home'));
      routeToPage(_in(tester, 'Home'), const _Step('Detail', dirty: true));
      await tester.pumpAndSettle();
      app.pushChat('Chat');
      await tester.pumpAndSettle();
      final back = find.descendant(
        of: find.ancestor(of: find.text('Detail row 0'), matching: find.byType(Scaffold)).first,
        matching: find.byType(OmiBackButton),
      );
      await tester.tap(back);
      await tester.pumpAndSettle();
      await tester.tap(find.text(l10n.discard));
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Chat']);
    });

    testWidgets('the row that opened the page beside it is marked', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      for (final key in ['c1', 'c2']) {
        app.push('Detail', page: _Page(paneKey: key));
        await tester.pumpAndSettle();
        expect(find.text('Home opened c1'), key == 'c1' ? findsOneWidget : findsNothing);
        app.navigator.currentState!.pop();
        await tester.pumpAndSettle();
        expect(find.text('Home opened c1'), findsNothing);
      }
    });

    testWidgets('two pages that share state never stand side by side', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail', page: const _Page(paneGroup: 'conversation'));
      await tester.pumpAndSettle();
      app.push('Other', page: const _Page(paneGroup: 'conversation'));
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Other']);
      expect(_rect(tester, 'Other').center.dx, 445);
      app.navigator.currentState!.pop();
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Detail']);
    }, variant: both);

    testWidgets('a full-window page covers both panes and gives both back', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();
      for (final dialog in [false, true]) {
        app.push('Call', fullWindow: !dialog, fullscreenDialog: dialog);
        await tester.pumpAndSettle();
        expect(_shown(tester, names), ['Call']);
        expect(_rect(tester, 'Call'), Offset.zero & _duoOpen);
        app.navigator.currentState!.pop();
        await tester.pumpAndSettle();
        expect(_shown(tester, names), ['Home', 'Detail']);
      }
    }, variant: both);

    testWidgets('returning Home closes every pane; replacing the stack leaves one page', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();
      app.pushChat('Chat');
      await tester.pumpAndSettle();
      app.navigator.currentState!.popUntil((route) => route.isFirst);
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Rest']);

      app.push('Detail');
      await tester.pumpAndSettle();
      routeToPage(_in(tester, 'Home'), const _Step('Other'), replace: true);
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Other']);
      expect(find.text('Other width 890'), findsOneWidget, reason: 'without Home there are no panes');
      expect(app.panes.slotOf(ModalRoute.of(_in(tester, 'Other'))!), OmiPaneSlot.window);
      expect(tester.takeException(), isNull);
    }, variant: both);

    testWidgets('visible means on top or beside the top page', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();
      final home = _in(tester, 'Home');
      final detail = _in(tester, 'Detail');
      expect([OmiPanes.isVisible(home), OmiPanes.isVisible(detail)], [true, true]);
      app.pushChat('Chat');
      await tester.pumpAndSettle();
      expect([OmiPanes.isVisible(home), OmiPanes.isVisible(detail)], [false, true]);
      await _resize(tester, _duoClosed);
      expect(OmiPanes.isVisible(detail), isFalse);
    });

    testWidgets('omiReplace swaps the leading page and leaves the one beside it', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();
      app.pushChat('Chat');
      await tester.pumpAndSettle();
      omiReplace(_in(tester, 'Detail'), omiPageRoute<void>(builder: (_) => const _Step('Other')));
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Other', 'Chat']);
      expect(tester.takeException(), isNull);
    }, variant: both);

    testWidgets('a toast shows once, in the pane that raised it', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      for (final (name, left) in [('Home', true), ('Detail', false)]) {
        app.push('Detail');
        await tester.pumpAndSettle();
        OmiFeedback.info(_in(tester, name), 'Saved $name');
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.text('Saved $name'), findsOneWidget);
        expect(tester.getCenter(find.text('Saved $name')).dx < 445, left);
        await tester.pumpAndSettle(const Duration(seconds: 1));
        app.navigator.currentState!.pop();
        await tester.pumpAndSettle(const Duration(seconds: 5));
      }
    });

    testWidgets('the panes stop at a hinge and leave it empty', (tester) async {
      final app = _Harness();
      await app.pump(tester, features: const [
        DisplayFeature(
          bounds: Rect.fromLTRB(430, 0, 460, 626),
          type: DisplayFeatureType.hinge,
          state: DisplayFeatureState.postureFlat,
        ),
      ]);
      app.push('Detail');
      await tester.pumpAndSettle();
      expect(_rect(tester, 'Home'), const Rect.fromLTRB(0, 0, 430, 626));
      expect(_rect(tester, 'Detail'), const Rect.fromLTRB(460, 0, 890, 626));
    });

    testWidgets('right to left, Home leads from the right', (tester) async {
      final app = _Harness();
      await app.pump(tester, direction: TextDirection.rtl);
      app.push('Detail');
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Detail', 'Home']);
    }, variant: both);
  });

  group('side safe areas', () {
    void inset(WidgetTester tester, {double left = 0, double right = 0}) {
      tester.view.padding = tester.view.viewPadding = FakeViewPadding(left: left, right: right, top: 20, bottom: 20);
    }

    testWidgets('two panes keep clear of the column on either side, and turning the phone loses nothing',
        (tester) async {
      final app = _Harness();
      inset(tester, right: _column);
      await app.pump(tester, size: _duoFull);
      expect(_rect(tester, 'Home'), const Rect.fromLTRB(0, 0, 475.5, 669));
      expect(_rect(tester, 'Rest'), const Rect.fromLTRB(475.5, 0, 951 - _column, 669));
      expect(find.text('Rest width 392'), findsOneWidget);
      await tester.enterText(find.byKey(const ValueKey('Rest field')), 'draft');
      await tester.tap(find.text('Home taps 0'));

      inset(tester, left: _column);
      await tester.pumpAndSettle();
      expect(_rect(tester, 'Home'), const Rect.fromLTRB(_column, 0, 475.5, 669));
      expect(_rect(tester, 'Rest'), const Rect.fromLTRB(475.5, 0, 951, 669));
      expect(find.text('draft'), findsOneWidget);
      expect(find.text('Home taps 1'), findsOneWidget);
      app.push('Detail');
      await tester.pumpAndSettle();
      expect(_rect(tester, 'Detail'), const Rect.fromLTRB(475.5, 0, 951, 669));
      inset(tester, right: _column);
      await tester.pumpAndSettle();
      expect(_rect(tester, 'Detail'), const Rect.fromLTRB(475.5, 0, 951 - _column, 669));
      expect(tester.takeException(), isNull);
    }, variant: both);

    testWidgets('a page alone, one over the whole window and one without panes keep clear too', (tester) async {
      for (final (size, enabled) in [(_duoClosed, true), (_duoFull, true), (_duoFull, false)]) {
        final app = _Harness(enabled: enabled);
        inset(tester, right: _column);
        await app.pump(tester, size: size);
        final clear = Rect.fromLTRB(0, 0, size.width - _column, size.height);
        app.push('Call', fullWindow: true);
        await tester.pumpAndSettle();
        expect(_rect(tester, 'Call'), clear);
        expect(find.text('Call width ${clear.width.round()}'), findsOneWidget);
        app.navigator.currentState!.pop();
        await tester.pumpAndSettle();
        if (!enabled || size == _duoClosed) expect(_rect(tester, 'Home'), clear);
        await tester.pumpWidget(const SizedBox());
      }
    }, variant: both);

    testWidgets('a page swiped away uncovers the one behind it', (tester) async {
      final app = _Harness();
      inset(tester, right: _column);
      await app.pump(tester, size: _duoFull);
      app.push('Detail');
      await tester.pumpAndSettle();
      final gesture = await tester.startGesture(const Offset(480, 300));
      await gesture.moveBy(const Offset(30, 0));
      await gesture.moveBy(const Offset(300, 0));
      await tester.pump();
      expect(_rect(tester, 'Detail').left, greaterThan(600));
      expect(find.text('Rest row 0'), findsOneWidget);
      await gesture.up();
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Rest']);
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

    testWidgets('the screen edge still goes back when the column is on that side', (tester) async {
      final app = _Harness();
      inset(tester, left: _column);
      await app.pump(tester, size: _duoFull);
      app.push('Detail');
      await tester.pumpAndSettle();
      await tester.dragFrom(const Offset(5, 300), const Offset(300, 0));
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Rest']);
    }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));
  });

  group('kill switch', () {
    testWidgets('off, every page fills the window and chat floats as a blurred sheet', (tester) async {
      final app = _Harness(enabled: false);
      await app.pump(tester);
      expect(_shown(tester, names), ['Home']);
      expect(_rect(tester, 'Home'), Offset.zero & _duoOpen);
      expect(find.text('Rest row 0'), findsNothing);
      app.push('Detail');
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Detail']);
      expect(_rect(tester, 'Detail'), Offset.zero & _duoOpen);
      expect(ModalRoute.of(_in(tester, 'Detail'))!.opaque, isTrue);
      app.pushChat('Chat');
      await tester.pumpAndSettle();
      expect(find.byType(BackdropFilter), findsOneWidget);
      expect(_rect(tester, 'Chat').width, 890);
      await _resize(tester, _duoOpenUpright);
      expect(_rect(tester, 'Chat').width, 626);
    }, variant: both);

    testWidgets('flipped while running, it changes the layout and loses nothing', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();
      await tester.tap(find.text('Detail taps 0'));
      await tester.enterText(find.byKey(const ValueKey('Home field')), 'draft');
      app.enabled.value = false;
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Detail']);
      expect(find.text('Detail taps 1'), findsOneWidget);
      app.enabled.value = true;
      await tester.pumpAndSettle();
      expect(_shown(tester, names), ['Home', 'Detail']);
      expect(find.text('draft'), findsOneWidget);
      expect(tester.takeException(), isNull);
    }, variant: both);
  });

  group('sheets and dialogs', () {
    // The sheet's surface: the BottomSheet's own box also spans the space beside a narrower one.
    Rect sheet(WidgetTester tester) =>
        tester.getRect(find.descendant(of: find.byType(BottomSheet).last, matching: find.byType(Material)).first);

    void open(BuildContext context, [String name = 'Sheet']) => showOmiSheet<void>(
          context: context,
          builder: (_) => SizedBox(height: 200, width: double.infinity, child: Text('$name width')),
        );

    testWidgets('a sheet stays in the pane it was opened from, under a scrim over both', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();

      for (final (name, left) in [('Home', 0.0), ('Detail', 445.0)]) {
        open(_in(tester, name));
        await tester.pumpAndSettle();
        expect((sheet(tester).left, sheet(tester).width), (left, 445.0), reason: 'opened from $name');
        expect(sheet(tester).bottom, 626);
        expect(MediaQuery.sizeOf(_in(tester, 'Sheet')).width, 445);
        // The other pane is under the scrim: a tap there closes the sheet and reaches nothing else.
        await tester.tapAt(Offset(left == 0 ? 700 : 200, 100));
        await tester.pumpAndSettle();
        expect(find.byType(BottomSheet), findsNothing);
      }
      expect(find.text('Home taps 0'), findsOneWidget);
      expect(tester.takeException(), isNull);
    }, variant: both);

    testWidgets('a sheet opened from the resting companion, or from a sheet, keeps that pane', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      open(_in(tester, 'Rest'));
      await tester.pumpAndSettle();
      expect(sheet(tester).left, 445);
      open(_in(tester, 'Sheet'), 'Second');
      await tester.pumpAndSettle();
      expect((sheet(tester).left, sheet(tester).width), (445.0, 445.0));
      expect(tester.takeException(), isNull);
    }, variant: both);

    testWidgets('an edit sheet is placed the same way', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();
      showOmiEditSheet<void>(
        context: _in(tester, 'Detail'),
        builder: (_) => const SizedBox(height: 200, width: double.infinity),
      );
      await tester.pumpAndSettle();
      expect((sheet(tester).left, sheet(tester).width), (445.0, 445.0));
    }, variant: both);

    testWidgets('folding and rotating move an open sheet and keep what it holds', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      app.push('Detail');
      await tester.pumpAndSettle();
      showOmiSheet<void>(
        context: _in(tester, 'Detail'),
        builder: (_) => const TextField(key: ValueKey('sheet field')),
      );
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const ValueKey('sheet field')), 'kept');

      await _resize(tester, _duoClosed);
      expect((sheet(tester).left, sheet(tester).width), (0.0, 466.0), reason: 'the whole closed screen');
      expect(find.text('kept'), findsOneWidget);
      // One pane, but wider than a phone: a centred column.
      await _resize(tester, _duoOpenUpright);
      expect((sheet(tester).left, sheet(tester).width), (13.0, 600.0));
      expect(find.text('kept'), findsOneWidget);
      await _resize(tester, _duoOpen);
      expect((sheet(tester).left, sheet(tester).width), (445.0, 445.0));
      expect(find.text('kept'), findsOneWidget);
      expect(tester.takeException(), isNull);
    }, variant: both);

    testWidgets('without two panes a sheet opened any way is at most 600 wide', (tester) async {
      final app = _Harness(enabled: false);
      await app.pump(tester);
      open(_in(tester, 'Home'));
      await tester.pumpAndSettle();
      expect((sheet(tester).left, sheet(tester).width), (145.0, 600.0));
      await tester.tapAt(const Offset(60, 600));
      await tester.pumpAndSettle();
      expect(find.byType(BottomSheet), findsNothing, reason: 'the space beside it is the scrim');
      // The framework's own call, which reads the theme.
      showModalBottomSheet<void>(
        context: _in(tester, 'Home'),
        builder: (_) => const SizedBox(height: 200, width: double.infinity),
      );
      await tester.pumpAndSettle();
      expect((sheet(tester).left, sheet(tester).width), (145.0, 600.0));
    }, variant: both);

    testWidgets('an Android dialog keeps a dialog\'s width across two panes', (tester) async {
      final app = _Harness();
      await app.pump(tester);
      showDialog<void>(
        context: _in(tester, 'Home'),
        builder: (_) => OmiAlertDialog(
          title: 'Delete this?',
          message: 'A sentence long enough to fill the whole width of an unfolded phone if nothing held it back. ' * 2,
          actions: [OmiDialogAction(label: 'Delete', onPressed: () {})],
        ),
      );
      await tester.pumpAndSettle();
      final material = find.descendant(of: find.byType(AlertDialog), matching: find.byType(Material)).first;
      expect(tester.getSize(material).width, lessThanOrEqualTo(400));
    }, variant: TargetPlatformVariant.only(TargetPlatform.android));

    testWidgets('a full-width button and a page column stop at a readable width', (tester) async {
      Future<(double, double)> widths(double window) async {
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = Size(window, 626);
        await tester.pumpWidget(MaterialApp(
          theme: buildOmiTheme(),
          home: Scaffold(
            body: Column(children: [
              OmiButton(label: 'Continue', expand: true, onPressed: () {}),
              const OmiReadableWidth(child: SizedBox(key: ValueKey('column'), width: double.infinity, height: 10)),
            ]),
          ),
        ));
        final button = find.descendant(of: find.byType(OmiButton), matching: find.byType(TextButton));
        return (tester.getSize(button).width, tester.getSize(find.byKey(const ValueKey('column'))).width);
      }

      addTearDown(tester.view.reset);
      expect(await widths(890), (440.0, 480.0));
      expect(await widths(375), (375.0, 375.0), reason: 'a phone is unchanged');
    });

    testWidgets('switching text direction while two panes are open swaps their halves', (tester) async {
      final app = _Harness();
      await app.pump(tester, size: _duoOpen);
      app.push('Detail');
      await tester.pumpAndSettle();
      expect(_rect(tester, 'Home').left, 0.0);
      expect(_rect(tester, 'Detail').left, 445.0);
      await tester.pumpWidget(app.app(direction: TextDirection.rtl));
      await tester.pumpAndSettle();
      expect(_rect(tester, 'Home').left, 445.0);
      expect(_rect(tester, 'Detail').left, 0.0);
    });

    testWidgets('single-pane push and pop emit no pane-scope rebuild notifications', (tester) async {
      final app = _Harness();
      await app.pump(tester, size: _duoClosed);
      var builds = 0;
      app.navigator.currentState!.push(omiPageRoute<void>(
        builder: (_) => Builder(builder: (context) {
          OmiPanes.geometryOf(context);
          builds++;
          return const Scaffold(body: Text('Watcher'));
        }),
      ));
      await tester.pumpAndSettle();
      final afterFirstPush = builds;
      app.push('Detail');
      await tester.pumpAndSettle();
      app.navigator.currentState!.pop();
      await tester.pumpAndSettle();
      expect(builds, afterFirstPush);
    });
  });
}
