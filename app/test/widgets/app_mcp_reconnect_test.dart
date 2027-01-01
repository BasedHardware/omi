import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/pages/apps/app_detail/app_detail.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/ui/ui.dart';
import '../../integration_test/visual_audit/fakes.dart' show primeNetworkImages;
import '../helpers/render_shells.dart';
import '../support/test_browser.dart';

App _app({bool? signInRequired, String owner = 'owner'}) => App.fromJson({
      'id': 'mcp-1',
      'uid': owner,
      'name': 'Team Calendar',
      'author': 'Sam Rivera',
      'description': 'Reads and creates events in the team calendar.',
      'image': 'https://mcp.example.test/icon.png',
      'category': 'utilities-and-tools',
      'capabilities': ['chat'],
      'status': 'approved',
      'approved': false,
      'private': true,
      'enabled': true,
      'external_integration': {
        'mcp_server_url': 'https://mcp.example.test/mcp',
        if (signInRequired != null) 'mcp_sign_in_required': signInRequired,
      },
      'chat_tools': [
        for (final name in ['list_events', 'create_event'])
          {'name': name, 'description': name, 'endpoint': 'https://mcp.example.test/mcp'},
      ],
    });

void main() {
  late TestBrowser browser;
  late App served;
  late List<String> authorized;

  setUpAll(loadFonts);

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    browser = TestBrowser()..install();
    authorized = [];
  });
  tearDown(() => browser.dispose());

  final reconnect = find.widgetWithText(OmiButton, 'Reconnect');

  Future<void> pumpPage(WidgetTester tester, App app, {String? authUrl = 'https://provider.test/auth'}) async {
    served = app;
    await primeNetworkImages(tester, [app.getImageUrl()]);
    await pumpRenderApp(
      tester,
      AppDetailPage(
        app: app,
        preventAutoOpenHomePage: true,
        detailReader: (_) async => served,
        authorizeMcp: (id) async {
          authorized.add(id);
          return authUrl;
        },
      ),
      includeDefaultProviders: false,
      providers: [
        ChangeNotifierProvider<AppProvider>(create: (_) => AppProvider()),
        ChangeNotifierProvider<AddAppProvider>(create: (_) => AddAppProvider()),
        ChangeNotifierProvider<MessageProvider>(create: (_) => MessageProvider()),
      ],
    );
  }

  Future<void> returnToApp(WidgetTester tester) async {
    for (final state in [AppLifecycleState.inactive, AppLifecycleState.resumed]) {
      tester.binding.handleAppLifecycleStateChanged(state);
    }
    await settleRenderFrames(tester);
  }

  testWidgets('Reconnect opens a fresh sign-in and leaves once the server clears the mark', (tester) async {
    await pumpPage(tester, _app(signInRequired: true));
    expect(find.text('This connection needs a new sign-in.'), findsOneWidget);
    await captureRenderFrame(tester, 'app_mcp_reconnect');

    await tester.tap(reconnect);
    await settleRenderFrames(tester);
    expect(authorized, ['mcp-1']);
    expect(browser.launches.single.$1, 'https://provider.test/auth');

    await returnToApp(tester);
    expect(reconnect, findsOneWidget, reason: 'opening the browser is not a sign-in');

    served = _app(signInRequired: false);
    await returnToApp(tester);
    expect(reconnect, findsNothing);
    expect(find.text('2 tools connected successfully'), findsOneWidget);
    await captureRenderFrame(tester, 'app_mcp_reconnected');
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('closing the browser early leaves Reconnect ready to start over', (tester) async {
    await pumpPage(tester, _app(signInRequired: true));
    for (var attempt = 1; attempt <= 2; attempt++) {
      await tester.tap(reconnect);
      await settleRenderFrames(tester);
      await returnToApp(tester);
      expect(browser.launches, hasLength(attempt));
    }
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a refused authorization says so and keeps Reconnect', (tester) async {
    await pumpPage(tester, _app(signInRequired: true), authUrl: null);
    await tester.tap(reconnect);
    await settleRenderFrames(tester);
    expect(find.text('Failed to connect to MCP server'), findsOneWidget);
    expect(browser.launches, isEmpty);
    expect(reconnect, findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
  });

  for (final (reason, app) in [
    ('the connection works', _app(signInRequired: false)),
    ('the server does not send the mark', _app()),
    ('someone else owns the app', _app(signInRequired: true, owner: 'someone-else')),
  ]) {
    testWidgets('no Reconnect when $reason', (tester) async {
      await pumpPage(tester, app);
      expect(find.text('Team Calendar'), findsOneWidget);
      expect(reconnect, findsNothing);
    });
  }
}
