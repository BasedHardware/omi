import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/backend/http/api/chat_sessions.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

// Ask Omi in a pane of an unfolded phone: 445 wide and 626 high, 320 of it left above the keyboard.

const _keyboard = 306.0;
const _statusArea = 82.0;

class _NoSessions extends ChatSessionsApi {
  @override
  Future<ApiResult<List<ServerMessage>>> messages(String id, {int offset = 0, int limit = 100}) async =>
      const ApiSuccess([]);
}

class _QuietMessages extends MessageProvider {
  _QuietMessages() : super(sessionsApi: _NoSessions());

  @override
  Future<void> fetchChatApps() async {}

  @override
  Future refreshMessages({bool dropdownSelected = false}) async {}
}

class _App {
  final messages = _QuietMessages()..chatSessionId = 'session-1';
  final panes = OmiPanesController();
  final navigator = GlobalKey<NavigatorState>();

  Future<void> pump(WidgetTester tester, {double statusArea = 0}) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(890, 626);
    tester.view.padding = FakeViewPadding(top: statusArea);
    tester.view.viewPadding = FakeViewPadding(top: statusArea);
    addTearDown(tester.view.reset);
    addTearDown(messages.dispose);
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<MessageProvider>.value(value: messages),
        ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
        ChangeNotifierProvider(create: (_) => HomeProvider()),
        ChangeNotifierProvider(create: (_) => VoiceRecorderProvider()),
        ChangeNotifierProvider(create: (_) => AppProvider()),
        ChangeNotifierProvider(
          create: (_) => IntegrationProvider(
            fetchStatus: (_) async => null,
            saveStatus: (_, __) async => false,
            deleteStatus: (_) async => false,
            persistPref: (_, __) async {},
          ),
        ),
      ],
      child: MaterialApp(
        navigatorKey: navigator,
        navigatorObservers: [panes],
        theme: buildOmiTheme(brightness: Brightness.dark),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        builder: (_, child) => OmiPanes(controller: panes, child: child!),
        onGenerateRoute: (_) => omiPageRoute<void>(
          builder: (_) => OmiPaneHost(
            primary: const Scaffold(body: Text('Home')),
            companion: (_) => const ChatPage(resting: true),
          ),
        ),
      ),
    ));
    await settle(tester);
  }

  /// The page keeps quiet animations running, so `pumpAndSettle` would not return.
  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 12; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  Future<void> close(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 5));
  }
}

void main() {
  setUp(() async {
    VisibilityDetectorController.instance.updateInterval = Duration.zero;
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  testWidgets('resting beside Home and opened in its pane, the header is below the status area', (tester) async {
    final app = _App();
    await app.pump(tester, statusArea: _statusArea);

    void expectBelow() {
      final chat = find.byType(ChatPage).last;
      expect(tester.getRect(chat).left, 445);
      expect(MediaQuery.paddingOf(tester.element(chat)).top, _statusArea);
      final header = find.descendant(of: chat, matching: find.text('Ask Omi'));
      expect(tester.getRect(header.first).top, greaterThanOrEqualTo(_statusArea));
    }

    expectBelow();
    app.navigator.currentState!.push(ChatSheetRoute<void>(builder: (_) => const ChatPage()));
    await app.settle(tester);
    expectBelow();
    expect(tester.getRect(find.byKey(const Key('chat_close'))).top, greaterThanOrEqualTo(_statusArea));
    expect(tester.takeException(), isNull);
    await app.close(tester);
  });

  for (final statusArea in [0.0, _statusArea]) {
    testWidgets('typing a long question with attachments fits above the keyboard, status area $statusArea',
        (tester) async {
      final app = _App();
      await app.pump(tester, statusArea: statusArea);
      final input = find.byKey(const ValueKey('omi.chat.input'));
      expect(tester.widget<TextField>(input).maxLines, 8);

      app.messages
        ..selectedFiles = [for (var i = 0; i < 4; i++) File('/invented/file-$i.pdf')]
        ..selectedFileTypes = List.filled(4, 'file')
        ..notifyListeners();
      await tester.showKeyboard(input);
      tester.view.viewInsets = const FakeViewPadding(bottom: _keyboard);
      await app.settle(tester);
      expect(tester.takeException(), isNull);

      await tester.enterText(input, List.generate(12, (i) => 'Line $i of an invented question').join('\n'));
      await app.settle(tester);
      expect(tester.takeException(), isNull, reason: 'no overflow');
      expect(tester.widget<TextField>(input).maxLines, 3);

      // The field and what sends it stay in view, between the header and the keyboard.
      final field = tester.getRect(input);
      expect(field.top, greaterThanOrEqualTo(statusArea + kToolbarHeight));
      expect(field.bottom, lessThanOrEqualTo(626 - _keyboard));
      final send = find.byKey(const ValueKey('omi.chat.send')).hitTestable();
      expect(send, findsOneWidget);
      expect(tester.getRect(send).bottom, lessThanOrEqualTo(626 - _keyboard));

      // The keyboard closes: the draft is kept and the field may grow again.
      tester.view.viewInsets = FakeViewPadding.zero;
      await app.settle(tester);
      expect(tester.widget<TextField>(input).maxLines, 8);
      expect(tester.widget<TextField>(input).controller!.text, startsWith('Line 0'));
      expect(tester.takeException(), isNull);
      await app.close(tester);
    });
  }
}
