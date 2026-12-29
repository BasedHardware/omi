import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/gen/conversation_wire.g.dart' as wire;
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_selection.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/gen/siri_pigeon.g.dart';
import 'package:omi/services/siri_integration.dart';

class _SiriConversationHost extends SiriIndexApi {
  final conversations = <String, SiriConversation>{};

  @override
  Future<void> upsertConversations(String uid, List<SiriConversation> rows) async {
    for (final row in rows) {
      conversations[row.id] = row;
    }
  }
}

/// A conversation whose first-party summary lives entirely in `sections`, with
/// whatever app results the case under test needs.
ServerConversation _conversation({List<AppResponse> appResults = const []}) {
  final structured = Structured('Sprint sync', 'Short compatibility paragraph.', emoji: '🧠');
  structured.sections = [
    const wire.GeneratedSection(
      heading: 'Decisions',
      bodyMarkdown: 'Ship the beta on Friday',
      sourceSegmentIds: ['segment-1'],
    ),
  ];
  return ServerConversation(
    id: 'conv-1',
    // Siri drops conversations older than 180 days, so a fixed date fails once it is that old.
    createdAt: DateTime.now().toUtc().subtract(const Duration(days: 1)),
    structured: structured,
    appResults: appResults,
  );
}

ConversationDetailProvider _providerFor(ServerConversation conversation) {
  final provider = ConversationDetailProvider();
  addTearDown(provider.dispose);
  provider.selectedDate = conversationLocalDayKey(conversation.createdAt);
  provider.setCachedConversation(conversation);
  return provider;
}

class _PersistingProvider extends ConversationDetailProvider {
  _PersistingProvider(this.handler);

  final Future<bool> Function(String conversationId, String? appId, String content) handler;

  @override
  Future<bool> persistSummaryEdit(String conversationId, String? appId, String content) {
    return handler(conversationId, appId, content);
  }
}

class _TitlePersistingProvider extends ConversationDetailProvider {
  @override
  Future<bool> persistTitleEdit(String conversationId, String title) async => true;
}

