import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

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
  await tester.pumpWidget(MaterialApp(
    navigatorObservers: [panes],
    builder: (_, child) => Directionality(
      textDirection: direction,
      child: OmiPanes(controller: panes, enabled: ValueNotifier(enabled), child: child!),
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
    expect(tester.getRect(_ask).bottom, 678 - 34);
  });
}
