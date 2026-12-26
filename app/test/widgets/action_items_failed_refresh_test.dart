import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/action_items_api_contract.dart';
import 'package:omi/backend/http/api_presentation.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/action_items_provider.dart';

import '../../integration_test/support/task_delivery_fixture.dart';
import '../helpers/real_fonts.dart';
import '../spine/c3_fixture.dart';
import '../support/typed_action_items_screen.dart';

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    Env.overrideApiBaseUrl('http://127.0.0.1:18965/');
  });
  tearDown(Env.clearApiBaseUrlOverrideForTesting);

  testWidgets('a failed refresh keeps the loaded tasks and says it failed', (tester) async {
    tester.view
      ..physicalSize = const Size(430, 932)
      ..devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final fixture = await tester.runAsync(C3Fixture.start);
    addTearDown(fixture!.close);
    fixture.backend.actionItems.add({'id': 'saved', 'description': 'Synthetic saved task', 'completed': false});
    late final ActionItemsProvider provider;
    final screen = await tester.runAsync(() async {
      provider = composeTypedActionItemsProvider(
        ActionItemsApi(baseUrl: fixture.backend.baseUrl, send: fixture.send),
      );
      final widget = await buildTypedActionItemsScreen(provider);
      await provider.ensureLoaded();
      await pumpEventQueue();
      return widget;
    });
    addTearDown(provider.dispose);
    await tester.pumpWidget(screen!);
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Synthetic saved task'), findsOneWidget);

    // The app's own refresh fails without a word: the tasks stay and nobody asked.
    fixture.backend.failNext('GET', '/v1/action-items', status: 503);
    await tester.runAsync(provider.forceRefreshActionItems);
    await tester.pump(const Duration(seconds: 1));
    expect(provider.apiViewState.phase, ApiViewPhase.error);
    expect(find.text('Synthetic saved task'), findsOneWidget);
    expect(find.text("Couldn't refresh."), findsNothing);

    fixture.backend.failNext('GET', '/v1/action-items', status: 503);
    final refresh = tester.widget<RefreshIndicator>(find.byType(RefreshIndicator)).onRefresh;
    await tester.runAsync(refresh);
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    expect(provider.apiViewState.phase, ApiViewPhase.error);
    expect(find.text('Synthetic saved task'), findsOneWidget);
    expect(find.byKey(const ValueKey('omi.action_items.error')), findsNothing);
    // Short words, so the message and its Try Again share one line.
    final message = tester.getRect(find.text("Couldn't refresh."));
    final retry = tester.getRect(find.text('Try Again'));
    expect((message.center.dy - retry.center.dy).abs(), lessThan(2));
    expect(find.byIcon(Icons.error_rounded), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('a first load that failed says so once, and Try Again reloads the tasks and Review', (tester) async {
    final fixture = TaskDeliveryFixture();
    var down = true;
    final provider = createProductionActionItemsProvider(
      send: (request) async => down ? fixture.response({}, 503) : await fixture.send(request),
    );
    addTearDown(provider.dispose);
    final screen = await buildTypedActionItemsScreen(provider);
    await provider.ensureLoaded();
    await tester.pumpWidget(screen);
    await tester.pumpAndSettle();
    expect(provider.suggestions!.loadProblem, isNotNull);
    expect(find.text("Couldn't load your tasks."), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget);
    expect(find.byIcon(Icons.error_outline), findsNothing);
    expect(find.byKey(const ValueKey('task_suggestions')), findsNothing);

    down = false;
    await tester.tap(find.byKey(const ValueKey('omi.action_items.retry')));
    await tester.pumpAndSettle();
    expect(find.text("Couldn't load your tasks."), findsNothing);
    expect(find.byKey(const ValueKey('task_suggestions')), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 1));
  });

  testWidgets('when only Review fails, the tasks show and nothing mentions Review', (tester) async {
    final fixture = TaskDeliveryFixture()..accepted = true;
    final provider = createProductionActionItemsProvider(
      send: (request) async =>
          Uri.parse(request.url).path == '/v1/candidates' ? fixture.response({}, 503) : await fixture.send(request),
    );
    addTearDown(provider.dispose);
    final screen = await buildTypedActionItemsScreen(provider);
    await provider.ensureLoaded();
    await tester.pumpWidget(screen);
    await tester.pumpAndSettle();
    expect(provider.suggestions!.loadProblem, isNotNull);
    expect(find.text(TaskDeliveryFixture.description), findsOneWidget);
    expect(find.byKey(const ValueKey('task_suggestions')), findsNothing);
    expect(find.text('Try Again'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 1));
  });
}
