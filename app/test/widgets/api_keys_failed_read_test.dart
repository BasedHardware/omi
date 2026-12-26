import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/apps/widgets/api_keys_widget.dart';

import 'ui/ui_test_app.dart';

class _UnreachableApiEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// A page whose read failed says so and offers Try Again; it does not claim there is nothing.
void main() {
  setUpAll(() => Env.init(_UnreachableApiEnv()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('app API keys', (tester) async {
    final provider = AddAppProvider(listApiKeysServerFn: (_) async => throw Exception());
    addTearDown(provider.dispose);
    await pumpUi(
      tester,
      ChangeNotifierProvider<AddAppProvider>.value(
        value: provider,
        child: const Scaffold(body: SingleChildScrollView(child: ApiKeysWidget(appId: 'app_123'))),
      ),
    );
    await tester.pumpAndSettle();
    expect(provider.apiKeys, isEmpty);
    expect(find.text("Couldn't load API keys."), findsOneWidget);
    expect(find.text('No API keys yet'), findsNothing);
  });
}
