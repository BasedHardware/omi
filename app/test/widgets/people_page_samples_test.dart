import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:just_audio/just_audio.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/speaker_tag_prompts_wire.g.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/person_detail_page.dart';
import 'package:omi/pages/settings/person_name_dialog.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/speaker_tag_prompts_provider.dart';

import '../helpers/summary_fixtures.dart';

class _UnreachableApiEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _People extends PeopleProvider {
  _People(List<Person> seeded) : super(loadPeople: () async => PeopleListResponse(people: seeded));

  final List<(int, int)> played = [];
  final List<(String, String)> deletedSamples = [];

  @override
  Future<void> initialize() {
    loading = true;
    return setPeople();
  }

  @override
  Future<void> playPause(int personIndex, int fileIndex, String path) async => played.add((personIndex, fileIndex));

  @override
  Future<void> deletePersonSample(String personId, String sampleUrl) async => deletedSamples.add((personId, sampleUrl));
}

/// Starts "playback" without a real player; the end of a sample comes from [samplePlayerStates].
class _PlayingPeople extends PeopleProvider {
  _PlayingPeople(List<Person> seeded, Stream<PlayerState> states)
      : super(loadPeople: () async => PeopleListResponse(people: seeded), samplePlayerStates: states);

  @override
  Future<void> playPause(int personIdx, int sampleIdx, String fileUrl) async {
    currentPlayingPersonIndex = personIdx;
    currentPlayingIndex = sampleIdx;
    isPlaying = true;
    notifyListeners();
  }
}

Person _alex() => Person(
      id: 'p1',
      name: 'Alex',
      createdAt: DateTime.utc(2026, 9, 1),
      updatedAt: DateTime.utc(2026, 9, 1),
      speechSamples: const ['https://example.invalid/sample-0.wav'],
      speechSampleTranscripts: const ['Hello there'],
    );

Widget _page(PeopleProvider people) => MultiProvider(
      providers: [
        ChangeNotifierProvider<PeopleProvider>.value(value: people),
        ChangeNotifierProvider<ConnectivityProvider>(create: (_) => ConnectivityProvider()),
        ChangeNotifierProvider<SpeakerTagPromptsProvider>(
          create: (_) => SpeakerTagPromptsProvider(
            fetchSettings: () async =>
                const ApiFailure<GeneratedVoiceProfileSettings>(ApiProblem(ApiProblemKind.transport)),
          ),
        ),
      ],
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: [Locale('en')],
        home: PersonDetailPage(personId: 'p1'),
      ),
    );

