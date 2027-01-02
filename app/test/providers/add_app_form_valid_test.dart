import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/app.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';

// Titles are what the server sends, so nothing may compare them with ids.
AppCapability _capability(String id) =>
    AppCapability(id: id, title: const {'chat': 'Chat', 'memories': 'Conversations'}[id] ?? 'External Integration');

void main() {
  Future<AddAppProvider> pump(WidgetTester tester, List<String> capabilities) async {
    final provider = AddAppProvider()
      ..selectedCapabilities = capabilities.map(_capability).toList()
      ..imageUrl = 'https://img/logo.png'
      ..appCategory = 'other';
    addTearDown(provider.dispose);
    await tester.pumpWidget(MaterialApp(
      home: Form(
        key: provider.formKey,
        child: Column(children: [
          Form(key: provider.metadataKey, child: const SizedBox()),
          Form(key: provider.externalIntegrationKey, child: const SizedBox()),
        ]),
      ),
    ));
    return provider;
  }

  for (final order in [
    ['external_integration', 'chat'],
    ['chat', 'external_integration'],
  ]) {
    testWidgets('Submit waits for every capability, chosen in the order $order', (tester) async {
      final provider = await pump(tester, order);
      provider.chatPromptController.text = 'Be brief';
      expect(provider.isFormValid(), isFalse, reason: 'the integration has no trigger and no action');
      provider.triggerEvent = 'memory_creation';
      expect(provider.isFormValid(), isTrue);
      provider.chatPromptController.text = '';
      expect(provider.isFormValid(), isFalse);
    });
  }

  testWidgets('an integration that only takes actions is complete', (tester) async {
    final provider = await pump(tester, ['external_integration']);
    provider.actions = [
      {'action': 'create_conversation'},
    ];
    provider.sourceCodeUrlController.text = 'https://example.com/source';
    expect(provider.isFormValid(), isTrue);
    expect(provider.validateForm(), isTrue);
  });

  testWidgets('an integration that only has chat tools is complete', (tester) async {
    final provider = await pump(tester, ['external_integration']);
    provider.sourceCodeUrlController.text = 'https://example.com/source';
    expect(provider.isFormValid(), isFalse);
    provider.chatToolsManifestUrlController.text = 'https://example.com/omi-tools.json';
    expect(provider.isFormValid(), isTrue);
    expect(provider.validateForm(), isTrue);
  });

  group('setup steps sent with an edit', () {
    final loaded = [
      AuthStep(name: 'Connect account', url: 'https://a'),
      AuthStep(name: 'Pick a project', url: 'https://b'),
    ];

    test('keep their names and the steps the form does not show', () {
      expect(authStepsToSend(loaded, url: 'https://a', appName: 'App'), [
        {'url': 'https://a', 'name': 'Connect account'},
        {'url': 'https://b', 'name': 'Pick a project'},
      ]);
      expect(authStepsToSend(loaded, url: 'https://new', appName: 'App').first,
          {'url': 'https://new', 'name': 'Connect account'});
    });

    test('a first step is named after the app, and no address means no step', () {
      expect(authStepsToSend(const [], url: 'https://a', appName: 'App'), [
        {'url': 'https://a', 'name': 'Setup App'},
      ]);
      expect(authStepsToSend(const [], url: '', appName: 'App'), isEmpty);
    });
  });
}
