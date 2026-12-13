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

  testWidgets('closing a route puts back the name saved for the page now on top', (tester) async {
    final current = ValueNotifier<String?>(null);
    final restored = <String>[];
    final navigator = GlobalKey<NavigatorState>();
    final observer = ScreenContextObserver(current: current, restore: (name) => restored.add(current.value = name));
    await tester
        .pumpWidget(MaterialApp(navigatorKey: navigator, navigatorObservers: [observer], home: const Text('Home')));
    Future<void> open(String? name, Route<void> route, {bool nameAfterOpen = false}) async {
      if (!nameAfterOpen && name != null) current.value = name; // pageOpened just before the push
      navigator.currentState!.push(route);
      if (nameAfterOpen) current.value = name; // pageOpened in initState / build
      await tester.pumpAndSettle();
    }

    Future<void> back() async {
      navigator.currentState!.pop();
      await tester.pumpAndSettle();
    }

    current.value = 'Tasks'; // a Home tab: no route opens
    await tester.pump();
    await open('Settings', MaterialPageRoute<void>(builder: (_) => const Text('Settings page')));
    await open(null, MaterialPageRoute<void>(builder: (_) => const Text('Profile page'))); // names nothing
    await open('Referral Program', MaterialPageRoute<void>(builder: (_) => const Text('Referral')),
        nameAfterOpen: true);
    await open('Profile Change Name',
        DialogRoute<void>(context: navigator.currentContext!, builder: (_) => const Text('Dialog')));

    await back(); // dialog
    await back(); // Referral
    await back(); // Profile
    await back(); // Settings
    expect(restored, ['Referral Program', 'Settings', 'Settings', 'Tasks']);

    await open('Search', MaterialPageRoute<void>(builder: (_) => const Text('Search page')));
    navigator.currentState!
        .pushAndRemoveUntil(MaterialPageRoute<void>(builder: (_) => const Text('Sign in')), (_) => false);
    await tester.pumpAndSettle();
    current.value = null; // sign-out reset
    await open(null, MaterialPageRoute<void>(builder: (_) => const Text('Onboarding step')));
    await back();
    expect(restored.last, 'unnamed_screen');
  });
}
