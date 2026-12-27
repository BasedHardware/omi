import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/providers/people_provider.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().cachedPeople = [
      for (final id in ['a', 'b']) Person(id: id, name: id, createdAt: DateTime(2026), updatedAt: DateTime(2026)),
    ];
  });

  test('pin requests are serialized per person while different people remain independent', () async {
    final first = Completer<bool>();
    final second = Completer<bool>();
    final calls = <(String, bool)>[];
    final provider = PeopleProvider(setPinned: (id, value) {
      calls.add((id, value));
      if (id == 'b') return Future.value(true);
      return calls.where((c) => c.$1 == 'a').length == 1 ? first.future : second.future;
    });
    addTearDown(provider.dispose);
    final pin = provider.setPinned('a', true);
    final unpin = provider.setPinned('a', false);
    expect(calls, [('a', true)]);
    expect(await provider.setPinned('b', true), isTrue);
    first.complete(true);
    expect(await pin, isTrue);
    await Future<void>.delayed(Duration.zero);
    expect(calls, [('a', true), ('b', true), ('a', false)]);
    second.complete(true);
    expect(await unpin, isTrue);
    expect(provider.people.first.pinned, isFalse);
    expect(SharedPreferencesUtil().cachedPeople.first.pinned, isFalse);
  });

  for (final accepted in [true, false]) {
    test('pin result ($accepted) preserves changes from a concurrent refresh', () async {
      final reply = Completer<bool>();
      final fresh = SharedPreferencesUtil().cachedPeople.first.copyWith(name: 'Updated');
      final provider = PeopleProvider(
        setPinned: (_, __) => reply.future,
        loadPeople: () async => PeopleListResponse(people: [fresh]),
      );
      addTearDown(provider.dispose);
      final pin = provider.setPinned('a', true);
      await provider.refresh();
      expect(provider.people.single.pinned, isTrue);
      expect(SharedPreferencesUtil().cachedPeople.single.pinned, isFalse);
      reply.complete(accepted);
      expect(await pin, accepted);
      for (final person in [provider.people.single, SharedPreferencesUtil().cachedPeople.single]) {
        expect(person.name, 'Updated');
        expect(person.pinned, accepted);
      }
    });
  }

  test('a refresh started before a successful pin keeps that pin only until a newer refresh', () async {
    final stale = Completer<PeopleListResponse>();
    final fresh = SharedPreferencesUtil().cachedPeople.first.copyWith(name: 'Updated');
    final provider = PeopleProvider(
      setPinned: (_, __) async => true,
      loadPeople: () => stale.future,
    );
    addTearDown(provider.dispose);
    final refresh = provider.refresh();
    expect(await provider.setPinned('a', true), isTrue);
    stale.complete(PeopleListResponse(people: [fresh]));
    await refresh;
    for (final person in [provider.people.single, SharedPreferencesUtil().cachedPeople.single]) {
      expect(person.name, 'Updated');
      expect(person.pinned, isTrue);
      expect(person.pinnedAt, isNotNull);
    }
    await provider.refresh();
    expect(provider.people.single.pinned, isFalse);
  });

  test('saving another pin does not cache a pending pin that later fails', () async {
    final reply = Completer<bool>();
    final provider = PeopleProvider(setPinned: (id, _) => id == 'a' ? reply.future : Future.value(true));
    addTearDown(provider.dispose);
    final pin = provider.setPinned('a', true);
    expect(await provider.setPinned('b', true), isTrue);
    reply.complete(false);
    expect(await pin, isFalse);
    for (final rows in [provider.people, SharedPreferencesUtil().cachedPeople]) {
      expect(rows.where((p) => p.pinned).map((p) => p.id), ['b']);
    }
  });

  for (final pinned in [true, false]) {
    test('failed pin change from $pinned rolls back even after deleting another person', () async {
      final at = pinned ? DateTime.utc(2026, 1, 2) : null;
      final rows = SharedPreferencesUtil().cachedPeople;
      rows[0] = rows.first.copyWith(pinned: pinned, pinnedAt: () => at);
      SharedPreferencesUtil().cachedPeople = rows;
      final reply = Completer<bool>();
      final provider = PeopleProvider(setPinned: (_, __) => reply.future, deletePersonById: (_) async => true);
      addTearDown(provider.dispose);
      final change = provider.setPinned('a', !pinned);
      expect(provider.people.first.pinned, !pinned);
      expect(await provider.deletePeople(['b']), 1);
      expect(SharedPreferencesUtil().cachedPeople.single.pinned, pinned);
      reply.complete(false);
      expect(await change, isFalse);
      for (final person in [provider.people.single, SharedPreferencesUtil().cachedPeople.single]) {
        expect(person.id, 'a');
        expect(person.pinned, pinned);
        expect(person.pinnedAt?.toUtc(), at);
      }
    });
  }

  test('a failed unpin restores the latest server pin timestamp', () async {
    final at = DateTime.utc(2026, 1, 2);
    final newer = DateTime.utc(2026, 1, 3);
    final original = SharedPreferencesUtil().cachedPeople.first.copyWith(pinned: true, pinnedAt: () => at);
    SharedPreferencesUtil().cachedPeople = [original];
    final reply = Completer<bool>();
    final provider = PeopleProvider(
      setPinned: (_, __) => reply.future,
      loadPeople: () async => PeopleListResponse(people: [original.copyWith(pinnedAt: () => newer)]),
    );
    addTearDown(provider.dispose);
    final change = provider.setPinned('a', false);
    await provider.refresh();
    expect(provider.people.single.pinned, isFalse);
    reply.complete(false);
    expect(await change, isFalse);
    expect(provider.people.single.pinnedAt?.toUtc(), newer);
  });

  for (final throws in [false, true]) {
    test('an older pin failure (throws=$throws) cannot roll back a newer pin', () async {
      final first = Completer<bool>();
      var calls = 0;
      final provider = PeopleProvider(setPinned: (_, __) => ++calls == 1 ? first.future : Future.value(true));
      addTearDown(provider.dispose);
      final older = provider.setPinned('a', true);
      final newer = provider.setPinned('a', true);
      if (throws) {
        first.completeError(Exception('offline'));
      } else {
        first.complete(false);
      }
      expect(await older, isFalse);
      expect(await newer, isTrue);
      expect(calls, 2);
      expect(provider.people.first.pinned, isTrue);
    });
  }
}
