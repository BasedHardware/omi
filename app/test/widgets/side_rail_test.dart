import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/ui/ui.dart';

/// A page with a rail: its field holds what folding must not lose.
class _Page extends StatelessWidget {
  const _Page();

  @override
  Widget build(BuildContext context) => OmiSideRail(
        leave: const OmiBackButton.circled(diameter: kOmiMinTapTarget),
        actions: [
          for (var i = 0; i < 3; i++)
            OmiIconButton.filled(icon: const Icon(Icons.star), label: 'Action $i', onPressed: () {}, diameter: 44),
        ],
        foot: [
          if (OmiSideRail.shownIn(context))
            OmiRailPrimaryButton(icon: const Icon(Icons.chat), label: 'Ask', onPressed: () {}),
        ],
        child: Scaffold(
          body: Column(children: [
            Text('width ${MediaQuery.sizeOf(context).width.round()}'),
            const TextField(key: Key('draft')),
          ]),
        ),
      );
}

const _closed = Size(466, 678);
const _strip = EdgeInsets.fromLTRB(0, 0, 84, 34);

Future<void> _pump(
  WidgetTester tester, {
  Size size = _closed,
  EdgeInsets padding = _strip,
  bool enabled = true,
  TextDirection direction = TextDirection.ltr,
}) async {
  final insets = FakeViewPadding(left: padding.left, top: padding.top, right: padding.right, bottom: padding.bottom);
  tester.view
    ..physicalSize = size
    ..devicePixelRatio = 1
    ..padding = insets
    ..viewPadding = insets;
  addTearDown(tester.view.reset);
  final panes = OmiPanesController();
  _wentHome = false;
  await tester.pumpWidget(MaterialApp(
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    navigatorObservers: [panes],
    builder: (_, child) => Directionality(
      textDirection: direction,
      child: OmiPanes(
        controller: panes,
        enabled: ValueNotifier(enabled),
        railFoot: (context) => [
          if (OmiPanes.homeCovered(context))
            OmiIconButton(
              icon: const Icon(Icons.home),
              label: 'Go home',
              onPressed: () async => _wentHome = await OmiPanes.backToHome(context),
            ),
        ],
        child: child!,
      ),
    ),
    onGenerateRoute: (_) => omiPageRoute<void>(
      builder: (_) => OmiPaneHost(primary: const _Page(), companion: (_) => const SizedBox(), sideRail: true),
    ),
  ));
  await tester.pump();
}

final _ask = find.bySemanticsLabel('Ask');

