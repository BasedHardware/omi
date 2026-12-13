import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/utils/analytics/rage_click_context_tracker.dart';

const _name = 'Jane Example';
const _email = 'jane.example@example.com';

/// A screen whose title, button, labelled control and tooltip all show a
/// person's name and email, like the Settings header and conversation titles.
Widget _personalScreen(void Function(String target) onTarget) {
  return RageClickContextTracker(
    onContext: ({required target}) => onTarget(target),
    child: MaterialApp(
      home: Scaffold(
        appBar: AppBar(title: const Text('$_name $_email')),
        body: Column(children: [
          ElevatedButton(onPressed: () {}, child: const Text('Share with $_email')),
          Semantics(
            label: '$_name profile',
            button: true,
            child: GestureDetector(onTap: () {}, child: const Text('Profile')),
          ),
          IconButton(onPressed: () {}, tooltip: 'Message $_name', icon: const Icon(Icons.more_horiz)),
          GestureDetector(onTap: () {}, child: const Text('Lunch with $_name')),
          Semantics(identifier: _email, child: GestureDetector(onTap: () {}, child: const Text('Mail'))),
          const Expanded(child: Text('$_name $_email')),
        ]),
      ),
    ),
  );
}

Future<List<String>> _tapEverything(WidgetTester tester) async {
  final targets = <String>[];
  await tester.pumpWidget(_personalScreen(targets.add));
  await tester.pumpAndSettle();

  await tester.tap(find.text('$_name $_email').first); // the title
  await tester.tap(find.text('Share with $_email'));
  await tester.tap(find.text('Profile'));
  await tester.tap(find.byType(IconButton));
  await tester.tap(find.text('Lunch with $_name'));
  await tester.tap(find.text('Mail'));
  await tester.tap(find.text('$_name $_email').last); // plain body text
  return targets;
}

void _expectOnlyCodeNames(List<String> targets) {
  expect(targets, [
    'unlabeled_surface', // title text is not a control
    'button',
    'button', // the label is never read, only the role
    'button', // nor the tooltip
    'tap_target',
    'tap_target', // nor a Semantics identifier
    'unlabeled_surface',
  ]);
  for (final target in targets) {
    expect(target, isNot(contains('@')));
    expect(target.toLowerCase(), isNot(contains('jane')));
  }
}

void main() {
  testWidgets('sends only control roles, never on-screen names or emails', (tester) async {
    _expectOnlyCodeNames(await _tapEverything(tester));
  });

  testWidgets('the same with semantics off, as production iOS runs', (tester) async {
    _expectOnlyCodeNames(await _tapEverything(tester));
    expect(tester.binding.semanticsEnabled, isFalse);
  }, semanticsEnabled: false);

  testWidgets('closing a route puts back the page name recorded for the route beneath', (tester) async {
    String? current;
    final restored = <String>[];
    final navigator = GlobalKey<NavigatorState>();
    await tester.pumpWidget(MaterialApp(
      navigatorKey: navigator,
      navigatorObservers: [ScreenContextObserver(current: () => current, restore: restored.add)],
      home: const Text('Home'),
    ));

    // pageOpened('Settings') runs just before the push, as in settings_destinations.dart.
    current = 'Settings';
    navigator.currentState!.push(MaterialPageRoute<void>(builder: (_) => const Text('Settings page')));
    await tester.pumpAndSettle();
    // A page that names nothing keeps the page beneath it.
    navigator.currentState!.push(MaterialPageRoute<void>(builder: (_) => const Text('Profile page')));
    await tester.pumpAndSettle();
    current = 'Profile Change Name';
    showDialog<void>(context: navigator.currentContext!, builder: (_) => const Text('Dialog'));
    await tester.pumpAndSettle();

    navigator.currentState!.pop(); // dialog
    await tester.pumpAndSettle();
    navigator.currentState!.pop(); // Profile
    await tester.pumpAndSettle();
    navigator.currentState!.pop(); // Settings, back to Home, which no page name covered
    await tester.pumpAndSettle();

    expect(restored, ['Settings', 'Settings', 'unnamed_screen']);
  });
}
