import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/action_items_api_contract.dart';
import 'package:omi/backend/http/api_presentation.dart';
import 'package:omi/providers/action_items_provider.dart';

import '../spine/c3_fixture.dart';
import '../support/typed_action_items_screen.dart';

void main() {
  testWidgets('a failed refresh keeps the loaded tasks and says it failed', (tester) async {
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
    expect(find.text('Something went wrong! Please try again later.'), findsNothing);

    fixture.backend.failNext('GET', '/v1/action-items', status: 503);
    final refresh = tester.widget<RefreshIndicator>(find.byType(RefreshIndicator)).onRefresh;
    await tester.runAsync(refresh);
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    expect(provider.apiViewState.phase, ApiViewPhase.error);
    expect(find.text('Synthetic saved task'), findsOneWidget);
    expect(find.byKey(const ValueKey('omi.action_items.error')), findsNothing);
    expect(find.text('Something went wrong! Please try again later.'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 10));
  });
}