void main() {
  final ios = TargetPlatformVariant.only(TargetPlatform.iOS);

  testWidgets('stands on the side the hardware puts the strip, also right to left', variant: ios, (tester) async {
    await _pump(tester);
    expect(tester.getRect(_ask).left, greaterThan(382));
    expect(tester.getRect(find.byType(Scaffold)).right, 382);

    await _pump(tester, direction: TextDirection.rtl);
    expect(tester.getRect(_ask).left, greaterThan(382));

    await _pump(tester, padding: const EdgeInsets.fromLTRB(84, 0, 0, 34));
    expect(tester.getRect(_ask).right, lessThan(84));
    expect(tester.getRect(find.byType(Scaffold)).left, 84);
  });

  testWidgets('is not there on an ordinary phone, held sideways, or with the kill switch', variant: ios,
      (tester) async {
    await _pump(tester, size: const Size(393, 852), padding: const EdgeInsets.only(top: 59, bottom: 34));
    expect(_ask, findsNothing);
    await _pump(tester, size: const Size(852, 393), padding: const EdgeInsets.fromLTRB(59, 0, 59, 21));
    expect(_ask, findsNothing);
    await _pump(tester, enabled: false);
    expect(_ask, findsNothing);
    expect(tester.getRect(find.byType(Scaffold)).right, 382, reason: 'the page still clears the clock');
  });

  testWidgets('leaves Android pages as they are', (tester) async {
    await _pump(tester);
    expect(_ask, findsNothing);
    expect(tester.getRect(find.byType(Scaffold)).right, 382);
  });

  testWidgets('the keyboard hides the foot, and folding keeps the draft', variant: ios, (tester) async {
    await _pump(tester);
    await tester.enterText(find.byKey(const Key('draft')), 'half a thought');
    tester.view.viewInsets = const FakeViewPadding(bottom: 260);
    await tester.pump();
    expect(_ask, findsNothing);
    expect(find.byType(OmiBackButton), findsOneWidget);
    tester.view
      ..viewInsets = FakeViewPadding.zero
      ..padding = const FakeViewPadding(top: 82, bottom: 20)
      ..viewPadding = const FakeViewPadding(top: 82, bottom: 20)
      ..physicalSize = const Size(669, 951);
    await tester.pump();
    expect(_ask, findsNothing);
    expect(find.text('half a thought'), findsOneWidget);
  });

  testWidgets('a tall island pushes the rail down without overflow', variant: ios, (tester) async {
    addTearDown(() => OmiRailSpace.systemItemsEnd.value = null);
    await _pump(tester);
    OmiRailSpace.systemItemsEnd.value = 470;
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(tester.getRect(find.byType(OmiBackButton)).top, 484);
    expect(tester.getRect(_ask).bottom, 678 - 20);
  });

  group('a pushed page with an OmiPageBar', () {
    final back = find.byType(OmiBackButton);
    // Found when a test runs: this finder needs its semantics.
    Finder share() => find.bySemanticsLabel('Share');
    Finder goHome() => find.bySemanticsLabel('Go home');

    testWidgets('fills the rail, and keeps its title and its words', variant: ios, (tester) async {
      await _pump(tester);
      await _open(tester, const _Pushed());
      expect(tester.getRect(back).left, greaterThan(382));
      expect(tester.getRect(share()).top, greaterThan(tester.getRect(back).bottom));
      expect(tester.getRect(goHome()).bottom, 678 - 20);
      expect(tester.getRect(find.text('Title')).right, lessThan(382));
      expect(tester.getRect(find.text('Save')).right, lessThan(382));

      await tester.tap(back);
      await tester.pumpAndSettle();
      expect(find.text('Title'), findsNothing);
    });

    testWidgets('shows what its bar shows now', variant: ios, (tester) async {
      await _pump(tester);
      await _open(tester, const _Pushed());
      await tester.tap(find.text('Save'));
      await tester.pumpAndSettle();
      expect(share(), findsNothing);
      expect(back, findsOneWidget);
    });

    testWidgets('has an ordinary bar without the strip', variant: ios, (tester) async {
      const phone = EdgeInsets.only(top: 59, bottom: 34);
      await _pump(tester, size: const Size(393, 852), padding: phone);
      await _open(tester, const _Pushed());
      expect(goHome(), findsNothing);
      for (final control in [back, share(), find.text('Title')]) {
        expect(find.descendant(of: find.byType(AppBar), matching: control), findsOneWidget);
      }
      final bar = tester.widget<AppBar>(find.byType(AppBar));
      expect(bar.automaticallyImplyLeading, isTrue);
      expect(bar.centerTitle, isNull);
    });

    testWidgets('one step of a flow has only Back', variant: ios, (tester) async {
      await _pump(tester);
      await _open(tester, const _Pushed(isStep: true));
      expect(tester.getRect(back).left, greaterThan(382));
      expect(goHome(), findsNothing);
    });

    testWidgets('goes home from two pages deep', variant: ios, (tester) async {
      await _pump(tester);
      await _open(tester, const _Pushed());
      await _open(tester, const _Pushed());
      await tester.tap(goHome());
      await tester.pumpAndSettle();
      expect(find.text('Title', skipOffstage: false), findsNothing);
      expect(_wentHome, isTrue);
    });

    testWidgets('asks before it leaves edits behind, also on a page below', variant: ios, (tester) async {
      await _pump(tester);
      await _open(tester, const _Pushed(dirty: true));
      await _open(tester, const _Pushed());
      await tester.tap(goHome());
      await tester.pumpAndSettle();
      final l10n = AppLocalizations.of(tester.element(find.text('Title')));
      await tester.tap(find.text(l10n.keepEditing));
      await tester.pumpAndSettle();
      expect(_wentHome, isFalse);
      expect(find.text('Title', skipOffstage: false), findsOneWidget);

      await tester.tap(goHome());
      await tester.pumpAndSettle();
      await tester.tap(find.text(l10n.discard));
      await tester.pumpAndSettle();
      expect(_wentHome, isTrue);
      expect(find.text('Title', skipOffstage: false), findsNothing);
    });

    testWidgets('folding keeps its draft and moves its controls', variant: ios, (tester) async {
      await _pump(tester);
      await _open(tester, const _Pushed());
      await tester.enterText(find.byKey(const Key('pushed draft')), 'half a thought');
      _unfold(tester);
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.text('half a thought'), findsOneWidget);
      // Beside the strip still, with Home in sight in the other pane.
      expect(tester.getRect(back).left, greaterThan(951 - 84));
      expect(goHome(), findsNothing);
    });

    testWidgets('opens on an unfolded screen without a layout error', variant: ios, (tester) async {
      await _pump(tester, size: const Size(951, 669), padding: const EdgeInsets.fromLTRB(0, 20, 84, 20));
      _push(tester, const _Pushed());
      for (var i = 0; i < 30; i++) {
        await tester.pump(const Duration(milliseconds: 16));
        expect(tester.takeException(), isNull, reason: 'frame $i');
      }
    });
  });
}

bool _wentHome = false;

class _Pushed extends StatefulWidget {
  const _Pushed({this.isStep = false, this.dirty = false});

  final bool isStep;
  final bool dirty;

  @override
  State<_Pushed> createState() => _PushedState();
}

class _PushedState extends State<_Pushed> {
  bool _saved = false;

  @override
  Widget build(BuildContext context) => OmiUnsavedChangesGuard(
        isDirty: widget.dirty,
        child: Scaffold(
          appBar: OmiPageBar(
            isStep: widget.isStep,
            leading: const OmiBackButton(),
            title: const Text('Title'),
            actions: [
              if (!_saved) OmiIconButton(icon: const Icon(Icons.share), label: 'Share', onPressed: () {}),
              TextButton(onPressed: () => setState(() => _saved = true), child: const Text('Save')),
            ],
          ),
          body: const TextField(key: Key('pushed draft')),
        ),
      );
}

void _push(WidgetTester tester, Widget page) {
  final from = find.byType(_Pushed).evaluate().lastOrNull ?? tester.element(find.byType(_Page));
  unawaited(OmiPanes.push<void>(from, omiPageRoute<void>(builder: (_) => page)));
}

Future<void> _open(WidgetTester tester, Widget page) async {
  _push(tester, page);
  await tester.pumpAndSettle();
}

void _unfold(WidgetTester tester) => tester.view
  ..physicalSize = const Size(951, 669)
  ..padding = const FakeViewPadding(top: 20, right: 84, bottom: 20)
  ..viewPadding = const FakeViewPadding(top: 20, right: 84, bottom: 20);