/// Tapping a voice sample plays it; deleting is the labelled trailing control behind a confirm
/// (hub #6 — a tap used to open the delete dialog).
void main() {
  setUpAll(() => Env.init(_UnreachableApiEnv()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('a failed refresh keeps conversations until page one succeeds', (tester) async {
    await tester.binding.setSurfaceSize(const Size(480, 1400));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final people = _People([_alex()]);
    addTearDown(people.dispose);
    await people.setPeople();
    var calls = 0;
    await tester.pumpWidget(ChangeNotifierProvider<PeopleProvider>.value(
      value: people,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: PersonDetailPage(
          personId: 'p1',
          loadPage: (page) async {
            expect(page, 1);
            if (++calls == 2) return const ConversationSearchResult.failure();
            return ConversationSearchResult(
              items: [summaryConversation(title: 'Result $calls')],
              currentPage: 1,
              totalPages: 1,
              outcome: ConversationSearchResultOutcome.success,
            );
          },
        ),
      ),
    ));
    await tester.pumpAndSettle();
    final refresh = tester.widget<RefreshIndicator>(find.byType(RefreshIndicator)).onRefresh;
    expect(find.text('Result 1'), findsOneWidget);
    await refresh();
    await tester.pumpAndSettle();
    expect(find.text('Result 1'), findsOneWidget);
    await refresh();
    await tester.pumpAndSettle();
    expect(find.text('Result 1'), findsNothing);
    expect(find.text('Result 3'), findsOneWidget);
  });

  testWidgets('scrolling after a failed refresh does not replace three pages with page one', (tester) async {
    final people = _People([_alex()]);
    addTearDown(people.dispose);
    await people.setPeople();
    final requests = <int>[];
    await tester.pumpWidget(ChangeNotifierProvider<PeopleProvider>.value(
      value: people,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: PersonDetailPage(
          personId: 'p1',
          loadPage: (page) async {
            requests.add(page);
            if (requests.length == 4) return const ConversationSearchResult.failure();
            return ConversationSearchResult(
              items: [for (var i = 0; i < 20; i++) summaryConversation(id: '$page-$i', title: 'Row $page-$i')],
              currentPage: page,
              totalPages: 3,
              outcome: ConversationSearchResultOutcome.success,
            );
          },
        ),
      ),
    ));
    await tester.pumpAndSettle();
    final scroll = tester.widget<ListView>(find.byType(ListView)).controller!;
    Future<void> scrollToEnd() async {
      scroll.jumpTo(scroll.position.maxScrollExtent);
      await tester.pumpAndSettle();
    }

    await scrollToEnd();
    await scrollToEnd();
    expect(requests, [1, 2, 3]);
    scroll.jumpTo(0);
    await tester.widget<RefreshIndicator>(find.byType(RefreshIndicator)).onRefresh();
    await tester.pumpAndSettle();
    await scrollToEnd();
    expect(requests, [1, 2, 3, 1]);
    expect(find.text('Row 3-19'), findsOneWidget);
  });

  testWidgets('tapping a sample plays it and delete asks first', (tester) async {
    final people = _People([
      Person(
        id: 'p1',
        name: 'Alex',
        createdAt: DateTime.utc(2026, 9, 1),
        updatedAt: DateTime.utc(2026, 9, 1),
        speechSamples: const ['https://example.invalid/sample-0.wav'],
        speechSampleTranscripts: const ['Hello there'],
      ),
    ]);
    addTearDown(people.dispose);
    await people.setPeople();

    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider<PeopleProvider>.value(value: people),
          ChangeNotifierProvider<ConnectivityProvider>(create: (_) => ConnectivityProvider()),
          ChangeNotifierProvider<SpeakerTagPromptsProvider>(
            create: (_) => SpeakerTagPromptsProvider(
              fetchSettings: () async =>
                  const ApiFailure<GeneratedVoiceProfileSettings>(ApiProblem(ApiProblemKind.transport)),
            ),
          ),
        ],
        child: const MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: [Locale('en')],
          home: PersonDetailPage(personId: 'p1'),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Sample 1'), findsOneWidget);
    expect(find.text('Tap to delete'), findsNothing);

    await tester.tap(find.text('Sample 1'));
    await tester.pumpAndSettle();
    expect(people.played, [(0, 0)]);
    expect(find.text('Delete Sample?'), findsNothing, reason: 'a tap plays, it never deletes');

    await tester.tap(find.byTooltip('Delete sample'));
    await tester.pumpAndSettle();
    expect(find.text('Delete Sample?'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(people.deletedSamples, isEmpty);

    await tester.tap(find.byTooltip('Delete sample'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Delete'));
    await tester.pumpAndSettle();
    expect(people.deletedSamples, [('p1', 'https://example.invalid/sample-0.wav')]);
  });

  testWidgets('two samples deleted in quick succession are the two that were chosen', (tester) async {
    // Signed URLs are reissued on every load; only their path names the sample.
    final stored = ['a', 'b', 'c'];
    var loads = 0;
    final gates = <Completer<void>>[];
    Person alex() => Person(
          id: 'p1',
          name: 'Alex',
          createdAt: DateTime.utc(2026, 9, 1),
          updatedAt: DateTime.utc(2026, 9, 1),
          speechSamples: [for (final name in stored) 'https://example.invalid/$name.wav?signature=$loads'],
        );
    final people = PeopleProvider(
      loadPeople: () async {
        loads++;
        return PeopleListResponse(people: [alex()]);
      },
      // The server deletes whatever is at that position when the request arrives.
      deleteSample: (_, index, __) async {
        final gate = Completer<void>();
        gates.add(gate);
        await gate.future;
        stored.removeAt(index);
        return true;
      },
    );
    addTearDown(people.dispose);
    await people.setPeople();
    await tester.pumpWidget(_page(people));
    await tester.pumpAndSettle();

    for (final row in [0, 1]) {
      await tester.tap(find.byTooltip('Delete sample').at(row));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Delete'));
      await tester.pumpAndSettle();
    }
    for (var i = 0; i < gates.length; i++) {
      gates[i].complete();
      await tester.pumpAndSettle();
    }

    expect(stored, ['c'], reason: 'the sample nobody deleted must survive');
    expect(people.people.single.speechSamples, hasLength(1));
  });

  testWidgets('a voice sample that plays to the end shows Play again', (tester) async {
    final states = StreamController<PlayerState>();
    addTearDown(states.close);
    final people = _PlayingPeople([_alex()], states.stream);
    addTearDown(people.dispose);
    await people.initialize();

    await tester.pumpWidget(_page(people));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Sample 1'));
    await tester.pumpAndSettle();
    expect(find.byTooltip('Pause'), findsOneWidget);

    states.add(PlayerState(false, ProcessingState.completed));
    await tester.pumpAndSettle();
    expect(people.isPlaying, isFalse);
    expect(find.byTooltip('Pause'), findsNothing, reason: 'the row must not keep a pause icon for a finished sample');
    expect(find.byTooltip('Play'), findsOneWidget);
  });

  testWidgets('a name that was not saved stays in the open dialog', (tester) async {
    final people = PeopleProvider(
      loadPeople: () async => PeopleListResponse(people: [_alex()]),
      renamePerson: (_, __) async => false,
    );
    addTearDown(people.dispose);
    await people.setPeople();
    await tester.pumpWidget(_page(people));
    await tester.pumpAndSettle();
    final context = tester.element(find.byType(PersonDetailPage));
    unawaited(showPersonNameDialog(context, people, person: people.people.single));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextFormField), 'Alexandra');
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(find.text('Alexandra'), findsOneWidget);
    expect(find.text('Failed to save. Please check your connection.'), findsOneWidget);
  });

  testWidgets('a voice sample that cannot load gives up the previous pause icon and says so', (tester) async {
    final people = PeopleProvider(
      loadPeople: () async => PeopleListResponse(people: [_alex()]),
      loadSample: (_) async => throw PlayerException(404, 'expired', null),
    );
    addTearDown(people.dispose);
    await people.setPeople();
    people
      ..currentPlayingPersonIndex = 0
      ..currentPlayingIndex = 5
      ..isPlaying = true;

    await tester.pumpWidget(_page(people));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Sample 1'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));

    expect(people.isPlaying, isFalse);
    expect(people.currentPlayingIndex, isNull);
    expect(find.text('Error loading audio'), findsOneWidget);
  });
}
