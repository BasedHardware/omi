import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/connect_agent/agent_page.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';

import '../../../support/test_browser.dart';
import 'connect_agent_fixture.dart';

/// Connecting and disconnecting agents from Integrations and More Agents.
void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'u1'});
    await SharedPreferencesUtil.init();
  });

  Future<FakeAgentBackend> pumpPage(WidgetTester tester, FakeAgentBackend backend, {ConnectableAgent? start}) async {
    useTallViewport(tester);
    await tester.pumpWidget(connectAgentHost(IntegrationsPage(service: backend.service(), start: start)));
    await settle(tester);
    return backend;
  }

  Finder row(String id) => find.byKey(ValueKey('connect_agent_$id'));

  Finder inRow(String id, String text) => find.descendant(of: row(id), matching: find.text(text));

  Future<void> tap(WidgetTester tester, Finder finder) async {
    await tester.tap(finder);
    await settle(tester);
  }

  Future<void> tapKey(WidgetTester tester, String key) => tap(tester, find.byKey(ValueKey(key)));

  Future<void> openMore(WidgetTester tester) => tapKey(tester, 'more_agents');

  Future<void> closeSheet(WidgetTester tester) => tester.tapAt(const Offset(195, 10)).then((_) => settle(tester));

  TestBrowser browser() {
    final browser = TestBrowser()..install();
    addTearDown(browser.dispose);
    return browser;
  }

  testWidgets('connected agents come first, then the most used; the rest is in More Agents', (tester) async {
    await pumpPage(tester, FakeAgentBackend(chatGptConnected: true, keys: {'Instinct': null}));
    final order = [
      row('chatgpt'),
      row('instinct'),
      row('claude'),
      row('muse'),
      find.byKey(const ValueKey('more_agents'))
    ];
    final tops = [for (final item in order) tester.getTopLeft(item).dy];
    expect(tops, [...tops]..sort());
    expect(inRow('chatgpt', 'Connected'), findsOneWidget);
    // Its key was never used: the prompt has not been run yet.
    expect(inRow('instinct', 'Waiting to connect'), findsOneWidget);
    expect(inRow('claude', 'Connect'), findsOneWidget);
    expect(inRow('muse', 'Connect'), findsOneWidget);
    expect(find.text('Hermes'), findsNothing);
    expect(find.text('Agents'), findsOneWidget);
    expect(find.text('Apps'), findsOneWidget);

    await openMore(tester);
    for (final id in ['grokBot', 'dot', 'duet', 'hermes', 'instinct', 'openClaw', 'add']) {
      expect(row(id), findsOneWidget, reason: id);
    }
    // Dot answers through ChatGPT, Duet through Claude.
    expect(inRow('dot', 'Connected'), findsOneWidget);
    expect(inRow('duet', 'Connect'), findsOneWidget);
  });

  testWidgets('an agent opens its setup, and closing that returns to the list', (tester) async {
    await pumpPage(tester, FakeAgentBackend());
    await openMore(tester);
    await tap(tester, row('instinct'));
    expect(find.text('Connect Instinct'), findsOneWidget);
    expect(find.byKey(const ValueKey('agent_key_copy_prompt')), findsOneWidget);
    await closeSheet(tester);
    expect(find.byKey(const ValueKey('agent_key_copy_prompt')), findsNothing);
    expect(row('instinct'), findsOneWidget);
  });

  testWidgets('a caller that knows the agent lands on its setup', (tester) async {
    await pumpPage(tester, FakeAgentBackend(), start: KeyAgent.listed(ComputerAgent.openClaw));
    expect(find.text('Connect OpenClaw'), findsOneWidget);
  });

  testWidgets('a failed load says so, keeps the apps and retries', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(failLoad: true));
    expect(find.text("Couldn't load your connections."), findsOneWidget);
    expect(find.byKey(const ValueKey('more_apps')), findsOneWidget);
    backend.failLoad = false;
    await tap(tester, find.text('Try Again'));
    expect(row('chatgpt'), findsOneWidget);
  });

  testWidgets('opening an agent sheet makes nothing; Copy Prompt makes one key and copies the link', (tester) async {
    final copied = captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await openMore(tester);
    await tap(tester, row('instinct'));
    expect(backend.created, isEmpty);

    await tapKey(tester, 'agent_key_copy_prompt');
    expect(backend.created, ['Instinct (Omi app)']);
    expect(find.text('Key “Instinct (Omi app)” created'), findsOneWidget);
    expect(copied.single, contains(fakeAgentLink));
    expect(copied.single, isNot(contains('omi_mcp_secret')));

    // Copying again reuses the same key and link.
    await tapKey(tester, 'agent_key_copy_prompt');
    expect(backend.created, ['Instinct (Omi app)']);
    expect(copied, hasLength(2));

    // A new link adds a key and leaves the old one working until the agent uses the new one.
    await tapKey(tester, 'agent_key_new_link');
    expect(backend.created, ['Instinct (Omi app)', 'Instinct (Omi app)']);
    expect(backend.revokedKeys, isEmpty);
    expect(backend.keys.keys, ['key-new-1', 'key-new-2']);
  });

  testWidgets('the sheet closes by itself once the agent has used its key', (tester) async {
    captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await openMore(tester);
    await tap(tester, row('instinct'));
    await tapKey(tester, 'agent_key_copy_prompt');
    backend.useKey('key-new-1', DateTime.utc(2026, 10, 17));
    await tester.pump(const Duration(seconds: 5));
    await settle(tester);
    expect(find.byKey(const ValueKey('agent_key_copy_prompt')), findsNothing);
    expect(find.text('Connected to Instinct'), findsOneWidget);
    expect(inRow('instinct', 'Connected'), findsOneWidget);
  });

  testWidgets('it stops looking while Omi is in the background and goes on when it is back', (tester) async {
    captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await openMore(tester);
    await tap(tester, row('instinct'));
    await tapKey(tester, 'agent_key_copy_prompt');
    addTearDown(() => tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed));
    for (final state in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await settle(tester);
    final loads = backend.loads;
    await tester.pump(const Duration(minutes: 10));
    expect(backend.loads, loads);

    for (final state in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await settle(tester);
    backend.useKey('key-new-1', DateTime.utc(2026, 10, 17));
    await tester.pump(const Duration(seconds: 5));
    await settle(tester);
    expect(find.text('Connected to Instinct'), findsOneWidget);
  });

  testWidgets('the old key goes once the agent has used the newer one, not before', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(keys: {'Instinct': DateTime.utc(2026, 10, 15)}));
    await tap(tester, row('instinct'));
    captureClipboard(tester);
    await tapKey(tester, 'agent_key_reconnect');
    await tapKey(tester, 'agent_key_copy_prompt');
    expect(backend.created, ['Instinct (Omi app)']);
    await closeSheet(tester);
    // The agent has not used the new key: the working one stays and the page still says active.
    expect(backend.revokedKeys, isEmpty);
    expect(find.textContaining('Last used'), findsOneWidget);

    backend.useKey('key-new-1', DateTime.utc(2026, 10, 17));
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await settle(tester);
    expect(backend.revokedKeys, ['key-Instinct']);
    expect(backend.keys.keys, ['key-new-1']);
  });

  testWidgets('any number of unlisted agents can be added by name', (tester) async {
    captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await openMore(tester);
    for (final name in ['Codex', 'My Assistant']) {
      await tap(tester, row('add'));
      await tester.enterText(find.byKey(const ValueKey('add_agent_name')), name);
      await tapKey(tester, 'add_agent_continue');
      expect(find.text('Connect $name'), findsOneWidget);
      await tapKey(tester, 'agent_key_copy_prompt');
      await closeSheet(tester);
    }
    expect(backend.created, ['Codex (Omi app)', 'My Assistant (Omi app)']);
    expect(backend.revokedKeys, isEmpty);
    expect(inRow('custom_codex', 'Waiting to connect'), findsOneWidget);
    expect(inRow('custom_my assistant', 'Waiting to connect'), findsOneWidget);
  });

  testWidgets('an agent name already in use is refused; a listed name opens that agent', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(keys: {'Codex': null}));
    await openMore(tester);
    await tap(tester, row('add'));
    await tester.enterText(find.byKey(const ValueKey('add_agent_name')), ' codex ');
    await tapKey(tester, 'add_agent_continue');
    expect(find.textContaining('You already connected an agent called codex'), findsOneWidget);

    await tester.enterText(find.byKey(const ValueKey('add_agent_name')), 'hermes');
    await tapKey(tester, 'add_agent_continue');
    expect(find.text('Connect Hermes'), findsOneWidget);
    expect(backend.created, isEmpty);
  });

  testWidgets('typing Muse opens its setup: one prompt for its sign-in and the button', (tester) async {
    final copied = captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await openMore(tester);
    await tap(tester, row('add'));
    await tester.enterText(find.byKey(const ValueKey('add_agent_name')), 'Muse');
    await tapKey(tester, 'add_agent_continue');
    expect(find.text('Connect Muse'), findsOneWidget);
    expect(find.text('Paste the prompt into Muse'), findsOneWidget);
    expect(backend.created, isEmpty);
    await tapKey(tester, 'agent_key_copy_prompt');
    await tapKey(tester, 'connect_muse_copy_client_id');
    expect(backend.created, ['Muse (Omi app)']);
    expect(copied.first, contains('Client ID: meta-muse'));
    expect(copied.first, contains('https://api.omi.me/v1/mcp'));
    expect(copied.first, contains(fakeAgentLink));
    expect(copied.first, contains('https://api.omi.me/v1/mcp/voice-inbox/guide'));
    expect(copied.last, 'meta-muse');
  });

  testWidgets('Muse that signed in already is asked for the button alone', (tester) async {
    final copied = captureClipboard(tester);
    await pumpPage(tester, FakeAgentBackend(museConnected: true));
    expect(inRow('muse', 'Connected'), findsOneWidget);
    await tap(tester, row('muse'));
    await tapKey(tester, 'pendant_button_set_up');
    expect(find.text('Paste the prompt into Muse'), findsNothing);
    await tapKey(tester, 'agent_key_copy_prompt');
    expect(copied.single, startsWith('Set up my Omi pendant button.'));
    expect(copied.single, isNot(contains('Client ID')));
  });

  testWidgets('disconnecting Muse takes back its sign-in and its key', (tester) async {
    final backend =
        await pumpPage(tester, FakeAgentBackend(museConnected: true, keys: {'Muse': DateTime.utc(2026, 10, 15)}));
    await tap(tester, row('muse'));
    await tapKey(tester, 'agent_disconnect');
    expect(find.text('Disconnect Muse?'), findsOneWidget);
    await tap(tester, find.text('Disconnect').last);
    expect(backend.revokedGrants, ['grant-muse']);
    expect(backend.revokedKeys, ['key-Muse']);
    expect(find.byType(AgentPage), findsNothing);
    expect(inRow('muse', 'Connect'), findsOneWidget);
  });

  testWidgets('Copy Key Instead copies the secret only after confirming', (tester) async {
    final copied = captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await openMore(tester);
    await tap(tester, row('hermes'));
    await tapKey(tester, 'agent_key_copy_key');
    expect(find.text('Copy the Key Itself?'), findsOneWidget);
    expect(backend.created, isEmpty);
    await tap(tester, find.text('Copy Key').last);
    expect(backend.created, ['Hermes (Omi app)']);
    expect(copied, ['omi_mcp_secret']);
    expect(find.textContaining('Key copied. Paste it only into'), findsOneWidget);
  });

  testWidgets('a key from the old catch-all row shows as its own agent', (tester) async {
    await pumpPage(tester, FakeAgentBackend(keys: {'Agent': DateTime.utc(2026, 10, 15)}));
    await tap(tester, row('custom_agent'));
    expect(find.textContaining('Last used'), findsOneWidget);
  });

  testWidgets('an active agent can be revoked after confirming', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(keys: {'Instinct': DateTime(2026, 10, 15, 9, 30)}));
    await tap(tester, row('instinct'));
    await tapKey(tester, 'agent_disconnect');
    expect(find.text("Revoke Instinct's Key?"), findsOneWidget);
    await tap(tester, find.text('Revoke').last);
    expect(backend.revokedKeys, ['key-Instinct']);
    expect(find.byType(AgentPage), findsNothing);
    expect(row('instinct'), findsNothing, reason: 'it is back in More Agents');
  });

  testWidgets('ChatGPT connects in two steps behind one button', (tester) async {
    final copied = captureClipboard(tester);
    final web = browser();
    final backend = await pumpPage(tester, FakeAgentBackend());
    await tap(tester, row('chatgpt'));
    expect(find.text('Connect ChatGPT'), findsOneWidget);
    expect(find.byIcon(Icons.check), findsNothing);
    await tapKey(tester, 'connect_chatgpt_open');
    expect(web.launches.single.$1, chatGptDirectoryUrl.toString());
    expect(copied, isEmpty);

    // The person signed in: the first step is done, and the same button opens the second.
    backend.chatGptConnected = true;
    await tester.pump(const Duration(seconds: 5));
    await settle(tester);
    expect(find.byIcon(Icons.check), findsOneWidget);
    await tapKey(tester, 'connect_chatgpt_open');
    expect(backend.setups, ['chatgpt']);
    expect(copied.single, 'message for chatgpt');
    expect(web.launches.last.$1, 'https://chatgpt.com/setup');
    expect(find.byKey(const ValueKey('connect_chatgpt_open')), findsOneWidget);
  });

  /// Opens the second ChatGPT step on a phone that has the ChatGPT app.
  Future<TestBrowser> openChatGptStep(
    WidgetTester tester, {
    bool appInstalled = true,
    int androidSdk = 35,
    String appUrl = 'https://chatgpt.com/app',
  }) async {
    captureClipboard(tester);
    const channel = MethodChannel('dev.fluttercommunity.plus/device_info');
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (_) async => androidDevice(androidSdk));
    addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null));
    final web = browser()..appInstalled = appInstalled;
    final backend = await pumpPage(tester, FakeAgentBackend()..setupAppUrl = appUrl);
    await tap(tester, row('chatgpt'));
    backend.chatGptConnected = true;
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await settle(tester);
    await tapKey(tester, 'connect_chatgpt_open');
    return web;
  }

  testWidgets('on Android the ChatGPT app gets the message', (tester) async {
    final web = await openChatGptStep(tester);
    expect(web.appLaunches, ['https://chatgpt.com/app']);
    expect(web.launches, isEmpty);
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('without the ChatGPT app, and on Android 10, a tab over Omi gets it', (tester) async {
    var web = await openChatGptStep(tester, appInstalled: false);
    expect(web.appLaunches, ['https://chatgpt.com/app']);
    expect(web.launches.single, ('https://chatgpt.com/setup', true, true));

    await tester.pumpWidget(const SizedBox());
    web = await openChatGptStep(tester, androidSdk: 29);
    expect(web.appLaunches, isEmpty, reason: 'Android 10 would open it in a browser');
    expect(web.launches.single, ('https://chatgpt.com/setup', true, true));
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('an iPhone sends the message from its browser', (tester) async {
    final web = await openChatGptStep(tester);
    expect(web.appLaunches, isEmpty);
    expect(web.launches.single, ('https://chatgpt.com/setup', false, false));
  }, variant: TargetPlatformVariant.only(TargetPlatform.iOS));

  testWidgets('a ChatGPT page that does not open, or a setup that does not load, says so', (tester) async {
    captureClipboard(tester);
    final web = browser()..opened = false;
    final backend = await pumpPage(tester, FakeAgentBackend());
    await tap(tester, row('chatgpt'));
    await tapKey(tester, 'connect_chatgpt_open');
    expect(find.textContaining('ChatGPT').evaluate().length, greaterThan(1));
    expect(web.launches, hasLength(1));

    web.opened = true;
    backend
      ..chatGptConnected = true
      ..failSetup = true;
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await settle(tester);
    await tapKey(tester, 'connect_chatgpt_open');
    expect(find.text('Something went wrong. Try again.'), findsOneWidget);
    expect(web.launches, hasLength(1));
    backend.failSetup = false;
    await tap(tester, find.text('Try Again'));
    expect(web.launches.last.$1, 'https://chatgpt.com/setup');
  });

  /// Links that are not a plain https page of chatgpt.com or claude.ai.
  const strangeLinks = [
    'http://chatgpt.com/setup',
    'http://claude.ai/setup',
    'https://chatgpt.com.evil.example/setup',
    'https://evil.example/?next=https://claude.ai/setup',
    'https://chatgpt.com@evil.example/setup',
    'https://someone@chatgpt.com/setup',
    'https://someone@claude.ai/setup',
    'https://chatgpt.com:8443/setup',
    'https://sub.claude.ai/setup',
    'intent://chatgpt.com/setup#Intent;end',
    'javascript:alert(1)',
    '//chatgpt.com/setup',
    'https://[chatgpt.com/setup',
    '',
  ];

  testWidgets("a setup link that leads elsewhere is not opened, and the sheet says so", (tester) async {
    captureClipboard(tester);
    final web = browser();
    final backend = await pumpPage(tester, FakeAgentBackend(chatGptConnected: true, claudeConnected: true));
    for (final (agent, open, otherAgent) in [
      ('chatgpt', 'connect_chatgpt_open', 'https://claude.ai/setup'),
      ('claude', 'connect_claude_open_routine', 'https://chatgpt.com/setup'),
    ]) {
      await tap(tester, row(agent));
      await tapKey(tester, 'pendant_button_set_up');
      for (final link in [...strangeLinks, otherAgent]) {
        backend.setupUrl = link;
        await tapKey(tester, open);
        expect(tester.takeException(), isNull, reason: '$agent: $link');
        expect(web.launches, isEmpty, reason: '$agent: $link');
        expect(find.text('Something went wrong. Try again.'), findsOneWidget, reason: '$agent: $link');
        await tester.pump(const Duration(seconds: 10));
        await settle(tester);
      }
      Navigator.of(tester.element(find.byKey(ValueKey(open)))).pop();
      await settle(tester);
      await tester.pageBack();
      await settle(tester);
    }
  });

  testWidgets('an app link that leads elsewhere is not opened, nor the page beside it', (tester) async {
    for (final link in [...strangeLinks, 'https://claude.ai/setup']) {
      final web = await openChatGptStep(tester, appUrl: link);
      expect(web.appLaunches, isEmpty, reason: link);
      expect(web.launches, isEmpty, reason: link);
      expect(find.text('Something went wrong. Try again.'), findsOneWidget, reason: link);
      await tester.pumpWidget(const SizedBox());
    }
  }, variant: TargetPlatformVariant.only(TargetPlatform.android));

  testWidgets('connected ChatGPT shows questions to try and disconnects after confirming', (tester) async {
    final backend = await pumpPage(
        tester,
        FakeAgentBackend(
            chatGptConnected: true, readyHosted: {HostedAgent.chatGpt}, leadAgentId: HostedAgent.chatGpt.id));
    await tap(tester, row('chatgpt'));
    expect(find.byType(AgentPage), findsOneWidget);
    expect(find.text("What did I agree to in yesterday's meetings?"), findsOneWidget);

    await tapKey(tester, 'agent_disconnect');
    await tap(tester, find.text('Disconnect').last);
    expect(backend.revokedGrants, ['grant-chatgpt']);
    expect(backend.readyHosted, isEmpty);
    expect(backend.leadAgentId, isNull);
    expect(find.byType(AgentPage), findsNothing);
    expect(inRow('chatgpt', 'Connect'), findsOneWidget);
  });

  testWidgets('closing the sheet while the link is made revokes the key nobody received', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend()..holdShare = Completer<void>());
    await openMore(tester);
    await tap(tester, row('instinct'));
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await tester.pump();
    await closeSheet(tester);
    backend.holdShare!.complete();
    await settle(tester);
    expect(backend.created, ['Instinct (Omi app)']);
    expect(backend.revokedKeys, ['key-new-1']);
    expect(find.text('Waiting to connect'), findsNothing);
  });

  testWidgets('a link that fails after the sheet closed leaves no ghost key on the list', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend()..holdShare = Completer<void>());
    await openMore(tester);
    await tap(tester, row('instinct'));
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await tester.pump();
    await closeSheet(tester);
    // The list reloaded while the key existed; the link then fails and the key is deleted.
    backend.holdShare!.completeError(Exception('zkr down'));
    await settle(tester);
    expect(backend.created, ['Instinct (Omi app)']);
    expect(backend.revokedKeys, ['key-new-1']);
    expect(inRow('instinct', 'Connect'), findsOneWidget);
  });

  testWidgets('a revoke shows at once even when the refresh after it fails', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(keys: {'Instinct': null}));
    await tap(tester, row('instinct'));
    backend.failLoad = true;
    await tapKey(tester, 'agent_disconnect');
    await tap(tester, find.text('Revoke').last);
    expect(backend.revokedKeys, ['key-Instinct']);
    expect(find.text('Waiting to connect'), findsNothing);
    expect(row('instinct'), findsNothing);
    expect(row('chatgpt'), findsOneWidget);
  });

  testWidgets('ChatGPT approved without the access the screens need offers Reconnect, or a way out', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(chatGptConnected: true, chatGptScopes: ['memories.read']));
    expect(inRow('chatgpt', 'Needs more access. Reconnect to fix.'), findsOneWidget);
    await tap(tester, inRow('chatgpt', 'Reconnect'));
    expect(find.byKey(const ValueKey('connect_chatgpt_open')), findsOneWidget);
    await tapKey(tester, 'agent_disconnect');
    await tap(tester, find.text('Disconnect').last);
    expect(backend.revokedGrants, ['grant-chatgpt']);
    expect(find.byKey(const ValueKey('connect_chatgpt_open')), findsNothing);
    expect(inRow('chatgpt', 'Connect'), findsOneWidget);
  });

  testWidgets('ChatGPT not connected offers no Disconnect on the sheet', (tester) async {
    await pumpPage(tester, FakeAgentBackend());
    await tap(tester, row('chatgpt'));
    expect(find.byKey(const ValueKey('agent_disconnect')), findsNothing);
  });

  testWidgets('a new link abandoned mid-request keeps the working key', (tester) async {
    captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await openMore(tester);
    await tap(tester, row('instinct'));
    await tapKey(tester, 'agent_key_copy_prompt');
    expect(backend.keys.keys, ['key-new-1']);

    backend.holdShare = Completer<void>();
    await tester.tap(find.byKey(const ValueKey('agent_key_new_link')));
    await tester.pump();
    await closeSheet(tester);
    backend.holdShare!.complete();
    await settle(tester);
    // The unreceived replacement is revoked; the key the agent already has is untouched.
    expect(backend.revokedKeys, ['key-new-2']);
    expect(backend.keys.keys, ['key-new-1']);
  });

  testWidgets('closing the sheet while Copy Key Instead is making the key revokes it', (tester) async {
    final copied = captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend()..holdCreate = Completer<void>());
    await openMore(tester);
    await tap(tester, row('hermes'));
    await tapKey(tester, 'agent_key_copy_key');
    await tester.tap(find.text('Copy Key').last);
    await tester.pump();
    await closeSheet(tester);
    backend.holdCreate!.complete();
    await settle(tester);
    expect(backend.created, ['Hermes (Omi app)']);
    expect(backend.revokedKeys, ['key-new-1']);
    expect(copied, isEmpty);
  });

  testWidgets('Dot and Duet rows show their own logos instead of ChatGPT and Claude', (tester) async {
    await pumpPage(tester, FakeAgentBackend());
    await openMore(tester);
    String? logoAsset(String id) {
      final image = tester.widget<Image>(find.descendant(of: row(id), matching: find.byType(Image)));
      return (image.image as AssetImage).assetName;
    }

    expect(logoAsset('dot'), 'assets/agent_logos/dot.png');
    expect(logoAsset('duet'), 'assets/agent_logos/duet.png');
  });

  testWidgets('Dot signs in via ChatGPT, then copies the prompt and opens Dots directly', (tester) async {
    final copied = captureClipboard(tester);
    final web = browser();
    final backend = await pumpPage(tester, FakeAgentBackend());
    await openMore(tester);
    await tap(tester, row('dot'));
    expect(find.text('Connect Dot'), findsOneWidget);
    expect(find.text('Paste the copied message into your Dot'), findsOneWidget);
    expect(find.text('Open ChatGPT'), findsOneWidget);

    // Step 1 signs in through ChatGPT's Omi directory listing.
    await tapKey(tester, 'connect_chatgpt_open');
    expect(web.launches.single.$1, chatGptDirectoryUrl.toString());
    expect(copied, isEmpty);

    // Once signed in, Step 2 copies the subscribe prompt and opens chatgpt.com/dots instead of a blank Work chat.
    backend.chatGptConnected = true;
    await tester.pump(const Duration(seconds: 5));
    await settle(tester);
    expect(find.text('Open Dot'), findsOneWidget);
    await tapKey(tester, 'connect_chatgpt_open');
    expect(backend.setups, ['chatgpt']);
    expect(copied.single, 'message for chatgpt');
    expect(web.launches.last.$1, chatGptDotsUrl.toString());
  });

  testWidgets('Dot page lets someone already subscribed in ChatGPT re-open Dot setup without auto-closing',
      (tester) async {
    final copied = captureClipboard(tester);
    final web = browser();
    await pumpPage(
      tester,
      FakeAgentBackend(chatGptConnected: true, readyHosted: {HostedAgent.chatGpt}, leadAgentId: HostedAgent.chatGpt.id),
    );
    await openMore(tester);
    await tap(tester, row('dot'));
    expect(find.text('Dot'), findsWidgets);
    expect(find.text('Try asking ChatGPT'), findsNothing);
    expect(find.byKey(const ValueKey('dot_setup_button')), findsOneWidget);

    await tapKey(tester, 'dot_setup_button');
    expect(find.text('Connect Dot'), findsOneWidget);
    await tapKey(tester, 'connect_chatgpt_open');
    expect(copied.single, 'message for chatgpt');
    expect(web.launches.last.$1, chatGptDotsUrl.toString());
    // Polling after opening Dots does not dismiss the sheet while already subscribed.
    await tester.pump(const Duration(seconds: 5));
    await settle(tester);
    expect(find.byKey(const ValueKey('connect_chatgpt_open')), findsOneWidget);
  });
}
