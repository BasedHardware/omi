import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/conversations/home/home_locked_row.dart';
import 'package:omi/pages/conversations/home/home_model.dart';
import 'package:omi/pages/conversations/home/home_older_notes_row.dart';
import 'package:omi/pages/conversations/home/home_row_shell.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';

const _title = 'Planning the next team meeting';
// The locked preview offers this phone or a plan (David, 11-02), so its action says Upgrade.
const _upgrade = 'Upgrade';

class _Routes extends NavigatorObserver {
  final pushed = <Route<dynamic>>[];

  @override
  void didPush(Route<dynamic> route, Route<dynamic>? previousRoute) => pushed.add(route);
}

class _Usage extends UsageProvider {
  _Usage(this.visible);
  final bool visible;
  @override
  bool get showSubscriptionUI => visible;
}

void main() {
  late ConversationProvider conversations;
  late UsageProvider usage;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    conversations = ConversationProvider(
      conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
      isSignedIn: () => true,
    );
    usage = UsageProvider();
  });

  tearDown(() {
    conversations.dispose();
    usage.dispose();
    OmiColors.active = OmiPalette.light;
  });

  Future<void> pumpRow(
    WidgetTester tester, {
    bool locked = true,
    String? lockReason,
    Brightness brightness = Brightness.light,
    double textScale = 1,
    Locale locale = const Locale('en'),
    NavigatorObserver? observer,
    Widget? body,
  }) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    OmiColors.active = OmiColors.forBrightness(brightness);
    final conversation = ServerConversation(
      id: 'locked-preview',
      createdAt: DateTime.utc(2020, 1, 1, 12),
      startedAt: DateTime.utc(2020, 1, 1, 12),
      finishedAt: DateTime.utc(2020, 1, 1, 12, 3),
      structured: Structured(_title, 'Overview', emoji: '📝'),
      isLocked: locked,
      lockReason: lockReason,
    );
    conversations.conversations = [conversation];
    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
        ],
        child: MaterialApp(
          locale: locale,
          theme: buildOmiTheme(brightness: brightness),
          navigatorObservers: [if (observer != null) observer],
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          builder: (context, child) => MediaQuery(
            data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
            child: child!,
          ),
          home: Scaffold(
            body: ListView(
              children: [
                body ??
                    ConversationListItem(conversation: conversation, date: conversation.createdAt, conversationIdx: 0),
              ],
            ),
          ),
        ),
      ),
    );
  }

  for (final brightness in Brightness.values) {
    for (final textScale in [1.0, 2.0]) {
      testWidgets('locked preview is obscured with a legible action at $brightness / $textScale', (tester) async {
        await pumpRow(tester, brightness: brightness, textScale: textScale);

        // The reported bug left the title sharp beneath the upgrade text. The blur must
        // contain all row content, while the upgrade action stays outside that layer.
        expect(find.descendant(of: find.byType(ImageFiltered), matching: find.text(_title)), findsOneWidget);
        expect(find.descendant(of: find.byType(ImageFiltered), matching: find.text(_upgrade)), findsNothing);
        expect(find.byType(BackdropFilter), findsNothing);
        expect(find.text('Pending'), findsNothing, reason: 'David, 11-02: the frosted card carries no Pending text');
        expect(find.byIcon(Icons.lock_outline), findsNothing);
        expect(find.byIcon(Icons.hourglass_empty), findsOneWidget);
        expect(find.bySemanticsLabel(RegExp(_title)), findsNothing);
        expect(find.bySemanticsLabel(_upgrade), findsOneWidget);

        final button = find.byKey(const Key('locked_preview_action'));
        final previewRect = tester.getRect(find.byType(OmiLockedPreview));
        final buttonRect = tester.getRect(button);
        expect(previewRect.contains(buttonRect.topLeft), isTrue);
        expect(previewRect.contains(buttonRect.bottomRight), isTrue);
        expect(buttonRect.height, greaterThanOrEqualTo(44));
        final text = tester.widget<Text>(find.text(_upgrade));
        final control = tester.widget<TextButton>(find.descendant(of: button, matching: find.byType(TextButton)));
        final foreground = text.style!.color!.computeLuminance();
        final buttonBackground = control.style!.backgroundColor!.resolve({})!;
        expect(buttonBackground.a, 0, reason: 'The upgrade action stays subtle without an opaque fill.');
        final tint = tester.widget<ColoredBox>(find.byKey(const Key('locked_preview_tint'))).color;
        // Check the least favorable obscured content, not just the empty card surface.
        final content = brightness == Brightness.light ? Colors.black : Colors.white;
        final frostedBackground = Color.alphaBlend(tint, content);
        final background = Color.alphaBlend(buttonBackground, frostedBackground).computeLuminance();
        final contrast = foreground > background
            ? (foreground + 0.05) / (background + 0.05)
            : (background + 0.05) / (foreground + 0.05);
        expect(contrast, greaterThanOrEqualTo(4.5));
        expect(tester.takeException(), isNull);
      });
    }
  }

  testWidgets('an unlocked row stays readable and has no upgrade treatment', (tester) async {
    await pumpRow(tester, locked: false);
    expect(find.byType(ImageFiltered), findsNothing);
    expect(find.byType(OmiLockedPreview), findsNothing);
    expect(find.bySemanticsLabel(RegExp(_title)), findsOneWidget);
    expect(find.text(_upgrade), findsNothing);
  });

  testWidgets('the waiting preview opens a sheet with its choices, not a page', (tester) async {
    final routes = _Routes();
    await pumpRow(tester, observer: routes);
    await tester.tap(find.byKey(const Key('locked_preview_action')));
    expect(routes.pushed, hasLength(2));
    expect(routes.pushed.last, isA<OmiSheetRoute>());
    // Check navigation without building the network-backed plans sheet.
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('the upgrade action respects the row selection mode', (tester) async {
    final routes = _Routes();
    await pumpRow(tester, observer: routes);
    conversations.enterSelectionMode();
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('locked_preview_action')));
    await tester.pump();
    expect(routes.pushed, hasLength(1));
    expect(conversations.selectedConversationIds, isEmpty);
    expect(tester.takeException(), isNull);
  });

  // A note hidden only for its age (lock_reason: history) is not a recording over the limit.
  testWidgets('a day of older notes says so, offers nothing by itself, and explains itself on tap', (tester) async {
    usage.dispose();
    usage = _Usage(true);
    final routes = _Routes();
    final row = HomeOlderNotesRow(day: DateTime(2020, 1, 1), count: 3);
    await pumpRow(tester, observer: routes, body: HomeOlderNotesRowView(row: row));
    await tester.pumpAndSettle();
    expect(routes.pushed, hasLength(1), reason: 'only the page itself: no offer opened');
    expect(find.text('3 older notes'), findsOneWidget);
    expect(find.text('Over 30 days old · not deleted'), findsOneWidget);
    expect(find.textContaining('waiting'), findsNothing);
    expect(find.text('Unlock'), findsNothing);

    await tester.tap(find.text('3 older notes'));
    await tester.pumpAndSettle();
    expect(find.text('Older than 30 days'), findsOneWidget);
    expect(find.textContaining('Pro shows the older ones again.'), findsOneWidget);
    expect(
        find.textContaining(
            "This change doesn't delete anything. You can export your notes in Settings, under Data & Privacy."),
        findsOneWidget);
    expect(find.text('See plans'), findsOneWidget);
  });

  testWidgets('without plans to sell the explanation names no plan', (tester) async {
    usage.dispose();
    usage = _Usage(false);
    await pumpRow(tester, body: HomeOlderNotesRowView(row: HomeOlderNotesRow(day: DateTime(2020, 1, 1), count: 1)));
    await tester.tap(find.text('1 older note'));
    await tester.pumpAndSettle();
    expect(find.textContaining("This change doesn't delete anything."), findsOneWidget);
    expect(find.textContaining('Pro'), findsNothing);
    expect(find.text('See plans'), findsNothing);
  });

  testWidgets('a single older note in a list explains itself instead of opening the plans', (tester) async {
    usage.dispose();
    usage = _Usage(true);
    final routes = _Routes();
    await pumpRow(tester, observer: routes, lockReason: 'history');
    await tester.pumpAndSettle();
    expect(routes.pushed, hasLength(1), reason: 'no offer opened by itself');
    expect(find.text('Upgrade'), findsNothing);
    await tester.tap(find.byKey(const Key('locked_preview_action')));
    await tester.pumpAndSettle();
    expect(find.textContaining("This change doesn't delete anything."), findsOneWidget);
  });

  test('the reason survives the wire and the cache; other locks have none', () {
    final wire = ServerConversation(
      id: 'c',
      createdAt: DateTime.utc(2020),
      structured: Structured('', ''),
      isLocked: true,
      lockReason: 'history',
    ).toJson();
    expect(wire['lock_reason'], 'history');
    expect(ServerConversation.fromJson(wire).isOlderThanPlan, isTrue);
    expect(ServerConversation.fromJson({...wire}..remove('lock_reason')).isOlderThanPlan, isFalse);
    expect(ServerConversation.fromJson({...wire, 'is_locked': false}).isOlderThanPlan, isFalse);
  });

  HomeLockedRow lockedDay(int conversations, {int held = 0}) => HomeLockedRow(
        day: DateTime(2020, 1, 1),
        conversations: [
          for (var i = 0; i < conversations; i++)
            ServerConversation(
              id: 'locked-$i',
              createdAt: DateTime.utc(2020, 1, 1, 12 - i),
              structured: Structured('$_title $i', 'Overview', emoji: '📝'),
              isLocked: true,
            ),
        ],
        held: [
          for (var i = 0; i < held; i++) HeldAudioRecording(id: 'held-$i', startedAt: 1577872800 + i, seconds: 60)
        ],
      );

  testWidgets('a day over the plan is one row: its count, and one Unlock that opens the plans', (tester) async {
    usage.dispose();
    usage = _Usage(true);
    final routes = _Routes();
    await pumpRow(tester, observer: routes, body: HomeLockedRowView(row: lockedDay(3, held: 2)));
    expect(find.text('5 recordings waiting'), findsOneWidget);
    expect(find.text('Kept safe · unlock to read'), findsOneWidget);
    // No titles leak from behind the lock.
    expect(find.textContaining(_title), findsNothing);
    final before = routes.pushed.length;
    await tester.tap(find.text('Unlock'));
    await tester.pump();
    expect(routes.pushed.length, before + 1);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('at default text size Unlock sits trailing, and at large text stacks below subtitle without clipping',
      (tester) async {
    usage.dispose();
    usage = _Usage(true);
    await pumpRow(tester, textScale: 1, body: HomeLockedRowView(row: lockedDay(1)));
    expect(tester.getRect(find.text('Unlock')).left,
        greaterThanOrEqualTo(tester.getRect(find.text('Kept safe · unlock to read')).right));
    expect(tester.widget<Text>(find.text('1 recording waiting')).maxLines, 2);
    expect(tester.widget<Text>(find.text('Kept safe · unlock to read')).maxLines, 2);

    for (final scale in [2.0, 53 / 17]) {
      await pumpRow(tester, textScale: scale, body: HomeLockedRowView(row: lockedDay(1)));
      final titleRect = tester.getRect(find.text('1 recording waiting'));
      final subRect = tester.getRect(find.text('Kept safe · unlock to read'));
      final unlockRect = tester.getRect(find.text('Unlock'));
      expect(subRect.top, greaterThanOrEqualTo(titleRect.bottom), reason: 'subtitle sits below title at $scale');
      expect(unlockRect.top, greaterThanOrEqualTo(subRect.bottom), reason: 'Unlock stacks below subtitle at $scale');
      for (final text in ['1 recording waiting', 'Kept safe · unlock to read', 'Unlock']) {
        expect(tester.renderObject<RenderParagraph>(find.text(text)).didExceedMaxLines, isFalse,
            reason: '$text must not truncate at textScale $scale');
      }
      final unlockButton = find.ancestor(of: find.text('Unlock'), matching: find.byType(HomeRowAction));
      expect(tester.getRect(unlockButton).height, greaterThanOrEqualTo(44));
      expect(tester.getRect(unlockButton).height,
          greaterThan(tester.renderObject<RenderParagraph>(find.text('Unlock')).size.height),
          reason: 'Unlock pill must expand taller than its AX5 label instead of clipping at 44pt');
      expect(tester.takeException(), isNull);
    }
    for (final entry in {
      const Locale('de'): ('1 Aufnahme wartet', 'Sicher aufbewahrt · zum Lesen freischalten', 'Freischalten'),
      const Locale('ru'): (
        '1 ожидающая запись',
        'Надёжно сохранено · разблокируйте, чтобы прочитать',
        'Разблокировать',
      ),
    }.entries) {
      await pumpRow(tester, locale: entry.key, textScale: 53 / 17, body: HomeLockedRowView(row: lockedDay(1)));
      final (titleText, subText, btnText) = entry.value;
      expect(tester.getRect(find.text(btnText)).top, greaterThanOrEqualTo(tester.getRect(find.text(subText)).bottom));
      for (final text in [titleText, subText, btnText]) {
        expect(tester.renderObject<RenderParagraph>(find.text(text)).didExceedMaxLines, isFalse,
            reason: '$text in ${entry.key.languageCode} must not truncate at AX5');
      }
      expect(tester.takeException(), isNull);
    }
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('a build that sells no plan says the recordings are kept, with no dead action', (tester) async {
    usage.dispose();
    usage = _Usage(false);
    final routes = _Routes();
    await pumpRow(tester, observer: routes, body: HomeLockedRowView(row: lockedDay(1)));
    expect(find.text('1 recording waiting'), findsOneWidget);
    expect(find.text('Kept safe · processing paused'), findsOneWidget);
    expect(find.textContaining(RegExp('upgrade', caseSensitive: false)), findsNothing);
    final shell = tester.widget<HomeRowShell>(find.byType(HomeRowShell));
    expect(shell.onTap, isNull);
    expect(shell.trailing, isNull);
    expect(find.text('Unlock'), findsNothing);
    final before = routes.pushed.length;
    await tester.tap(find.text('1 recording waiting'));
    await tester.pumpAndSettle();
    expect(routes.pushed.length, before);
    expect(tester.takeException(), isNull);
  });

  for (final visible in [true, false]) {
    testWidgets('frost tap on a single held conversation, plans visible $visible', (tester) async {
      usage.dispose();
      usage = _Usage(visible);
      final routes = _Routes();
      await pumpRow(tester, observer: routes);
      final rect = tester.getRect(find.byType(OmiLockedPreview));
      await tester.tapAt(Offset(rect.left + 16, rect.center.dy));
      expect(routes.pushed, hasLength(visible ? 2 : 1));
      if (visible) {
        expect(routes.pushed.last, isA<OmiSheetRoute>());
        await tester.pumpWidget(const SizedBox.shrink());
      } else {
        await tester.pumpAndSettle();
        expect(find.bySemanticsLabel(RegExp(_title)), findsNothing);
        expect(tester.takeException(), isNull);
      }
    });
  }
}
