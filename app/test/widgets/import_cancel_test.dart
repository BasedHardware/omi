import 'dart:async';
import 'dart:io';
import 'dart:ui' as ui;
import 'package:flutter/rendering.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/http/api/imports.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/import_history_page.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import '../helpers/real_fonts.dart';

const _output = String.fromEnvironment('OMI_IMPORT_RENDER_OUTPUT');
const _frame = ValueKey('import_history_frame');

Future<void> capture(WidgetTester tester, String name) async {
  if (_output.isEmpty) return;
  await tester.pump(const Duration(milliseconds: 100));
  final render = tester.renderObject<RenderRepaintBoundary>(find.byKey(_frame));
  await tester.runAsync(() async {
    final image = await render.toImage(pixelRatio: 2);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    await Directory(_output).create(recursive: true);
    await File('$_output/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
    image.dispose();
  });
}

void main() {
  setUpAll(loadFonts);
  ImportJobResponse job(ImportJobStatus status, {bool settling = false, int created = 3}) => ImportJobResponse(
      jobId: 'j1',
      status: status,
      source: ImportJobSource.transcriptFiles,
      conversationsCreated: created,
      cancellationPending: settling);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    final previousPalette = OmiColors.active;
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    addTearDown(() => OmiColors.active = previousPalette);
  });
  Future<void> open(
    WidgetTester tester, {
    required Future<List<ImportJobResponse>> Function({int limit}) load,
    required Future<ImportJobResponse?> Function(String) cancel,
  }) async {
    tester.view.physicalSize = const Size(430, 1100);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final theme = buildOmiTheme();
    await tester.pumpWidget(MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: theme.copyWith(
          textTheme: theme.textTheme.apply(fontFamily: 'Roboto'),
          appBarTheme: theme.appBarTheme.copyWith(
            titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'Roboto'),
          ),
        ),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: RepaintBoundary(key: _frame, child: ImportHistoryPage(loadJobs: load, cancelJob: cancel))));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    await tester.ensureVisible(find.byKey(const ValueKey('cancel_import_j1')));
  }

  testWidgets('cancel disables duplicate taps and keeps the confirmed result without another read', (tester) async {
    final answer = Completer<ImportJobResponse?>();
    var reads = 0;
    var cancels = 0;
    await open(tester, load: ({int limit = 50}) async {
      reads++;
      return [job(ImportJobStatus.processing)];
    }, cancel: (_) {
      cancels++;
      return answer.future;
    });
    await capture(tester, '001-mobile-android-cancel-import');
    final button = find.byKey(const ValueKey('cancel_import_j1'));
    await tester.tap(button);
    await tester.pump();
    expect(tester.widget<TextButton>(button).onPressed, isNull);
    expect(cancels, 1);
    answer.complete(job(ImportJobStatus.cancelled));
    await tester.pump();
    expect(find.text('Cancelled'), findsOneWidget);
    expect(button, findsNothing);
    await capture(tester, '002-mobile-android-import-cancelled');
    await tester.pump(const Duration(seconds: 7));
    expect(reads, 1, reason: 'a cancelled import must stop polling');
    expect(find.textContaining('3'), findsWidgets, reason: 'already imported conversations stay');
    await tester.pumpWidget(const SizedBox());
  });
  testWidgets('a failed cancellation tells the user and leaves Cancel available for retry', (tester) async {
    var attempts = 0;
    await open(tester,
        load: ({int limit = 50}) async => [job(ImportJobStatus.pending)],
        cancel: (_) async => ++attempts == 1 ? null : job(ImportJobStatus.cancelled));
    await tester.tap(find.byKey(const ValueKey('cancel_import_j1')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('Something went wrong! Please try again later.'), findsOneWidget);
    expect(tester.widget<TextButton>(find.byKey(const ValueKey('cancel_import_j1'))).onPressed, isNotNull);
    await tester.tap(find.text('Try Again'));
    await tester.pump();
    expect(attempts, 2);
    expect(find.text('Cancelled'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });
  testWidgets('a completion racing cancellation is shown as completed without a false error', (tester) async {
    var reads = 0;
    await open(tester,
        load: ({int limit = 50}) async => [job(++reads == 1 ? ImportJobStatus.processing : ImportJobStatus.completed)],
        cancel: (_) async => null);
    await tester.tap(find.byKey(const ValueKey('cancel_import_j1')));
    await tester.pump();
    expect(find.text('Completed'), findsOneWidget);
    expect(find.text('Something went wrong! Please try again later.'), findsNothing);
    expect(find.byKey(const ValueKey('cancel_import_j1')), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });
  for (final manual in [false, true]) {
    testWidgets('a stale ${manual ? 'manual' : 'polling'} response cannot undo a confirmed cancellation',
        (tester) async {
      final staleRead = Completer<List<ImportJobResponse>>();
      var reads = 0;
      await open(tester,
          load: ({int limit = 50}) async {
            if (++reads == 1) return [job(ImportJobStatus.processing)];
            return staleRead.future;
          },
          cancel: (_) async => job(ImportJobStatus.cancelled));
      Future<void>? manualRefresh;
      if (manual) {
        manualRefresh = tester.widget<RefreshIndicator>(find.byType(RefreshIndicator)).onRefresh();
        await tester.pump();
      } else {
        await tester.pump(const Duration(seconds: 3));
      }
      await tester.tap(find.byKey(const ValueKey('cancel_import_j1')));
      await tester.pump();
      staleRead.complete([job(ImportJobStatus.processing)]);
      await tester.pump();
      await manualRefresh;
      expect(find.text('Cancelled'), findsOneWidget);
      expect(find.byKey(const ValueKey('cancel_import_j1')), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });
  }

  testWidgets('cancel keeps refreshing until final worker counters are acknowledged', (tester) async {
    var reads = 0;
    await open(tester,
        load: ({int limit = 50}) async {
          reads++;
          if (reads == 1) return [job(ImportJobStatus.processing)];
          return [job(ImportJobStatus.cancelled, settling: reads < 3, created: reads < 3 ? 3 : 7)];
        },
        cancel: (_) async => job(ImportJobStatus.cancelled, settling: true));
    await tester.tap(find.byKey(const ValueKey('cancel_import_j1')));
    await tester.pump();
    expect(find.text('Cancelling…'), findsOneWidget);
    expect(find.text('Cancelled'), findsNothing);
    await capture(tester, '003-mobile-android-import-stopping');
    await tester.pump(const Duration(seconds: 3));
    expect(find.text('Cancelling…'), findsOneWidget);
    await tester.pump(const Duration(seconds: 3));
    expect(find.text('Cancelled'), findsOneWidget);
    expect(find.textContaining('7'), findsWidgets);
    await tester.pump(const Duration(seconds: 9));
    expect(reads, 3);
    await tester.pumpWidget(const SizedBox());
  });
  testWidgets('failed cancel and failed history preserve row and retry action', (tester) async {
    var reads = 0;
    var attempts = 0;
    await open(tester,
        load: ({int limit = 50}) async {
          if (++reads > 1) throw const HttpException('offline');
          return [job(ImportJobStatus.processing)];
        },
        cancel: (_) async => ++attempts == 1 ? null : job(ImportJobStatus.cancelled));
    await tester.tap(find.byKey(const ValueKey('cancel_import_j1')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('Something went wrong! Please try again later.'), findsOneWidget);
    expect(find.byKey(const ValueKey('cancel_import_j1')), findsOneWidget);
    expect(find.textContaining('3'), findsWidgets);
    await tester.tap(find.text('Try Again'));
    await tester.pump();
    expect(attempts, 2);
    expect(find.text('Cancelled'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });
  testWidgets('unacknowledged cancellation stops automatic reads and offers manual refresh', (tester) async {
    var reads = 0;
    var acknowledged = false;
    var offline = true;
    await open(tester,
        load: ({int limit = 50}) async {
          if (++reads == 1) return [job(ImportJobStatus.processing)];
          if (offline) throw const HttpException('offline');
          return [job(ImportJobStatus.cancelled, settling: !acknowledged, created: acknowledged ? 8 : 3)];
        },
        cancel: (_) async => job(ImportJobStatus.cancelled, settling: true));
    await tester.tap(find.byKey(const ValueKey('cancel_import_j1')));
    await tester.pump();
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(seconds: 3));
    }
    expect(reads, 21);
    await tester.pump(const Duration(seconds: 30));
    expect(reads, 21, reason: 'a crashed/unreachable worker cannot trigger endless polling');
    expect(find.text('Cancelling…'), findsOneWidget);
    expect(find.text('Cancelled'), findsNothing);
    expect(find.textContaining('3'), findsWidgets);
    offline = false;
    acknowledged = true;
    await tester.tap(find.byKey(const ValueKey('refresh_import_j1')));
    await tester.pump();
    expect(find.text('Cancelled'), findsOneWidget);
    expect(find.textContaining('8'), findsWidgets);
    await tester.pumpWidget(const SizedBox());
  });
}
