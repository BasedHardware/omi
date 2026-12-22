import 'dart:async';
import 'dart:io';

import 'package:flutter/widgets.dart';

import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/folder.dart';
import 'package:omi/main.dart';
import 'package:omi/providers/account_scope.dart';
import 'package:omi/providers/folder_provider.dart';

/// Mounted providers that are neither account-scoped nor cleared by `clearAllUserState`.
/// Adding an entry needs a reason why its state may be seen by the next account.
const _outlivesAccount = {
  'ConnectivityProvider': 'network state',
  'AuthenticationProvider': 'is the signed-in identity',
  'ConversationsV3Provider': 'keys its state by uid',
  'EpisodeProvider': 'reads are gated on the owning uid',
  'ConversationTaskPresenceProvider': 'clears itself on every auth session change',
  'OnboardingProvider': 'device pairing and permissions belong to the phone',
  'LocaleProvider': 'app setting',
  'AppearanceProvider': 'app setting',
  'AnnouncementProvider': 'app release announcements',
  'ConversationDetailProvider': 'KNOWN GAP: not reset on sign-out; it shows only the conversation opened into it',
  'AddAppProvider': 'KNOWN GAP: not reset on sign-out; holds the app-creation form',
};

/// The type each entry of the app's real provider tree provides; a proxy names it last.
/// Constructing the entries runs no `create` callback.
Set<String> _mounted() => {
      for (final entry in appProviders())
        if (entry is! AccountScopedProvider) RegExp(r'(\w+)\??>$').firstMatch(entry.runtimeType.toString())!.group(1)!,
    }..remove('AccountScope');

Set<String> _cleared() => RegExp(r'context\.read<(\w+Provider)>\(\)')
    .allMatches(File('lib/utils/auth/clear_user_state.dart').readAsStringSync())
    .map((m) => m.group(1)!)
    .toSet();

Folder _folder(String id) => Folder(
      id: id,
      name: id,
      color: '#FFFFFF',
      icon: 'folder',
      createdAt: DateTime.utc(2026),
      updatedAt: DateTime.utc(2026),
      order: 0,
      isDefault: false,
      isSystem: false,
      conversationCount: 1,
    );

void main() {
  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('every mounted provider is account-scoped, cleared on sign-out, or says why neither', () {
    final mounted = _mounted();
    expect(mounted, containsAll(_cleared()), reason: 'the parser must see the whole tree');
    expect(mounted.difference(_cleared()).difference(_outlivesAccount.keys.toSet()), isEmpty,
        reason: 'add an AccountScopedProvider in account_scope.dart');
    expect(_outlivesAccount.keys.toSet().difference(mounted), isEmpty, reason: 'stale exemption');
  });

  testWidgets('switching accounts replaces every account-scoped instance, including A to B to A', (tester) async {
    final entries = accountScopedProviders();
    final scoped = entries.whereType<AccountScopedProvider>().toList();
    late BuildContext context;
    await tester.pumpWidget(MultiProvider(
      providers: entries,
      child: Builder(builder: (c) {
        context = c;
        return const SizedBox();
      }),
    ));
    var previous = [for (final p in scoped) p.read(context.read)];
    expect(scoped, isNotEmpty);

    for (var i = 0; i < 2; i++) {
      context.read<AccountScope>().retireAccount();
      await tester.pump();
      final next = [for (final p in scoped) p.read(context.read)];
      for (var j = 0; j < next.length; j++) {
        expect(previous[j].retired, isTrue);
        expect(next[j], isNot(same(previous[j])));
        expect(next[j].retired, isFalse);
      }
      previous = next;
    }
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets("A's request that resolves after B signs in reaches neither B's state nor B's listeners", (tester) async {
    final responses = <Completer<List<Folder>>>[];
    var builds = 0;
    late BuildContext context;
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider(create: (_) => AccountScope()),
        AccountScopedProvider(() => FolderProvider(foldersFetcher: () {
              responses.add(Completer<List<Folder>>());
              return responses.last.future;
            })),
      ],
      child: Builder(builder: (c) {
        context = c;
        context.watch<FolderProvider>();
        builds++;
        return const SizedBox();
      }),
    ));
    final a = context.read<FolderProvider>();
    final loadA = a.loadFolders();
    context.read<AccountScope>().retireAccount();
    await tester.pump();
    final b = context.read<FolderProvider>();
    expect(b, isNot(same(a)));
    final settled = builds;

    responses.single.complete([_folder('account-a')]);
    await loadA;
    await tester.pump();

    expect(b.folders, isEmpty);
    expect(a.folders, isEmpty);
    expect(builds, settled);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a replacement built while A is still signing out does not reach the next account', (tester) async {
    late BuildContext context;
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider(create: (_) => AccountScope('account-a')),
        AccountScopedProvider(() => FolderProvider(foldersFetcher: () async => [_folder('account-a')])),
      ],
      child: Builder(builder: (c) {
        context = c;
        context.watch<FolderProvider>();
        return const SizedBox();
      }),
    ));
    // Sign-out clears, then waits for the recording to seal while A's token is still valid.
    context.read<AccountScope>().retireAccount();
    await tester.pump();
    final during = context.read<FolderProvider>();
    await during.loadFolders();
    expect(during.folders, isNotEmpty);

    context.read<AccountScope>().signedInAs(null);
    await tester.pump();
    final after = context.read<FolderProvider>();
    expect(after, isNot(same(during)));
    expect(after.folders, isEmpty);

    context.read<AccountScope>().signedInAs('account-b');
    await tester.pump();
    expect(context.read<FolderProvider>(), same(after), reason: 'signing in retires nothing');
    await tester.pumpWidget(const SizedBox());
  });
}
