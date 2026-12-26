import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/pages/settings/settings_attention.dart';

// The Home gear's dot (David, 2026-12-06): orange for something to do, accent for news, and nothing
// for audio waiting on the server (that wait is not an input here at all).
void main() {
  SettingsAttention dot({bool failed = false, bool phone = false, bool app = false, bool firmware = false}) =>
      settingsAttention(failedUnseen: failed, onlyOnPhone: phone, appUpdate: app, firmwareUpdate: firmware);

  test('nothing to say: no dot', () {
    expect(dot(), SettingsAttention.none);
  });

  test('a failed conversation or summary, or audio kept only on this phone, is something to do', () {
    expect(dot(failed: true), SettingsAttention.action);
    expect(dot(phone: true), SettingsAttention.action);
  });

  test('an app or firmware update is news', () {
    expect(dot(app: true), SettingsAttention.info);
    expect(dot(firmware: true), SettingsAttention.info);
  });

  test('something to do wins over news', () {
    expect(dot(failed: true, app: true, firmware: true), SettingsAttention.action);
    expect(dot(phone: true, firmware: true), SettingsAttention.action);
  });

  group('needsRetryInActivity', () {
    ServerConversation convo({
      ConversationStatus status = ConversationStatus.completed,
      bool summaryRetryable = false,
      bool deleted = false,
      bool discarded = false,
    }) =>
        ServerConversation(
          id: 'c',
          createdAt: DateTime.utc(2026, 12, 6),
          structured: Structured('Standup', ''),
          status: status,
          summaryRetryable: summaryRetryable,
          deleted: deleted,
          discarded: discarded,
        );

    test('a failed summary or a failed conversation needs Try Again', () {
      expect(needsRetryInActivity(convo(summaryRetryable: true)), isTrue);
      expect(needsRetryInActivity(convo(status: ConversationStatus.failed)), isTrue);
    });

    test('a finished conversation, a deleted or a discarded one does not', () {
      expect(needsRetryInActivity(convo()), isFalse);
      expect(needsRetryInActivity(convo(summaryRetryable: true, deleted: true)), isFalse);
      expect(needsRetryInActivity(convo(summaryRetryable: true, discarded: true)), isFalse);
    });
  });
}
