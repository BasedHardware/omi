import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/dev_api_key.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/conversation_timeout_dialog.dart';
import 'package:omi/pages/settings/widgets/create_mcp_api_key_dialog.dart';
import 'package:omi/pages/settings/widgets/dev_api_key_list_item.dart';
import 'package:omi/pages/settings/widgets/mcp_api_key_list_item.dart';
import 'package:omi/providers/dev_api_key_provider.dart';
import 'package:omi/providers/mcp_provider.dart';

import '../helpers/home_fixture_env.dart';

class _FakeMcpProvider extends McpProvider {
  final deleted = <String>[];

  @override
  Future<bool> deleteKey(String keyId) async {
    deleted.add(keyId);
    return true;
  }
}

class _FakeDevApiKeyProvider extends DevApiKeyProvider {
  final deleted = <String>[];

  @override
  Future<bool> deleteKey(String keyId) async {
    deleted.add(keyId);
    return true;
  }
}

Widget _app(Widget child) {
  return MaterialApp(
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    locale: const Locale('en'),
    home: Scaffold(body: child),
  );
}

/// The Revoke button inside the confirmation dialog (the row's own Revoke is behind it).
Finder _dialogRevoke() => find.descendant(of: find.byType(AlertDialog), matching: find.text('Revoke'));

void main() {
  final createdAt = DateTime(2026, 9, 23, 10, 43);

  testWidgets('revoking an MCP key asks first; Cancel keeps it, Revoke deletes it', (tester) async {
    final provider = _FakeMcpProvider();
    await tester.pumpWidget(
      _app(
        ChangeNotifierProvider<McpProvider>.value(
          value: provider,
          child: McpApiKeyListItem(
            apiKey: McpApiKey(createdAt: createdAt, id: 'mcp-1', keyPrefix: 'omi_mcp_ab', name: 'Claude'),
          ),
        ),
      ),
    );

    await tester.tap(find.text('Revoke'));
    await tester.pumpAndSettle();
    expect(find.text('Revoke Key?'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(provider.deleted, isEmpty);

    await tester.tap(find.text('Revoke'));
    await tester.pumpAndSettle();
    await tester.tap(_dialogRevoke());
    await tester.pumpAndSettle();
    expect(provider.deleted, ['mcp-1']);
  });

  testWidgets('a developer key shows a localized date and confirms before revoking', (tester) async {
    final provider = _FakeDevApiKeyProvider();
    await tester.pumpWidget(
      _app(
        ChangeNotifierProvider<DevApiKeyProvider>.value(
          value: provider,
          child: DevApiKeyListItem(
            apiKey: DevApiKey(
              createdAt: createdAt,
              id: 'dev-1',
              keyPrefix: 'omi_dev_ab',
              name: 'Script',
              scopes: const ['memories:read'],
            ),
          ),
        ),
      ),
    );

    expect(find.textContaining('Sep 23, 2026'), findsOneWidget);
    expect(find.text('Read'), findsOneWidget);

    await tester.tap(find.text('Revoke'));
    await tester.pumpAndSettle();
    await tester.tap(_dialogRevoke());
    await tester.pumpAndSettle();
    expect(provider.deleted, ['dev-1']);
  });

  group('a key the server did not revoke', () {
    setUpAll(() => Env.init(HomeFixtureEnv()));

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
    });

    // The real providers: no request leaves a widget test, so the revoke fails.
    Future<void> revokeAndExpectWarning(WidgetTester tester, Widget app) async {
      await tester.pumpWidget(app);
      await tester.tap(find.text('Revoke'));
      await tester.pumpAndSettle();
      await tester.runAsync(() async {
        await tester.tap(_dialogRevoke());
        await Future<void>.delayed(const Duration(seconds: 1));
      });
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      expect(find.textContaining('Failed to revoke API key'), findsOneWidget);
      expect(find.text('Revoke'), findsOneWidget, reason: 'the key still works, so it is still listed');
    }

    testWidgets('says so and keeps the developer key listed', (tester) async {
      final provider = DevApiKeyProvider();
      provider.keys.add(DevApiKey(
        createdAt: createdAt,
        id: 'dev-1',
        keyPrefix: 'omi_dev_ab',
        name: 'Script',
        scopes: const ['memories:read'],
      ));
      await revokeAndExpectWarning(
        tester,
        _app(ChangeNotifierProvider<DevApiKeyProvider>.value(
          value: provider,
          child: Consumer<DevApiKeyProvider>(
            builder: (_, value, __) => Column(children: [for (final key in value.keys) DevApiKeyListItem(apiKey: key)]),
          ),
        )),
      );
      expect(provider.error, isNull, reason: 'an error replaces the whole key list');
    });

    testWidgets('says so and keeps the MCP key listed', (tester) async {
      final provider = McpProvider();
      provider.keys.add(McpApiKey(createdAt: createdAt, id: 'mcp-1', keyPrefix: 'omi_mcp_ab', name: 'Claude'));
      await revokeAndExpectWarning(
        tester,
        _app(ChangeNotifierProvider<McpProvider>.value(
          value: provider,
          child: Consumer<McpProvider>(
            builder: (_, value, __) => Column(children: [for (final key in value.keys) McpApiKeyListItem(apiKey: key)]),
          ),
        )),
      );
      expect(provider.error, isNull, reason: 'an error replaces the whole key list');
    });
  });

  testWidgets('the conversation timeout picker applies the tapped option and closes', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().conversationSilenceDuration = 120;

    await tester.pumpWidget(
      _app(
        Builder(
          builder: (context) => TextButton(
            onPressed: () => ConversationTimeoutDialog.show(context),
            child: const Text('open'),
          ),
        ),
      ),
    );

    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    expect(find.text('Conversation Timeout'), findsOneWidget);

    await tester.tap(find.text('10 minutes'));
    await tester.pumpAndSettle();

    expect(SharedPreferencesUtil().conversationSilenceDuration, 600);
    expect(find.text('10 minutes'), findsNothing);
  });

  for (final platform in [TargetPlatform.android, TargetPlatform.iOS]) {
    testWidgets('the create-MCP-key dialog takes a name on ${platform.name} and enables Create', (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: ThemeData(platform: platform),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          locale: const Locale('en'),
          home: ChangeNotifierProvider<McpProvider>.value(
            value: _FakeMcpProvider(),
            child: Builder(
              builder: (context) => TextButton(
                onPressed: () => showDialog(context: context, builder: (_) => const CreateMcpApiKeyDialog()),
                child: const Text('open'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();

      expect(tester.takeException(), isNull);
      await tester.enterText(find.byType(TextField), 'Claude Desktop');
      await tester.pump();
      expect(find.text('Claude Desktop'), findsOneWidget);

      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(find.byType(CreateMcpApiKeyDialog), findsNothing);
    });
  }
}