ConversationDetailProvider _providerWithPersistence(
  ServerConversation conversation,
  Future<bool> Function(String conversationId, String? appId, String content) handler,
) {
  final provider = _PersistingProvider(handler);
  addTearDown(provider.dispose);
  provider.selectedDate = conversationLocalDayKey(conversation.createdAt);
  provider.setCachedConversation(conversation);
  return provider;
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('an app result with empty content is not treated as the summary', () {
    // Regression: the old selector returned appResults[0] unconditionally.
    // A result with empty content then carried a non-null appId, which
    // suppressed the structured sections (AppResultDetailWidget only renders
    // them when appId == null) while the empty content sent the widget into its
    // "no summary available for this app" placeholder — a conversation with a
    // full sections summary rendered as having no summary at all.
    final conversation = _conversation(appResults: [AppResponse('   ', appId: 'app-1')]);

    final summary = _providerFor(conversation).getSummarySelection();

    expect(summary.kind, ConversationSummaryKind.overview);
    expect(summary.appId, isNull);
    expect(summary.content, 'Short compatibility paragraph.');
  });

  test('the first app result that carries content is the summary', () {
    final conversation = _conversation(
      appResults: [
        AppResponse('', appId: 'empty-app'),
        AppResponse('App summary', appId: 'app-2'),
      ],
    );

    final summary = _providerFor(conversation).getSummarySelection();

    expect(summary.appId, 'app-2');
    expect(summary.content, 'App summary');
  });

  test('sections alone still produce a first-party summary when no app ran', () {
    final conversation = _conversation();

    final summary = _providerFor(conversation).getSummarySelection();

    expect(summary.kind, ConversationSummaryKind.overview);
    expect(summary.appId, isNull);
    expect(summary.content, 'Short compatibility paragraph.');
  });

  test('confirmed first-party summary edit updates Siri projection', () async {
    SharedPreferences.setMockInitialValues({'uid': 'summary-owner'});
    await SharedPreferencesUtil.init();
    final host = _SiriConversationHost();
    SiriIntegration.testInstance = SiriIntegration.forTest(host, 'summary-owner');
    addTearDown(() => SiriIntegration.testInstance = null);
    final conversation = _conversation();
    final provider = _providerWithPersistence(conversation, (_, __, ___) async => true);

    await provider.saveEditingSummarySelection(provider.getSummarySelection(), 'Edited overview');
    await SiriIntegration.current.drainIndexForTest();

    expect(host.conversations['conv-1']?.summary, 'Edited overview');
  });

  test('confirmed title edit updates Siri projection', () async {
    SharedPreferences.setMockInitialValues({'uid': 'summary-owner'});
    await SharedPreferencesUtil.init();
    final host = _SiriConversationHost();
    SiriIntegration.testInstance = SiriIntegration.forTest(host, 'summary-owner');
    addTearDown(() => SiriIntegration.testInstance = null);
    final conversation = _conversation();
    final provider = _TitlePersistingProvider();
    addTearDown(provider.dispose);
    provider.selectedDate = conversationLocalDayKey(conversation.createdAt);
    provider.setCachedConversation(conversation);

    expect(await provider.saveTitle('Edited title'), isTrue);
    await SiriIntegration.current.drainIndexForTest();
    expect(host.conversations['conv-1']?.title, 'Edited title');
  });

  test('late title confirmation cannot publish into another account index', () async {
    SharedPreferences.setMockInitialValues({'uid': 'summary-owner'});
    await SharedPreferencesUtil.init();
    final host = _SiriConversationHost();
    SiriIntegration.testInstance = SiriIntegration.forTest(host, 'different-owner');
    addTearDown(() => SiriIntegration.testInstance = null);
    final conversation = _conversation();
    final provider = _TitlePersistingProvider();
    addTearDown(provider.dispose);
    provider.selectedDate = conversationLocalDayKey(conversation.createdAt);
    provider.setCachedConversation(conversation);

    expect(await provider.saveTitle('Old owner title'), isTrue);
    expect(host.conversations, isEmpty);
  });

  test('duplicate app ids are read-only instead of editing the first match', () async {
    final conversation = _conversation(
      appResults: [
        AppResponse('First app summary', appId: 'duplicate'),
        AppResponse('Second app summary', appId: 'duplicate'),
      ],
    );
    final provider = _providerFor(conversation);
    final selection = provider.getSummarySelection();

    expect(selection.canEdit(conversation), isFalse);
    await provider.saveEditingSummarySelection(selection, 'Edited summary');

    expect(conversation.appResults[0].content, 'First app summary');
    expect(conversation.appResults[1].content, 'Second app summary');
  });

  test('a stale app selection cannot edit after its result changes', () async {
    final conversation = _conversation(appResults: [AppResponse('Original app summary', appId: 'app-1')]);
    final provider = _providerFor(conversation);
    final selection = provider.getSummarySelection();
    conversation.appResults[0].content = 'Refreshed app summary';

    expect(selection.canEdit(conversation), isFalse);
    await provider.saveEditingSummarySelection(selection, 'Edited summary');

    expect(conversation.appResults[0].content, 'Refreshed app summary');
  });

  test('a successful first-party edit clears sections and preserves unrelated state', () async {
    final conversation = _conversation();
    final action = ActionItem('Follow up', completed: false);
    final event = Event('Review', DateTime.utc(2026, 7, 2), 30);
    conversation.structured.actionItems = [action];
    conversation.structured.events = [event];
    var persistCalls = 0;
    String? persistedConversationId;
    String? persistedAppId;
    String? persistedContent;
    final provider = _providerWithPersistence(conversation, (conversationId, appId, content) async {
      persistCalls++;
      persistedConversationId = conversationId;
      persistedAppId = appId;
      persistedContent = content;
      return true;
    });
    final selection = provider.getSummarySelection();

    await provider.saveEditingSummarySelection(selection, 'Edited overview');

    expect(conversation.structured.overview, 'Edited overview');
    expect(conversation.structured.sections, isEmpty);
    expect(conversation.structured.actionItems.single, same(action));
    expect(conversation.structured.events.single, same(event));
    expect(persistCalls, 1);
    expect(persistedConversationId, 'conv-1');
    expect(persistedAppId, isNull);
    expect(persistedContent, 'Edited overview');
  });

  test('a failed first-party edit restores the previous overview and sections', () async {
    final conversation = _conversation();
    final oldOverview = conversation.structured.overview;
    final oldSections = List<Section>.from(conversation.structured.sections);
    final provider = _providerWithPersistence(conversation, (conversationId, appId, content) async => false);
    final selection = provider.getSummarySelection();

    await provider.saveEditingSummarySelection(selection, 'Edited overview');

    expect(conversation.structured.overview, oldOverview);
    expect(conversation.structured.sections, orderedEquals(oldSections));
  });

  test('app edits preserve first-party sections and unrelated state', () async {
    final conversation = _conversation(appResults: [AppResponse('App original', appId: 'app-1')]);
    final action = ActionItem('Follow up', completed: false);
    final event = Event('Review', DateTime.utc(2026, 7, 2), 30);
    conversation.structured.actionItems = [action];
    conversation.structured.events = [event];
    final oldSections = List<Section>.from(conversation.structured.sections);
    var persistCalls = 0;
    String? persistedConversationId;
    String? persistedAppId;
    String? persistedContent;
    final provider = _providerWithPersistence(conversation, (conversationId, appId, content) async {
      persistCalls++;
      persistedConversationId = conversationId;
      persistedAppId = appId;
      persistedContent = content;
      return true;
    });
    final selection = provider.getSummarySelection();

    await provider.saveEditingSummarySelection(selection, 'Edited app summary');

    expect(conversation.appResults.single.content, 'Edited app summary');
    expect(conversation.structured.sections, orderedEquals(oldSections));
    expect(conversation.structured.actionItems.single, same(action));
    expect(conversation.structured.events.single, same(event));
    expect(persistCalls, 1);
    expect(persistedConversationId, 'conv-1');
    expect(persistedAppId, 'app-1');
    expect(persistedContent, 'Edited app summary');
  });

  test('a failed edit does not roll back over a refreshed conversation', () async {
    final conversation = _conversation();
    final completion = Completer<bool>();
    final provider = _providerWithPersistence(conversation, (conversationId, appId, content) => completion.future);
    final selection = provider.getSummarySelection();
    final saveFuture = provider.saveEditingSummarySelection(selection, 'Edited overview');

    final refreshed = _conversation();
    refreshed.structured.overview = 'Refreshed overview';
    provider.setCachedConversation(refreshed);
    completion.complete(false);
    await saveFuture;

    expect(refreshed.structured.overview, 'Refreshed overview');
    expect(refreshed.structured.sections, isNotEmpty);
  });

  test('a failed edit does not roll back over a newer edit on the same conversation', () async {
    final conversation = _conversation();
    final completion = Completer<bool>();
    final provider = _providerWithPersistence(conversation, (conversationId, appId, content) => completion.future);
    final selection = provider.getSummarySelection();
    final saveFuture = provider.saveEditingSummarySelection(selection, 'First edit');

    conversation.structured.overview = 'Newer edit';
    completion.complete(false);
    await saveFuture;

    expect(conversation.structured.overview, 'Newer edit');
  });

  group('a summary edit that did not save', () {
    String? kept(ConversationDetailProvider provider, {String id = 'conv-1', String? appId}) =>
        provider.unsavedSummaryEdit(id, appId)?.content;

    List<String> errorsOf(ConversationDetailProvider provider) {
      final errors = <String>[];
      provider.addListener(() {
        final error = provider.error;
        if (error == null) return;
        provider.clearError();
        errors.add(error);
      });
      return errors;
    }

    test('is kept per summary: a second failure and a discard leave the first one alone', () async {
      final conversation = _conversation(appResults: [
        AppResponse('One', appId: 'app-1'),
        AppResponse('Two', appId: 'app-2'),
      ]);
      var online = false;
      final saved = <String?, String>{};
      final provider = _providerWithPersistence(conversation, (id, appId, content) async {
        if (online) saved[appId] = content;
        return online;
      });
      ConversationSummarySelection select(int index) => ConversationSummarySelection(
          kind: ConversationSummaryKind.app,
          content: conversation.appResults[index].content,
          appId: conversation.appResults[index].appId,
          resultIndex: index);
      await provider.saveEditingSummarySelection(select(0), 'First rewrite');
      await provider.saveEditingSummarySelection(select(1), 'Second rewrite');
      expect(kept(provider, appId: 'app-1'), 'First rewrite');
      expect(kept(provider, appId: 'app-2'), 'Second rewrite');

      provider.discardUnsavedSummaryEdit(provider.unsavedSummaryEdit('conv-1', 'app-2')!);
      expect(kept(provider, appId: 'app-2'), isNull);
      await provider.saveEditingSummarySelection(select(1), 'Second rewrite');
      expect(kept(provider, appId: 'app-1'), 'First rewrite');

      online = true;
      provider.clearError();
      final errors = errorsOf(provider);
      expect(provider.lastUnsavedSummaryEdit?.content, 'Second rewrite', reason: 'the message is about the last one');
      await provider.retryUnsavedSummaryEdit(provider.lastUnsavedSummaryEdit!);
      expect(saved, {'app-2': 'Second rewrite'}, reason: 'Try Again saves the edit it was offered for');
      expect(errors, ['SUMMARY_EDIT_FAILED'], reason: 'the other edit now gets its own message');
      await provider.retryUnsavedSummaryEdit(provider.lastUnsavedSummaryEdit!);
      expect(saved, {'app-1': 'First rewrite', 'app-2': 'Second rewrite'});
      expect(errors, hasLength(1));
      expect(kept(provider, appId: 'app-1'), isNull);
      expect(kept(provider, appId: 'app-2'), isNull);
    });

    test('is let go alone when another summary holds the same rewrite', () async {
      final conversation = _conversation(appResults: [
        AppResponse('One', appId: 'app-1'),
        AppResponse('Two', appId: 'app-2'),
      ]);
      final provider = _providerWithPersistence(conversation, (_, __, ___) async => false);
      for (var i = 0; i < 2; i++) {
        final result = conversation.appResults[i];
        await provider.saveEditingSummarySelection(
          ConversationSummarySelection(
              kind: ConversationSummaryKind.app, content: result.content, appId: result.appId, resultIndex: i),
          'Same rewrite',
        );
      }
      final first = provider.unsavedSummaryEdit('conv-1', 'app-1')!;
      provider.discardUnsavedSummaryEdit(first);
      expect(kept(provider, appId: 'app-1'), isNull);
      expect(kept(provider, appId: 'app-2'), 'Same rewrite');
      provider.discardUnsavedSummaryEdit(first);
      expect(kept(provider, appId: 'app-2'), 'Same rewrite');
    });

    test('is not sent by a Try Again that was offered for something else', () async {
      final conversation = _conversation();
      final other = ServerConversation(
          id: 'conv-2', createdAt: conversation.createdAt, structured: Structured('Other', 'Other overview'));
      final sent = <(String, String)>[];
      var online = false;
      final provider = _providerWithPersistence(conversation, (id, _, content) async {
        if (online) sent.add((id, content));
        return online;
      });
      await provider.saveEditingSummarySelection(provider.getSummarySelection(), 'First rewrite');
      final offered = provider.lastUnsavedSummaryEdit!;
      await provider.saveEditingSummarySelection(provider.getSummarySelection(), 'Newer rewrite');
      online = true;
      await provider.retryUnsavedSummaryEdit(offered);
      expect(sent, isEmpty, reason: 'a newer rewrite of the same summary replaced it');
      expect(kept(provider), 'Newer rewrite');

      final newer = provider.lastUnsavedSummaryEdit!;
      online = false;
      provider.setCachedConversation(other);
      await provider.saveEditingSummarySelection(provider.getSummarySelection(), 'Rewrite of the other');
      online = true;
      await provider.retryUnsavedSummaryEdit(newer);
      expect(sent, isEmpty, reason: 'another conversation is open');
      expect(kept(provider), 'Newer rewrite');
      expect(kept(provider, id: 'conv-2'), 'Rewrite of the other');
    });

    test('never leaves an unsaved text on screen as if it were saved', () async {
      final conversation = _conversation();
      final answers = [Completer<bool>(), Completer<bool>()];
      var calls = 0;
      final provider = _providerWithPersistence(conversation, (_, __, ___) => answers[calls++].future);
      final errors = errorsOf(provider);
      final first = provider.saveEditingSummarySelection(provider.getSummarySelection(), 'First rewrite');
      final second = provider.saveEditingSummarySelection(provider.getSummarySelection(), 'Second rewrite');
      answers[0].complete(false);
      await first;
      expect(conversation.structured.overview, 'Second rewrite');
      answers[1].complete(false);
      await second;
      expect(conversation.structured.overview, 'Short compatibility paragraph.');
      expect(conversation.structured.sections, isNotEmpty);
      expect(kept(provider), 'Second rewrite');
      expect(errors, ['SUMMARY_EDIT_FAILED']);
    });

    test('is kept when a refresh replaced the conversation meanwhile', () async {
      final answer = Completer<bool>();
      final provider = _providerWithPersistence(_conversation(), (_, __, ___) => answer.future);
      final errors = errorsOf(provider);
      final save = provider.saveEditingSummarySelection(provider.getSummarySelection(), 'My rewrite');
      provider.setCachedConversation(_conversation());
      answer.complete(false);
      await save;
      expect(kept(provider), 'My rewrite');
      expect(errors, ['SUMMARY_EDIT_FAILED']);
    });

    test('is announced on return when the reader had opened another conversation', () async {
      final answer = Completer<bool>();
      final conversation = _conversation();
      final provider = _providerWithPersistence(conversation, (_, __, ___) => answer.future);
      final errors = errorsOf(provider);
      final save = provider.saveEditingSummarySelection(provider.getSummarySelection(), 'My rewrite');
      final other = ServerConversation(
          id: 'conv-2', createdAt: conversation.createdAt, structured: Structured('Other', 'Other overview'));
      provider.setCachedConversation(other);
      answer.complete(false);
      await save;
      expect(conversation.structured.overview, 'Short compatibility paragraph.');
      expect(kept(provider, id: 'conv-2'), isNull);
      provider.announceUnsavedSummaryEdit('conv-2');
      expect(errors, isEmpty, reason: 'the message belongs to the other conversation');

      provider.setCachedConversation(conversation);
      provider.announceUnsavedSummaryEdit('conv-1');
      expect(errors, ['SUMMARY_EDIT_FAILED']);
      expect(kept(provider), 'My rewrite');
    });

    for (final refused in [true, false]) {
      test('Try Again never overwrites a summary that changed ${refused ? 'before' : 'after'} the first save',
          () async {
        final conversation = _conversation();
        final sent = <String>[];
        var online = false;
        final provider = _providerWithPersistence(conversation, (_, __, content) async {
          sent.add(content);
          return online;
        });
        final selection = provider.getSummarySelection();
        if (refused) conversation.structured.overview = 'Newer summary';
        await provider.saveEditingSummarySelection(selection, 'My rewrite');
        final edit = provider.lastUnsavedSummaryEdit!;
        expect(provider.canRetryUnsavedSummaryEdit(edit), !refused,
            reason: 'a changed summary is no connection problem');
        conversation.structured.overview = 'Newer summary';
        sent.clear();
        online = true;

        await provider.retryUnsavedSummaryEdit(edit);
        expect(sent, isEmpty);
        expect(conversation.structured.overview, 'Newer summary');
        expect(provider.canRetryUnsavedSummaryEdit(edit), isFalse);
        expect(provider.error, 'SUMMARY_EDIT_FAILED');
        expect(kept(provider), 'My rewrite');

        // The reader opened the editor over the newer summary and decided.
        await provider.saveEditingSummarySelection(provider.getSummarySelection(), 'My rewrite');
        expect(sent, ['My rewrite']);
        expect(conversation.structured.overview, 'My rewrite');
      });
    }

    test('is saved when it was written over a rewrite that failed while the editor was open', () async {
      final conversation = _conversation();
      final first = Completer<bool>();
      final sent = <String>[];
      final provider = _providerWithPersistence(conversation, (_, __, content) {
        sent.add(content);
        return sent.length == 1 ? first.future : Future.value(true);
      });
      final save = provider.saveEditingSummarySelection(provider.getSummarySelection(), 'First rewrite');
      final overFirst = provider.getSummarySelection();
      first.complete(false);
      await save;
      await provider.saveEditingSummarySelection(overFirst, 'Second rewrite');
      expect(sent, ['First rewrite', 'Second rewrite']);
      expect(conversation.structured.overview, 'Second rewrite');
      expect(provider.hasUnsavedSummaryEdit('conv-1'), isFalse);
    });

    test('comes back in the summary that replaced the one it was written for', () async {
      final conversation = _conversation();
      final provider = _providerWithPersistence(conversation, (_, __, ___) async => false);
      await provider.saveEditingSummarySelection(provider.getSummarySelection(), 'My rewrite');
      provider.setCachedConversation(_conversation(appResults: [AppResponse('App summary', appId: 'app-1')]));
      expect(provider.canRetryUnsavedSummaryEdit(provider.lastUnsavedSummaryEdit!), isFalse);
      expect(kept(provider, appId: 'app-1'), 'My rewrite');
    });

    test('is not kept when it fails after the account is gone', () async {
      final answer = Completer<bool>();
      final conversation = _conversation();
      final provider = _PersistingProvider((_, __, ___) => answer.future)
        ..selectedDate = conversationLocalDayKey(conversation.createdAt)
        ..setCachedConversation(conversation);
      final save = provider.saveEditingSummarySelection(provider.getSummarySelection(), 'My rewrite');
      provider.dispose();
      answer.complete(false);
      await save;
      expect(kept(provider), isNull);
    });
  });
}
