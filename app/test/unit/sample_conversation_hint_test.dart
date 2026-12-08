import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/conversations/home/sample_conversation_hint.dart';

ServerConversation _conversation(String id, {bool sample = false, bool discarded = false}) {
  final at = DateTime.utc(2026, 12, 8, 12);
  return ServerConversation(
    id: id,
    createdAt: at,
    startedAt: at,
    finishedAt: at,
    structured: Structured('Title $id', 'Overview'),
    discarded: discarded,
    externalIntegration: sample ? ConversationExternalData(text: '', onboardingSample: 'v1') : null,
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('target', () {
    test('points at the sample while it is Home\'s only conversation', () {
      final sample = _conversation('s', sample: true);
      expect(SampleConversationHint.target([sample], answered: false), same(sample));
    });

    test('hides once the owner has a real conversation too', () {
      expect(SampleConversationHint.target([_conversation('real'), _conversation('s', sample: true)], answered: false),
          isNull);
    });

    test('a hidden row does not count against the sample', () {
      final sample = _conversation('s', sample: true);
      expect(
          SampleConversationHint.target([_conversation('d', discarded: true), sample], answered: false), same(sample));
    });

    test('never for a real only conversation, an empty or unloaded list, or once answered', () {
      expect(SampleConversationHint.target([_conversation('real')], answered: false), isNull);
      expect(SampleConversationHint.target(const [], answered: false), isNull);
      expect(SampleConversationHint.target(null, answered: false), isNull);
      expect(SampleConversationHint.target([_conversation('s', sample: true)], answered: true), isNull);
    });
  });

  test('answering is remembered per account', () async {
    expect(SampleConversationHint.answered('owner-a'), isFalse);
    await SampleConversationHint.answer('owner-a');
    expect(SampleConversationHint.answered('owner-a'), isTrue);
    expect(SampleConversationHint.answered('owner-b'), isFalse);
    // No signed-in account: nothing to point at.
    expect(SampleConversationHint.answered(''), isTrue);
  });

  test('the sample marker survives the stored-conversation round trip', () {
    final sample = _conversation('s', sample: true);
    final restored = ServerConversation.fromJson(sample.toJson());
    expect(restored.isOnboardingSample, isTrue);
    expect(ServerConversation.fromJson(_conversation('real').toJson()).isOnboardingSample, isFalse);
  });

  test('the server marker is read from external_data', () {
    final data = ConversationExternalData.fromJson({'onboarding_sample': 'v1'});
    expect(data.onboardingSample, 'v1');
    expect(ConversationExternalData.fromJson({'text': 'imported'}).onboardingSample, isNull);
  });

  test('the sample hint is the last prompt: every other prompt wins the one slot', () {
    HomePrompt? prompt({bool p = false, bool v = false, bool m = false, bool r = false, bool l = false}) => homePrompt(
          paymentIssue: p,
          voiceProfileMissing: v,
          freeMinutesWarning: m,
          lockedToday: l,
          reviewWaiting: r,
          sampleConversation: true,
        );
    expect(prompt(), HomePrompt.sampleConversation);
    expect(prompt(r: true), HomePrompt.review);
    expect(prompt(l: true), HomePrompt.lockedRow);
    expect(prompt(m: true), HomePrompt.freeMinutes);
    expect(prompt(v: true), HomePrompt.voiceProfile);
    expect(prompt(p: true), HomePrompt.payment);
  });
}
