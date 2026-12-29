import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/people_provider.dart';

class _UnreachableApiEnv implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  final alice = Person(
    id: 'person-alice',
    name: 'Alice',
    createdAt: DateTime(2026, 1, 1),
    updatedAt: DateTime(2026, 1, 1),
  );
  final bob = Person(id: 'person-bob', name: 'Bob', createdAt: DateTime(2026, 1, 1), updatedAt: DateTime(2026, 1, 1));

  setUpAll(() {
    Env.init(_UnreachableApiEnv());
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().cachedPeople = [alice, bob];
  });

  test('accepted rename preserves verified sample metadata in provider and cache', () async {
    final person = Person(
        id: 'voice',
        name: 'Old',
        createdAt: DateTime(2026),
        updatedAt: DateTime(2026),
        speechSamples: ['sample.wav'],
        speechSampleTranscripts: ['Synthetic sample'],
        speechSamplesVersion: 3,
        colorIdx: 2);
    SharedPreferencesUtil().cachedPeople = [person];
    final provider = PeopleProvider(renamePerson: (id, name) async => true);
    await provider.updatePersonProvider(person, 'New');
    for (final saved in [provider.people.single, SharedPreferencesUtil().cachedPeople.single]) {
      expect(saved.name, 'New');
      expect(saved.speechSamples, ['sample.wav']);
      expect(saved.speechSampleTranscripts, ['Synthetic sample']);
      expect(saved.speechSamplesVersion, 3);
      expect(saved.colorIdx, 2);
    }
  });

  test('saving a rename after a failed pin does not restore the pin', () async {
    final reply = Completer<bool>();
    final provider = PeopleProvider(setPinned: (_, __) => reply.future, renamePerson: (_, __) async => true);
    addTearDown(provider.dispose);
    final pin = provider.setPinned(alice.id, true);
    final dialogPerson = provider.people.first;
    expect(dialogPerson.pinned, isTrue);
    reply.complete(false);
    expect(await pin, isFalse);

    expect(await provider.updatePersonProvider(dialogPerson, 'Alicia'), isTrue);
    for (final person in [provider.people.first, SharedPreferencesUtil().cachedPeople.first]) {
      expect(person.name, 'Alicia');
      expect(person.pinned, isFalse);
      expect(person.pinnedAt, isNull);
    }
  });

  test('rename preserves a pending pin until its failure rolls back only the pin', () async {
    final renameReply = Completer<bool>();
    final pinReply = Completer<bool>();
    final provider = PeopleProvider(setPinned: (_, __) => pinReply.future, renamePerson: (_, __) => renameReply.future);
    addTearDown(provider.dispose);
    final rename = provider.updatePersonProvider(provider.people.first, 'Alicia');
    final pin = provider.setPinned(alice.id, true);
    renameReply.complete(true);
    expect(await rename, isTrue);
    expect(provider.people.first.pinned, isTrue);
    expect(SharedPreferencesUtil().cachedPeople.first.pinned, isFalse);

    pinReply.complete(false);
    expect(await pin, isFalse);
    for (final person in [provider.people.first, SharedPreferencesUtil().cachedPeople.first]) {
      expect(person.name, 'Alicia');
      expect(person.pinned, isFalse);
      expect(person.pinnedAt, isNull);
    }
  });

  test('saving a rename does not restore a sample deleted while the dialog was open', () async {
    SharedPreferencesUtil().cachedPeople = [
      alice.copyWith(speechSamples: ['sample.wav'])
    ];
    final provider = PeopleProvider(
      renamePerson: (_, __) async => true,
      deleteSample: (_, __, ___) async => true,
      loadPeople: () async => null,
    );
    addTearDown(provider.dispose);
    final dialogPerson = provider.people.single;
    await provider.deletePersonSample(alice.id, 'sample.wav');
    expect(provider.people.single.speechSamples, isEmpty);

    expect(await provider.updatePersonProvider(dialogPerson, 'Alicia'), isTrue);
    for (final person in [provider.people.single, SharedPreferencesUtil().cachedPeople.single]) {
      expect(person.name, 'Alicia');
      expect(person.speechSamples, isEmpty);
    }
  });

  test('a rename the server did not accept keeps the old name', () async {
    final provider = PeopleProvider();

    await provider.updatePersonProvider(provider.people.first, 'Alicia');

    expect(provider.loading, isFalse);
    expect(provider.people.map((person) => person.name), ['Alice', 'Bob']);
    expect(SharedPreferencesUtil().cachedPeople.map((person) => person.name), ['Alice', 'Bob']);
  });

  test('a delete the server did not accept puts the person back', () async {
    final provider = PeopleProvider();

    await provider.deletePersonProvider(provider.people.firstWhere((person) => person.id == bob.id));

    expect(provider.people.map((person) => person.id), [alice.id, bob.id]);
    expect(SharedPreferencesUtil().cachedPeople.map((person) => person.id), [alice.id, bob.id]);
  });

  test('a sample is not taken for the one another phone moved into its place', () async {
    Person voice(List<String> names, int signature) => Person(
          id: 'voice',
          name: 'Alice',
          createdAt: DateTime(2026),
          updatedAt: DateTime(2026),
          speechSamples: [for (final name in names) 'https://example.invalid/u/people_profiles/p/$name?sig=$signature'],
        );
    // Another phone removed a.wav; this one still shows both.
    final stored = ['b.wav'];
    final sent = <(int, String)>[];
    final provider = PeopleProvider(
      deleteSample: (_, index, sampleId) async {
        sent.add((index, sampleId));
        if (stored[index] != sampleId) return false; // 409
        stored.removeAt(index);
        return true;
      },
      loadPeople: () async => PeopleListResponse(people: [voice(stored, 2)]),
    );
    provider.people = [
      voice(['a.wav', 'b.wav'], 1),
    ];

    await provider.deletePersonSample('voice', provider.people.single.speechSamples!.first);
    expect(sent, [(0, 'a.wav')]);
    expect(stored, ['b.wav']);
    expect(provider.people.single.speechSamples, [contains('/b.wav')], reason: 'the list was read again');
  });

  test('after a lost answer no sample is deleted until the list was read again', () async {
    final stored = ['a.wav', 'b.wav', 'c.wav'];
    Person voice() => Person(
          id: 'voice',
          name: 'Alice',
          createdAt: DateTime(2026),
          updatedAt: DateTime(2026),
          speechSamples: [...stored],
        );
    var reachable = true, loads = 0;
    final provider = PeopleProvider(
      // The server deletes what is at that position; the first answer is lost.
      deleteSample: (_, index, __) async {
        stored.removeAt(index);
        return stored.length < 2;
      },
      loadPeople: () async {
        loads++;
        return reachable ? PeopleListResponse(people: [voice()]) : null;
      },
    );
    provider.people = [voice()];

    reachable = false;
    await provider.deletePersonSample('voice', 'a.wav');
    expect(loads, 1, reason: 'the list is read again');
    await provider.deletePersonSample('voice', 'b.wav');
    expect(stored, ['b.wav', 'c.wav'], reason: 'its position is not known, so nothing is sent');

    reachable = true;
    await provider.deletePersonSample('voice', 'b.wav');
    expect(stored, ['c.wav']);
    expect(provider.people.single.speechSamples, ['c.wav']);
  });

  test('a late refresh cannot restore a sample after the post-delete reload', () async {
    final stale = Completer<PeopleListResponse>();
    final original = Person.fromJson({
      ...alice.toJson(),
      'speech_samples': ['a.wav'],
    });
    SharedPreferencesUtil().cachedPeople = [original];
    var reads = 0;
    final provider = PeopleProvider(
      deleteSample: (_, __, ___) async => true,
      loadPeople: () => ++reads == 1 ? stale.future : Future.value(PeopleListResponse(people: [alice])),
    );
    addTearDown(provider.dispose);
    final refresh = provider.refresh();
    await provider.deletePersonSample(alice.id, 'a.wav');
    stale.complete(PeopleListResponse(people: [original]));
    await refresh;
    for (final person in [provider.people.single, SharedPreferencesUtil().cachedPeople.single]) {
      expect(person.speechSamples ?? [], isEmpty);
    }
  });

  test('a failed reload cannot pair a deleted transcript with the next sample', () async {
    SharedPreferencesUtil().cachedPeople = [
      Person(
        id: 'voice',
        name: 'Test',
        createdAt: DateTime(2026),
        updatedAt: DateTime(2026),
        speechSamples: ['a.wav', 'b.wav'],
        speechSampleTranscripts: ['first', 'second'],
      ),
    ];
    final provider = PeopleProvider(deleteSample: (_, __, ___) async => true, loadPeople: () async => null);
    addTearDown(provider.dispose);
    await provider.deletePersonSample('voice', 'a.wav');
    for (final person in [provider.people.single, SharedPreferencesUtil().cachedPeople.single]) {
      expect(person.speechSamples, ['b.wav']);
      expect(person.speechSampleTranscripts, ['second']);
    }
  });

  test('deleting one of several samples keeps readiness until refresh', () async {
    final person = Person(
      id: 'voice',
      name: 'Alice',
      createdAt: DateTime(2026),
      updatedAt: DateTime(2026),
      speechSamples: ['a.wav', 'b.wav'],
      speechSamplesVersion: 3,
      voiceReadiness: 'ready',
    );
    SharedPreferencesUtil().cachedPeople = [person];
    final provider = PeopleProvider(
      deleteSample: (id, idx, _) async => true,
      loadPeople: () async => PeopleListResponse(people: [
        Person(
          id: 'voice',
          name: 'Alice',
          createdAt: DateTime(2026),
          updatedAt: DateTime(2026),
          speechSamples: ['b.wav'],
          speechSamplesVersion: 3,
          voiceReadiness: 'ready',
        ),
      ]),
    );
    provider.people = [
      Person(
        id: person.id,
        name: person.name,
        createdAt: person.createdAt,
        updatedAt: person.updatedAt,
        speechSamples: ['a.wav', 'b.wav'],
        speechSamplesVersion: 3,
        voiceReadiness: 'ready',
      ),
    ];
    await provider.deletePersonSample('voice', 'a.wav');
    expect(provider.people.single.voiceReadiness, 'ready');
    expect(provider.people.single.speechSamples, ['b.wav']);
  });

  test('deleting the last sample paints not_learned then refreshes', () async {
    final person = Person(
      id: 'voice',
      name: 'Alice',
      createdAt: DateTime(2026),
      updatedAt: DateTime(2026),
      speechSamples: ['a.wav'],
      speechSamplesVersion: 3,
      voiceReadiness: 'ready',
    );
    SharedPreferencesUtil().cachedPeople = [person];
    Person? optimistic;
    final provider = PeopleProvider(
      deleteSample: (id, idx, _) async => true,
      loadPeople: () async {
        optimistic = SharedPreferencesUtil().cachedPeople.single;
        return PeopleListResponse(people: [
          Person(
            id: 'voice',
            name: 'Alice',
            createdAt: DateTime(2026),
            updatedAt: DateTime(2026),
            speechSamples: const [],
            speechSamplesVersion: 3,
            voiceReadiness: 'not_learned',
          ),
        ]);
      },
    );
    provider.people = [
      Person(
        id: person.id,
        name: person.name,
        createdAt: person.createdAt,
        updatedAt: person.updatedAt,
        speechSamples: ['a.wav'],
        speechSamplesVersion: 3,
        voiceReadiness: 'ready',
      ),
    ];
    await provider.deletePersonSample('voice', 'a.wav');
    expect(optimistic?.voiceReadiness, 'not_learned');
    expect(provider.people.single.voiceReadiness, 'not_learned');
    expect(provider.people.single.speechSamples, isEmpty);
  });

  test('a refused edit is reported to the caller', () async {
    final provider = PeopleProvider(renamePerson: (_, __) async => false);
    expect(await provider.updatePersonProvider(alice, 'Alicia'), isFalse);
  });
}
