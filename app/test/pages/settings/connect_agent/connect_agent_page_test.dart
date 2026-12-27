import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/pages/settings/connect_agent/chatgpt_page.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_page.dart';

import 'connect_agent_fixture.dart';

void main() {
  Future<FakeAgentBackend> pumpPage(WidgetTester tester, FakeAgentBackend backend) async {
    useTallViewport(tester);
    await tester.pumpWidget(connectAgentHost(ConnectAgentPage(service: backend.service())));
    await settle(tester);
    return backend;
  }

  testWidgets('lists the chat apps, the agents and Add an Agent with their state', (tester) async {
    await pumpPage(
      tester,
      FakeAgentBackend(chatGptConnected: true, keys: {'Instinct': null}),
    );
    for (final header in ['Chat Apps', 'Agents', 'Other Agents']) {
      expect(find.text(header), findsOneWidget);
    }
    expect(find.text('ChatGPT'), findsOneWidget);
    for (final name in [
      'Claude',
      'Dot',
      'Duet',
      'Muse',
      'Grok Bot',
      'Instinct',
      'Hermes',
      'OpenClaw',
      'Add an Agent'
    ]) {
      expect(find.text(name), findsOneWidget);
    }
    // ChatGPT and Dot, which rides on the ChatGPT connection. Only status lines sit under names.
    expect(find.text('Connected'), findsNWidgets(2));
    // Instinct's key was never used: the prompt has not been run yet.
    expect(find.text('Waiting to connect'), findsOneWidget);
    // Claude, Duet, Muse, Grok Bot, Hermes and OpenClaw offer Connect.
    expect(find.text('Connect'), findsNWidgets(6));
  });

  testWidgets('choosing Instinct opens its setup and closing it returns to the picker', (tester) async {
    await pumpPage(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    expect(find.text('Connect Instinct'), findsOneWidget);
    expect(find.byKey(const ValueKey('agent_key_copy_prompt')), findsOneWidget);
    // Closing the sheet leaves the list, and the setup does not open again.
    await tester.tapAt(const Offset(195, 10)); // the scrim
    await settle(tester);
    expect(find.byKey(const ValueKey('agent_key_copy_prompt')), findsNothing);
    expect(find.byKey(const ValueKey('connect_agent_instinct')), findsOneWidget);
  });

  testWidgets('a failed load says so and retries', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(failLoad: true));
    expect(find.text("Couldn't load your connections."), findsOneWidget);
    backend.failLoad = false;
    await tester.tap(find.text('Try Again'));
    await settle(tester);
    expect(find.text('ChatGPT'), findsOneWidget);
  });

  testWidgets('opening an agent sheet makes nothing; Copy Prompt makes one key and copies the link', (tester) async {
    final copied = captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    expect(find.text('Connect Instinct'), findsOneWidget);
    expect(backend.created, isEmpty);

    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await settle(tester);
    expect(backend.created, ['Instinct (Omi app)']);
    expect(find.text('Key “Instinct (Omi app)” created'), findsOneWidget);
    expect(copied.single, contains(fakeAgentLink));
    expect(copied.single, isNot(contains('omi_mcp_secret')));

    // Copying again reuses the same key and link.
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await settle(tester);
    expect(backend.created, ['Instinct (Omi app)']);
    expect(copied, hasLength(2));

    // A new link adds a key and leaves the old one working until the agent uses the new one.
    await tester.tap(find.byKey(const ValueKey('agent_key_new_link')));
    await settle(tester);
    expect(backend.created, ['Instinct (Omi app)', 'Instinct (Omi app)']);
    expect(backend.revokedKeys, isEmpty);
    expect(backend.keys.keys, ['key-new-1', 'key-new-2']);
  });

  testWidgets('the old key goes once the agent has used the newer one, not before', (tester) async {
    final backend = FakeAgentBackend(keys: {'Instinct': DateTime.utc(2026, 10, 15)});
    await pumpPage(tester, backend);
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('agent_key_reconnect')));
    await settle(tester);
    captureClipboard(tester);
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await settle(tester);
    expect(backend.created, ['Instinct (Omi app)']);
    await tester.tapAt(const Offset(195, 10)); // the scrim
    await settle(tester);
    // The agent has not used the new key: the working one stays and the row still says active.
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
    for (final name in ['Codex', 'My Assistant']) {
      await tester.tap(find.byKey(const ValueKey('connect_agent_add')));
      await settle(tester);
      await tester.enterText(find.byKey(const ValueKey('add_agent_name')), name);
      await tester.tap(find.byKey(const ValueKey('add_agent_continue')));
      await settle(tester);
      expect(find.text('Connect $name'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
      await settle(tester);
      await tester.tapAt(const Offset(195, 10)); // the scrim
      await settle(tester);
    }
    expect(backend.created, ['Codex (Omi app)', 'My Assistant (Omi app)']);
    expect(backend.revokedKeys, isEmpty);
    expect(find.text('Codex'), findsOneWidget);
    expect(find.text('My Assistant'), findsOneWidget);
    expect(find.text('Waiting to connect'), findsNWidgets(2));
  });

  testWidgets('an agent name already in use is refused; a listed name opens that agent', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(keys: {'Codex': null}));
    await tester.tap(find.byKey(const ValueKey('connect_agent_add')));
    await settle(tester);
    await tester.enterText(find.byKey(const ValueKey('add_agent_name')), ' codex ');
    await tester.tap(find.byKey(const ValueKey('add_agent_continue')));
    await settle(tester);
    expect(find.textContaining('You already connected an agent called codex'), findsOneWidget);

    await tester.enterText(find.byKey(const ValueKey('add_agent_name')), 'hermes');
    await tester.tap(find.byKey(const ValueKey('add_agent_continue')));
    await settle(tester);
    expect(find.text('Connect Hermes'), findsOneWidget);
    expect(backend.created, isEmpty);
  });

  testWidgets('typing Muse opens its sign-in sheet, which copies the prompt and client ID', (tester) async {
    final copied = captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_add')));
    await settle(tester);
    await tester.enterText(find.byKey(const ValueKey('add_agent_name')), 'Muse');
    await tester.tap(find.byKey(const ValueKey('add_agent_continue')));
    await settle(tester);
    expect(find.text('Connect Muse'), findsOneWidget);
    expect(find.text('Paste the prompt into Muse'), findsOneWidget);
    expect(find.byKey(const ValueKey('connect_muse_show_setup')), findsNothing);
    await tester.tap(find.byKey(const ValueKey('connect_muse_copy_prompt')));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_muse_copy_client_id')));
    await settle(tester);
    expect(copied.first, contains('Client ID: meta-muse'));
    expect(copied.first, contains('https://api.omi.me/v1/mcp'));
    expect(copied.last, 'meta-muse');
    expect(backend.created, isEmpty);
    expect(find.byKey(const ValueKey('connect_muse_disconnect')), findsNothing);
  });

  testWidgets('Muse signed in shows Connected and disconnects after confirming', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(museConnected: true));
    expect(find.text('Connected'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('connect_agent_muse')));
    await settle(tester);
    expect(find.text('Muse Is Connected'), findsOneWidget);
    expect(find.text('Paste the prompt into Muse'), findsNothing);
    expect(find.textContaining('Connect yourself to my Omi account'), findsNothing);
    expect(find.byKey(const ValueKey('connect_muse_copy_prompt')), findsNothing);
    expect(find.byKey(const ValueKey('connect_muse_copy_client_id')), findsNothing);
    await tester.tap(find.byKey(const ValueKey('connect_muse_disconnect')));
    await settle(tester);
    await tester.tap(find.text('Disconnect').last);
    await settle(tester);
    expect(backend.revokedGrants, ['grant-muse']);
    expect(find.text('Connected'), findsNothing);
  });

  testWidgets('connected Muse shows its setup again only when asked', (tester) async {
    final copied = captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend(museConnected: true));
    await tester.tap(find.byKey(const ValueKey('connect_agent_muse')));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_muse_show_setup')));
    await settle(tester);
    expect(find.text('Paste the prompt into Muse'), findsOneWidget);
    expect(find.byKey(const ValueKey('connect_muse_show_setup')), findsNothing);
    expect(find.byKey(const ValueKey('connect_muse_disconnect')), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('connect_muse_copy_prompt')));
    await settle(tester);
    expect(copied.single, contains('Client ID: meta-muse'));
    expect(backend.revokedGrants, isEmpty);
  });

  testWidgets('Copy Key Instead copies the secret only after confirming', (tester) async {
    final copied = captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_hermes')));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_key')));
    await settle(tester);
    expect(find.text('Copy the Key Itself?'), findsOneWidget);
    expect(backend.created, isEmpty);
    await tester.tap(find.text('Copy Key').last);
    await settle(tester);
    expect(backend.created, ['Hermes (Omi app)']);
    expect(copied, ['omi_mcp_secret']);
    expect(find.textContaining('Key copied. Paste it only into'), findsOneWidget);
  });

  testWidgets('a key from the old catch-all row shows as its own agent', (tester) async {
    await pumpPage(tester, FakeAgentBackend(keys: {'Agent': DateTime.utc(2026, 10, 15)}));
    expect(find.byKey(const ValueKey('connect_agent_custom_agent')), findsOneWidget);
    expect(find.textContaining('Last used'), findsOneWidget);
  });

  testWidgets('an active agent can be revoked after confirming', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(keys: {'Instinct': DateTime(2026, 10, 15, 9, 30)}));
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    expect(find.text('Instinct Is Connected'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('agent_key_revoke')));
    await settle(tester);
    expect(find.text("Revoke Instinct's Key?"), findsOneWidget);
    await tester.tap(find.text('Revoke').last);
    await settle(tester);
    expect(backend.revokedKeys, ['key-Instinct']);
    expect(find.textContaining('Last used'), findsNothing);
  });

  testWidgets('ChatGPT not connected opens the one-tap sheet', (tester) async {
    await pumpPage(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_chatgpt')));
    await settle(tester);
    expect(find.text('Connect ChatGPT'), findsOneWidget);
    expect(find.byKey(const ValueKey('connect_chatgpt_open')), findsOneWidget);
  });

  testWidgets('connected ChatGPT shows questions to try and disconnects after confirming', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(chatGptConnected: true));
    await tester.tap(find.byKey(const ValueKey('connect_agent_chatgpt')));
    await settle(tester);
    expect(find.byType(ChatGptPage), findsOneWidget);
    expect(find.text("What did I agree to in yesterday's meetings?"), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('chatgpt_disconnect')));
    await settle(tester);
    await tester.tap(find.text('Disconnect').last);
    await settle(tester);
    expect(backend.revokedGrants, ['grant-chatgpt']);
    expect(find.byType(ChatGptPage), findsNothing);
    expect(find.text('Connected'), findsNothing);
  });

  testWidgets('closing the sheet while the link is made revokes the key nobody received', (tester) async {
    final backend = FakeAgentBackend()..holdShare = Completer<void>();
    await pumpPage(tester, backend);
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await tester.pump();
    await tester.tapAt(const Offset(195, 10)); // the scrim
    await settle(tester);
    backend.holdShare!.complete();
    await settle(tester);
    expect(backend.created, ['Instinct (Omi app)']);
    expect(backend.revokedKeys, ['key-new-1']);
    expect(find.text('Waiting to connect'), findsNothing);
  });

  testWidgets('a link that fails after the sheet closed leaves no ghost key on the list', (tester) async {
    final backend = FakeAgentBackend()..holdShare = Completer<void>();
    await pumpPage(tester, backend);
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await tester.pump();
    await tester.tapAt(const Offset(195, 10)); // the scrim
    await settle(tester);
    // The list reloaded while the key existed; the link then fails and the key is deleted.
    backend.holdShare!.completeError(Exception('zkr down'));
    await settle(tester);
    expect(backend.created, ['Instinct (Omi app)']);
    expect(backend.revokedKeys, ['key-new-1']);
    expect(find.text('Waiting to connect'), findsNothing);
    // ChatGPT, Claude, Dot, Duet, Muse and the four listed agents.
    expect(find.text('Connect'), findsNWidgets(9));
  });

  testWidgets('a revoke shows at once even when the refresh after it fails, and the failure is said', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(keys: {'Instinct': null}));
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    backend.failLoad = true;
    await tester.tap(find.byKey(const ValueKey('agent_key_revoke')));
    await settle(tester);
    await tester.tap(find.text('Revoke').last);
    await settle(tester);
    expect(backend.revokedKeys, ['key-Instinct']);
    expect(find.text('Waiting to connect'), findsNothing);
    expect(find.text("Couldn't load your connections."), findsOneWidget);
  });

  testWidgets('ChatGPT approved without the access the screens need offers Reconnect', (tester) async {
    await pumpPage(tester, FakeAgentBackend(chatGptConnected: true, chatGptScopes: ['memories.read']));
    expect(find.text('Needs more access. Reconnect to fix.'), findsOneWidget);
    await tester.tap(find.text('Reconnect'));
    await settle(tester);
    expect(find.byKey(const ValueKey('connect_chatgpt_open')), findsOneWidget);
  });

  testWidgets('a partial ChatGPT grant can be disconnected from the reconnect sheet', (tester) async {
    final backend = await pumpPage(tester, FakeAgentBackend(chatGptConnected: true, chatGptScopes: ['memories.read']));
    await tester.tap(find.text('Reconnect'));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('connect_chatgpt_disconnect')));
    await settle(tester);
    await tester.tap(find.text('Disconnect').last);
    await settle(tester);
    expect(backend.revokedGrants, ['grant-chatgpt']);
    expect(find.byKey(const ValueKey('connect_chatgpt_open')), findsNothing);
    expect(find.text('Needs more access. Reconnect to fix.'), findsNothing);
  });

  testWidgets('ChatGPT not connected offers no Disconnect on the sheet', (tester) async {
    await pumpPage(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_chatgpt')));
    await settle(tester);
    expect(find.byKey(const ValueKey('connect_chatgpt_disconnect')), findsNothing);
  });

  testWidgets('a new link abandoned mid-request keeps the working key', (tester) async {
    captureClipboard(tester);
    final backend = await pumpPage(tester, FakeAgentBackend());
    await tester.tap(find.byKey(const ValueKey('connect_agent_instinct')));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_prompt')));
    await settle(tester);
    expect(backend.keys.keys, ['key-new-1']);

    backend.holdShare = Completer<void>();
    await tester.tap(find.byKey(const ValueKey('agent_key_new_link')));
    await tester.pump();
    await tester.tapAt(const Offset(195, 10)); // the scrim
    await settle(tester);
    backend.holdShare!.complete();
    await settle(tester);
    // The unreceived replacement is revoked; the key the agent already has is untouched.
    expect(backend.revokedKeys, ['key-new-2']);
    expect(backend.keys.keys, ['key-new-1']);
  });

  testWidgets('closing the sheet while Copy Key Instead is making the key revokes it', (tester) async {
    final copied = captureClipboard(tester);
    final backend = FakeAgentBackend()..holdCreate = Completer<void>();
    await pumpPage(tester, backend);
    await tester.tap(find.byKey(const ValueKey('connect_agent_hermes')));
    await settle(tester);
    await tester.tap(find.byKey(const ValueKey('agent_key_copy_key')));
    await settle(tester);
    await tester.tap(find.text('Copy Key').last);
    await tester.pump();
    await tester.tapAt(const Offset(195, 10)); // the scrim
    await settle(tester);
    backend.holdCreate!.complete();
    await settle(tester);
    expect(backend.created, ['Hermes (Omi app)']);
    expect(backend.revokedKeys, ['key-new-1']);
    expect(copied, isEmpty);
  });
}
