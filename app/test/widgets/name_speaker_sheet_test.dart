import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/widgets/name_speaker_sheet.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/services/experiments/speaker_whole_voice_default.dart';
import 'package:omi/ui/ui.dart';

Person _person(String id, String name) =>
    Person(id: id, name: name, createdAt: DateTime(2026), updatedAt: DateTime(2026));

TranscriptSegment _seg(String id, {String? personId}) => TranscriptSegment(
      id: id,
      text: 'speech',
      speaker: 'SPEAKER_00',
      isUser: false,
      personId: personId,
      translations: [],
      start: 0,
      end: 1,
    );

Future<void> _pumpSheet(
  WidgetTester tester, {
  required List<Person> people,
  List<TranscriptSegment> segments = const [],
  SpeakerLabelSuggestionEvent? suggestion,
  Future<bool> Function()? onNotAPerson,
  Future<bool> Function(
    int speakerId,
    String personId,
    String personName,
    List<String> segmentIds,
    bool applyToSpeaker,
  )? onSpeakerAssigned,
}) async {
  final provider = PeopleProvider()..people = people;
  await tester.pumpWidget(
    ChangeNotifierProvider.value(
      value: provider,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: NameSpeakerBottomSheet(
            speakerId: 0,
            segmentId: 'seg0',
            segments: [_seg('seg0'), ...segments],
            suggestion: suggestion,
            onNotAPerson: onNotAPerson,
            onSpeakerAssigned: onSpeakerAssigned ?? (_, __, ___, ____, _____) async => false,
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

List<String> _chipNames(WidgetTester tester) =>
    tester.widgetList<OmiFilterChip>(find.byType(OmiFilterChip)).map((c) => c.label).toList();

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SpeakerWholeVoiceDefault.readFlag = (_) => false;
  });
  tearDown(() => SpeakerWholeVoiceDefault.readFlag = null);

  group('whole-voice default', () {
    TranscriptSegment line(String id, {String? personId, bool isUser = false}) =>
        _seg(id, personId: personId)..isUser = isUser;

    test('an unnamed line whose voice is all unnamed starts on the whole voice', () {
      expect(wholeVoiceByDefault([line('tap'), line('a'), line('b')], 'tap'), isTrue);
    });

    test('a sibling named to someone keeps the default on this line', () {
      expect(wholeVoiceByDefault([line('tap'), line('a', personId: 'alice')], 'tap'), isFalse);
    });

    test('a sibling marked as the wearer keeps the default on this line', () {
      expect(wholeVoiceByDefault([line('tap'), line('a', isUser: true)], 'tap'), isFalse);
    });

    test('correcting a named or wearer line starts on this line', () {
      expect(wholeVoiceByDefault([line('tap', personId: 'alice'), line('a')], 'tap'), isFalse);
      expect(wholeVoiceByDefault([line('tap', isUser: true), line('a')], 'tap'), isFalse);
    });

    test('a named line on another voice does not count', () {
      final other = line('a', personId: 'alice')
        ..speaker = 'SPEAKER_01'
        ..speakerId = 1;
      expect(wholeVoiceByDefault([line('tap'), other], 'tap'), isTrue);
    });

    test('the kill switch restores this line alone', () {
      SpeakerWholeVoiceDefault.readFlag = (key) => key == SpeakerWholeVoiceDefault.killSwitchFlag;
      expect(wholeVoiceByDefault([line('tap'), line('a')], 'tap'), isFalse);
    });

    test('an unreadable flag keeps the guarded default', () {
      SpeakerWholeVoiceDefault.readFlag = (_) => throw StateError('no flags');
      expect(SpeakerWholeVoiceDefault.enabled, isTrue);
    });

    testWidgets('whole voice names unnamed lines and the tapped label, never someone else or the wearer',
        (tester) async {
      final calls = <({List<String> ids, bool whole})>[];
      Future<void> pump(String tapped, List<TranscriptSegment> segments, {bool whole = true}) async {
        await tester.pumpWidget(ChangeNotifierProvider(
          create: (_) => PeopleProvider(),
          child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(
              body: NameSpeakerBottomSheet(
                key: UniqueKey(),
                speakerId: 0,
                segmentId: tapped,
                segments: segments,
                defaultApplyToSpeaker: whole,
                wholeRecording: true,
                onSpeakerAssigned: (_, __, ___, ids, whole) async {
                  calls.add((ids: ids, whole: whole));
                  return false;
                },
              ),
            ),
          ),
        ));
        await tester.pumpAndSettle();
        await tester.ensureVisible(find.byType(OmiButton));
        await tester.tap(find.byType(OmiButton));
        await tester.pumpAndSettle();
      }

      final voice = [
        line('unnamed'),
        line('alice', personId: 'alice'),
        line('alice-2', personId: 'alice'),
        line('wearer', isUser: true),
        line('unnamed-2'),
      ];
      // A stale or flipped "whole voice" on an unnamed line leaves every named line as it is.
      await pump('unnamed', voice);
      expect(calls.last.ids, ['unnamed', 'unnamed-2']);
      expect(calls.last.whole, isTrue);
      // Correcting a named line carries its own label's lines and the unnamed ones, never another name.
      await pump('alice', voice);
      expect(calls.last.ids, ['unnamed', 'alice', 'alice-2', 'unnamed-2']);
    });

    testWidgets('a name elsewhere in the recording turns the whole-voice default off once its lines load',
        (tester) async {
      final calls = <({List<String> ids, bool whole})>[];
      final open = [line('tap'), line('here')];
      await tester.pumpWidget(ChangeNotifierProvider(
        create: (_) => PeopleProvider(),
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: NameSpeakerBottomSheet(
              speakerId: 0,
              segmentId: 'tap',
              segments: open,
              defaultApplyToSpeaker: wholeVoiceByDefault(open, 'tap'),
              wholeRecording: true,
              loadRecordingLines: () async => [...open, line('other-member', personId: 'alice')],
              onSpeakerAssigned: (_, __, ___, ids, whole) async {
                calls.add((ids: ids, whole: whole));
                return false;
              },
            ),
          ),
        ),
      ));
      await tester.pumpAndSettle();
      expect(tester.widget<CheckboxListTile>(find.byType(CheckboxListTile).first).value, isFalse);
      await tester.ensureVisible(find.byType(OmiButton));
      await tester.tap(find.byType(OmiButton));
      await tester.pumpAndSettle();
      expect(calls.single.ids, ['tap']);
      expect(calls.single.whole, isFalse);
    });

    Future<OmiButton> pumpPending(WidgetTester tester, Completer<List<TranscriptSegment>> load,
        {bool Function()? coverage}) async {
      final open = [line('tap'), line('here')];
      await tester.pumpWidget(ChangeNotifierProvider(
        create: (_) => PeopleProvider(),
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: NameSpeakerBottomSheet(
              key: UniqueKey(),
              speakerId: 0,
              segmentId: 'tap',
              segments: open,
              defaultApplyToSpeaker: wholeVoiceByDefault(open, 'tap'),
              wholeRecording: true,
              recordingCoverageComplete: coverage,
              loadRecordingLines: () => load.future,
              onSpeakerAssigned: (_, __, ___, ids, whole) async => false,
            ),
          ),
        ),
      ));
      await tester.pump();
      return tester.widget<OmiButton>(find.byType(OmiButton));
    }

    bool wholeVoiceChecked(WidgetTester tester) =>
        tester.widget<CheckboxListTile>(find.byType(CheckboxListTile).first).value == true;

    testWidgets('a whole-voice save waits for the recording lines', (tester) async {
      final load = Completer<List<TranscriptSegment>>();
      expect((await pumpPending(tester, load)).onPressed, isNull);
      load.complete([line('tap'), line('here')]);
      await tester.pumpAndSettle();
      expect(wholeVoiceChecked(tester), isTrue);
    });

    testWidgets('a failed or incomplete recording load falls back to this line', (tester) async {
      final failed = Completer<List<TranscriptSegment>>();
      await pumpPending(tester, failed);
      failed.completeError(StateError('offline'));
      await tester.pumpAndSettle();
      expect(wholeVoiceChecked(tester), isFalse);

      final partial = Completer<List<TranscriptSegment>>();
      await pumpPending(tester, partial, coverage: () => false);
      partial.complete([line('tap'), line('here')]);
      await tester.pumpAndSettle();
      expect(wholeVoiceChecked(tester), isFalse);
    });
  });
  testWidgets('Not a Person excludes without calling person assignment and retains retry on failure', (tester) async {
    var exclusions = 0;
    var assignments = 0;
    await _pumpSheet(
      tester,
      people: [],
      onNotAPerson: () async {
        exclusions++;
        return false;
      },
      onSpeakerAssigned: (_, __, ___, ____, _____) async {
        assignments++;
        return false;
      },
    );
    final option = find.byKey(const Key('name_speaker_not_a_person'));
    expect(option, findsOneWidget);
    await tester.tap(option);
    await tester.pumpAndSettle();
    expect(exclusions, 1);
    expect(assignments, 0);
    expect(option, findsOneWidget);
  });
  testWidgets('Someone else excludes the rejected near match and requires an explicit choice', (tester) async {
    final assignments = <String>[];
    await _pumpSheet(
      tester,
      people: [_person('maya', 'Maya'), _person('sam', 'Sam')],
      suggestion: SpeakerLabelSuggestionEvent(
        speakerId: 0,
        personId: '',
        personName: 'Maya',
        segmentId: 'seg0',
        suggestedPersonId: 'maya',
      ),
      onSpeakerAssigned: (_, id, __, ___, ____) async {
        assignments.add(id);
        return false;
      },
    );
    expect(_chipNames(tester), contains('Sam'));
    expect(_chipNames(tester), isNot(contains('Maya')));
    expect(find.byType(TextField), findsNothing);
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(assignments, isEmpty);
    await tester.tap(find.text('Sam'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(assignments, ['sam']);
  });

  testWidgets('sheet closes while a speaker save is pending and the transcript rolls back on failure', (tester) async {
    final response = Completer<bool>();
    final provider = ConversationDetailProvider(
      assignSpeaker: (_, __, {isUser, personId, speakerId}) => response.future,
    );
    final conversation = ServerConversation(
      id: 'conversation',
      createdAt: DateTime(2026),
      structured: Structured('Title', ''),
      transcriptSegments: [
        TranscriptSegment(
          id: 'segment',
          text: 'Hello',
          speaker: 'SPEAKER_00',
          isUser: false,
          personId: null,
          translations: [],
          start: 0,
          end: 1,
        ),
      ],
    );
    provider.selectedDate = conversation.createdAt;
    provider.setCachedConversation(conversation);
    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider.value(value: provider),
          ChangeNotifierProvider(create: (_) => PeopleProvider()),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: Builder(
              builder: (context) => Column(
                children: [
                  Consumer<ConversationDetailProvider>(
                    builder: (_, detail, __) =>
                        Text(detail.conversation.transcriptSegments.single.isUser ? 'You' : 'Speaker'),
                  ),
                  ElevatedButton(
                    onPressed: () => showNameSpeakerSheet(
                      context,
                      speakerId: 0,
                      segmentId: 'segment',
                      segments: conversation.transcriptSegments,
                      onSpeakerAssigned: (_, personId, __, ids, ___) async {
                        final pending = provider.startSpeakerAssignment(ids, personId);
                        if (pending == null) return false;
                        unawaited(pending);
                        return true;
                      },
                    ),
                    child: const Text('Open'),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.byType(OmiButton));
    await tester.tap(find.byType(OmiButton));
    await tester.pumpAndSettle();
    expect(find.text('You'), findsOneWidget);
    expect(find.byType(NameSpeakerBottomSheet), findsNothing);
    response.complete(false);
    await tester.pumpAndSettle();
    expect(find.text('Speaker'), findsOneWidget);
    provider.dispose();
  });
  testWidgets('name-only suggestion survives initialization; failed save stays open and bulk keeps the wearer', (
    tester,
  ) async {
    final segments = [
      TranscriptSegment(
        id: 'first',
        text: 'First synthetic speech',
        speaker: 'SPEAKER_00',
        isUser: false,
        personId: null,
        start: 0,
        end: 2,
        translations: [],
      ),
      TranscriptSegment(
        id: 'wrong',
        text: 'Wrongly assigned speech',
        speaker: 'SPEAKER_00',
        isUser: true,
        personId: null,
        start: 2,
        end: 4,
        translations: [],
      ),
    ];
    final calls = <({String name, List<String> ids, bool whole})>[];
    await tester.pumpWidget(
      ChangeNotifierProvider(
        create: (_) => PeopleProvider(),
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: NameSpeakerBottomSheet(
              speakerId: 0,
              segmentId: 'first',
              segments: segments,
              suggestion: SpeakerLabelSuggestionEvent(
                speakerId: 0,
                personId: '',
                personName: 'Alex',
                segmentId: 'first',
              ),
              onSpeakerAssigned: (speaker, person, name, ids, whole) async {
                calls.add((name: name, ids: ids, whole: whole));
                return false;
              },
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Alex'), findsOneWidget);
    final save = find.byType(OmiButton);
    await tester.ensureVisible(save);
    await tester.tap(save);
    await tester.pumpAndSettle();
    expect(calls.single.name, 'Alex');
    expect(calls.single.ids, ['first']);
    expect(calls.single.whole, isFalse);
    expect(find.byType(NameSpeakerBottomSheet), findsOneWidget);
    final bulk = find.byType(CheckboxListTile).first;
    await tester.ensureVisible(bulk);
    await tester.tap(bulk);
    await tester.pumpAndSettle();
    // A line marked as the wearer is never swept into another name; the user corrects it on its own.
    expect(find.textContaining('Wrongly assigned speech'), findsNothing);
    await tester.ensureVisible(save);
    await tester.tap(save);
    await tester.pumpAndSettle();
    expect(calls.last.ids, ['first']);
    expect(calls.last.whole, isTrue);
  });

  testWidgets('unresolved speakers title reads "Name Speaker" instead of the dense tag number', (tester) async {
    Future<void> open({required bool unresolvedSpeakers, String speaker = 'SPEAKER_00'}) async {
      await tester.pumpWidget(
        ChangeNotifierProvider(
          create: (_) => PeopleProvider(),
          child: MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(
              body: Builder(
                builder: (context) => ElevatedButton(
                  onPressed: () => showNameSpeakerSheet(
                    context,
                    speakerId: 0,
                    segmentId: 'only',
                    segments: [
                      TranscriptSegment(
                        id: 'only',
                        text: 'Only synthetic speech',
                        speaker: speaker,
                        isUser: false,
                        personId: null,
                        start: 0,
                        end: 2,
                        translations: [],
                      ),
                      TranscriptSegment(
                        id: 'beside',
                        text: 'Placed with no voice',
                        speaker: 'BATCH_UNASSIGNED_unit_9',
                        isUser: false,
                        personId: null,
                        start: 5,
                        end: 6,
                        translations: [],
                      ),
                    ],
                    unresolvedSpeakers: unresolvedSpeakers,
                    onSpeakerAssigned: (_, __, ___, ____, _____) async => true,
                  ),
                  child: const Text('Open'),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('Open'));
      await tester.pumpAndSettle();
    }

    await open(unresolvedSpeakers: true);
    expect(find.text('Name Speaker'), findsOneWidget);
    expect(find.text('Tag Speaker 1'), findsNothing);
    await tester.tap(find.byType(OmiCloseButton));
    await tester.pumpAndSettle();

    await open(unresolvedSpeakers: false);
    expect(find.text('Tag Speaker 1'), findsOneWidget);
    await tester.tap(find.byType(OmiCloseButton));
    await tester.pumpAndSettle();

    await open(unresolvedSpeakers: false, speaker: 'BATCH_UNASSIGNED_unit_0');
    expect(find.text('Name Speaker'), findsOneWidget, reason: 'the line under it has no number either');
    await tester.tap(find.byType(OmiCloseButton));
    await tester.pumpAndSettle();
  });

  testWidgets('whole recording sheet selects only the exact scoped voice', (tester) async {
    final selected = <List<String>>[];
    final a = _seg('a')..speakerIdScope = 's1';
    final b = _seg('b')..speakerIdScope = 's2';
    final other = _seg('other')
      ..speaker = 'SPEAKER_2'
      ..speakerId = 2
      ..speakerIdScope = 's1';
    await tester.pumpWidget(ChangeNotifierProvider(
        create: (_) => PeopleProvider(),
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: NameSpeakerBottomSheet(
                speakerId: 0,
                segmentId: 'a',
                segments: [a, b, other],
                defaultApplyToSpeaker: true,
                wholeRecording: true,
                onSpeakerAssigned: (_, __, ___, ids, whole) async {
                  selected.add(ids);
                  return true;
                }),
          ),
        )));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.byType(OmiButton));
    await tester.tap(find.byType(OmiButton));
    await tester.pumpAndSettle();
    expect(selected.single, ['a']);
  });

  testWidgets('live default tags a single in-progress bubble as speaker-wide including later speech', (tester) async {
    final segments = [
      TranscriptSegment(
        id: 'only',
        text: 'Only synthetic speech',
        speaker: 'SPEAKER_00',
        isUser: false,
        personId: null,
        start: 0,
        end: 2,
        translations: [],
      ),
    ];
    final calls = <({List<String> ids, bool whole})>[];
    await tester.pumpWidget(
      ChangeNotifierProvider(
        create: (_) => PeopleProvider(),
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: NameSpeakerBottomSheet(
              speakerId: 0,
              segmentId: 'only',
              segments: segments,
              defaultApplyToSpeaker: true,
              onSpeakerAssigned: (speaker, person, name, ids, whole) async {
                calls.add((ids: ids, whole: whole));
                return true;
              },
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.textContaining('later speech'), findsOneWidget);
    final checkbox = tester.widget<CheckboxListTile>(find.byType(CheckboxListTile).first);
    expect(checkbox.value, isTrue);
    expect(checkbox.onChanged, isNotNull);
    await tester.ensureVisible(find.byType(OmiButton));
    await tester.tap(find.byType(OmiButton));
    await tester.pumpAndSettle();
    expect(calls.single.ids, ['only']);
    expect(calls.single.whole, isTrue);
  });

  testWidgets('detail default with one bubble stays a selected-segments edit', (tester) async {
    final segments = [
      TranscriptSegment(
        id: 'only',
        text: 'Only synthetic speech',
        speaker: 'SPEAKER_00',
        isUser: false,
        personId: null,
        start: 0,
        end: 2,
        translations: [],
      ),
    ];
    final calls = <bool>[];
    await tester.pumpWidget(
      ChangeNotifierProvider(
        create: (_) => PeopleProvider(),
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: NameSpeakerBottomSheet(
              speakerId: 0,
              segmentId: 'only',
              segments: segments,
              onSpeakerAssigned: (speaker, person, name, ids, whole) async {
                calls.add(whole);
                return true;
              },
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.byType(OmiButton));
    await tester.tap(find.byType(OmiButton));
    await tester.pumpAndSettle();
    expect(calls.single, isFalse);
  });

  testWidgets('search field appears above the threshold and filters chips case- and diacritic-insensitively', (
    tester,
  ) async {
    SharedPreferencesUtil().givenName = 'Owner';
    final people = [
      _person('p1', 'Alex'),
      _person('p2', 'Alicia'),
      _person('p3', 'Alice'),
      _person('p4', 'Bob'),
      _person('p5', 'Carol'),
      _person('p6', 'Dave'),
      _person('p7', 'Erin'),
      _person('p8', 'Frank'),
      _person('p9', 'Grace'),
      _person('p10', 'Heidi'),
      _person('p11', 'Ivan'),
      _person('p12', 'José'),
    ];
    await _pumpSheet(tester, people: people);

    expect(find.byType(TextField), findsOneWidget);
    // "+ Add Person" and "You" are present before searching.
    expect(find.text('Add Person'), findsOneWidget);
    expect(find.text('You'), findsOneWidget);

    await tester.enterText(find.byType(TextField), 'AL');
    await tester.pumpAndSettle();
    expect(_chipNames(tester), ['Add Person', 'You', 'Alex', 'Alice', 'Alicia']);
    expect(find.text('Bob'), findsNothing);

    // Diacritic-insensitive: "jose" matches "José".
    await tester.enterText(find.byType(TextField), 'jose');
    await tester.pumpAndSettle();
    expect(_chipNames(tester), ['Add Person', 'You', 'José']);

    // Clearing the query restores the full grid.
    await tester.enterText(find.byType(TextField), '');
    await tester.pumpAndSettle();
    expect(_chipNames(tester).length, 14); // Add + You + 12 people.
  });

  testWidgets('search field stays hidden at or below the threshold', (tester) async {
    SharedPreferencesUtil().givenName = 'Owner';
    final people = List.generate(10, (i) => _person('p$i', 'Person ${i.toString().padLeft(2, '0')}'));
    await _pumpSheet(tester, people: people);
    expect(find.byType(TextField), findsNothing);
    expect(_chipNames(tester).length, 12); // Add + You + 10 people.
  });

  testWidgets('no search match offers the query as a new person with the shared validation', (tester) async {
    SharedPreferencesUtil().givenName = 'Owner';
    final people = List.generate(11, (i) => _person('p$i', 'Person ${i.toString().padLeft(2, '0')}'));
    final calls = <String>[];
    await _pumpSheet(
      tester,
      people: people,
      onSpeakerAssigned: (_, __, name, ___, ____) async {
        calls.add(name);
        return true;
      },
    );

    await tester.enterText(find.byType(TextField), 'Zed');
    await tester.pumpAndSettle();
    // Only "+ Add Person" and "You" remain, plus the inline add row.
    expect(_chipNames(tester), ['Add Person', 'You']);
    final addRow = find.text('Add "Zed" as a new person');
    expect(addRow, findsOneWidget);

    await tester.tap(addRow);
    await tester.pumpAndSettle();
    expect(find.text('Zed'), findsOneWidget); // Prefilled new-person input.
    expect(find.text('Enter Person\'s Name'), findsOneWidget);

    final save = find.byType(OmiButton);
    await tester.ensureVisible(save);
    await tester.tap(save);
    await tester.pumpAndSettle();
    expect(calls.single, 'Zed');
  });

  testWidgets('adding the own name from the no-match row keeps the save disabled', (tester) async {
    SharedPreferencesUtil().givenName = 'Owner';
    final people = List.generate(11, (i) => _person('p$i', 'Person ${i.toString().padLeft(2, '0')}'));
    await _pumpSheet(tester, people: people);

    await tester.enterText(find.byType(TextField), 'Owner');
    await tester.pumpAndSettle();
    await tester.tap(find.text('Add "Owner" as a new person'));
    await tester.pumpAndSettle();
    expect(find.text('To tag yourself, please select "You" from the list.'), findsOneWidget);
    expect(tester.widget<OmiButton>(find.byType(OmiButton)).onPressed, isNull);
  });

  testWidgets('recency reorders people between "You" and in-conversation frequency', (tester) async {
    SharedPreferencesUtil().givenName = 'Owner';
    final now = DateTime.now().millisecondsSinceEpoch;
    SharedPreferencesUtil().speakerLabelLastUsedMs = {'p3': now - 1000, 'p2': now};
    await _pumpSheet(
      tester,
      people: [_person('p1', 'Alice'), _person('p2', 'Bob'), _person('p3', 'Carol')],
      segments: [
        _seg('s1', personId: 'p1'),
        _seg('s2', personId: 'p1'),
        _seg('s3', personId: 'p1'),
        _seg('s4', personId: 'p2'),
        _seg('s5', personId: 'p3'),
        _seg('s6', personId: 'p3'),
      ],
    );
    // "You" first, then most-recently-used (Bob > Carol), then frequency
    // (Alice has 3 segments but no recency).
    expect(_chipNames(tester), ['Add Person', 'You', 'Bob', 'Carol', 'Alice']);
  });

  testWidgets('grid is capped and a "Show all" chip expands it inline', (tester) async {
    SharedPreferencesUtil().givenName = 'Owner';
    final people = List.generate(26, (i) => _person('p${i + 1}', 'Person ${(i + 1).toString().padLeft(2, '0')}'));
    await _pumpSheet(tester, people: people);

    // Add + "You" + first 24 people + expander.
    expect(_chipNames(tester).length, 27);
    expect(find.text('Person 24'), findsOneWidget);
    expect(find.text('Person 25'), findsNothing);
    expect(find.text('Show all 26 people'), findsOneWidget);

    await tester.ensureVisible(find.text('Show all 26 people'));
    await tester.tap(find.text('Show all 26 people'));
    await tester.pumpAndSettle();
    expect(_chipNames(tester).length, 28); // Add + "You" + all 26 people.
    expect(find.text('Person 26'), findsOneWidget);
    expect(find.text('Show all 26 people'), findsNothing);
  });

  testWidgets('searching shows every match without the cap', (tester) async {
    SharedPreferencesUtil().givenName = 'Owner';
    final people = List.generate(26, (i) => _person('p${i + 1}', 'Person ${(i + 1).toString().padLeft(2, '0')}'));
    await _pumpSheet(tester, people: people);

    await tester.enterText(find.byType(TextField), 'Person 2');
    await tester.pumpAndSettle();
    // Person 20..26 all match; no cap, no expander while searching.
    expect(_chipNames(tester), [
      'Add Person',
      'You',
      ...List.generate(7, (i) => 'Person ${(20 + i).toString().padLeft(2, '0')}'),
    ]);
    expect(find.text('Show all 26 people'), findsNothing);
  });

  testWidgets('successful save records speaker label recency', (tester) async {
    SharedPreferencesUtil().givenName = 'Owner';
    await _pumpSheet(
      tester,
      people: [_person('p1', 'Alice'), _person('p3', 'Carol')],
      onSpeakerAssigned: (_, personId, __, ___, ____) async {
        return personId == 'p3';
      },
    );

    await tester.ensureVisible(find.text('Carol'));
    await tester.tap(find.text('Carol'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.byType(OmiButton));
    await tester.tap(find.byType(OmiButton));
    await tester.pumpAndSettle();

    final lastUsed = SharedPreferencesUtil().speakerLabelLastUsedMs;
    expect(lastUsed.containsKey('p3'), isTrue);
    expect(lastUsed['p3'], greaterThan(0));
  });

  testWidgets('failed save does not record speaker label recency', (tester) async {
    SharedPreferencesUtil().givenName = 'Owner';
    await _pumpSheet(
      tester,
      people: [_person('p1', 'Alice'), _person('p3', 'Carol')],
      onSpeakerAssigned: (_, __, ___, ____, _____) async => false,
    );

    await tester.ensureVisible(find.text('Carol'));
    await tester.tap(find.text('Carol'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.byType(OmiButton));
    await tester.tap(find.byType(OmiButton));
    await tester.pumpAndSettle();

    expect(SharedPreferencesUtil().speakerLabelLastUsedMs, isEmpty);
    expect(find.byType(NameSpeakerBottomSheet), findsOneWidget);
  });
}
