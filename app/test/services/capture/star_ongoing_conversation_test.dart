// A pendant double-tap set to "Star conversation" stars the conversation being spoken, by id: an
// earlier one that is still processing arrives first and must not take the star.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/services/capture/capture_external_actions.dart';

import '../../support/capture/capture_replay_world.dart';

ServerConversation _conversation(String id) => ServerConversation(
      id: id,
      createdAt: DateTime(2026, 12, 25),
      structured: Structured('Title', 'Overview'),
    );

class _Shown extends NoopCaptureExternalActions {
  final ids = <String>[];

  @override
  void upsertConversation(ServerConversation conversation) => ids.add(conversation.id);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory dir;
  late CaptureReplayWorld world;
  late List<String> starred;
  var saves = true;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    dir = await Directory.systemTemp.createTemp('star-ongoing-');
    world = await CaptureReplayWorld.boot(tempDir: dir);
    starred = [];
    saves = true;
    world.controller.starRequest = (id, _) async {
      starred.add(id);
      return saves;
    };
  });

  tearDown(() async {
    await world.dispose();
    await dir.delete(recursive: true);
  });

  Future<ServerConversation> arrives(String id) async {
    final conversation = _conversation(id);
    world.controller.onMessageEventReceived(ConversationEvent(memory: conversation, messages: const []));
    await world.settle();
    return conversation;
  }

  test('an earlier conversation that arrives first does not take the star', () async {
    world.controller.applyInProgressConversation(_conversation('now'));
    world.controller.markConversationForStarring();

    expect((await arrives('earlier')).starred, isFalse);
    expect((await arrives('now')).starred, isTrue);
    expect(starred, ['now']);
    expect(world.controller.isConversationMarkedForStarring, isFalse);
  });

  test('a mark made before the conversation has an id follows it once it has one', () async {
    world.controller.markConversationForStarring();
    world.controller.applyInProgressConversation(_conversation('now'));

    await arrives('earlier');
    await arrives('now');

    expect(starred, ['now']);
  });

  test('a star the server did not save is not shown, and is sent again when the conversation returns', () async {
    world.controller.applyInProgressConversation(_conversation('now'));
    world.controller.markConversationForStarring();
    saves = false;
    expect((await arrives('now')).starred, isFalse);

    saves = true;
    expect((await arrives('now')).starred, isTrue);
  });

  for (final next in ['first', 'second']) {
    test('a conversation starred while signed in as first is shown to $next: ${next == 'first'}', () async {
      final shown = _Shown();
      world.controller.externalActions = shown;
      SharedPreferencesUtil().uid = 'first';
      world.controller.starRequest = (_, __) async {
        SharedPreferencesUtil().uid = next;
        return true;
      };
      world.controller.markConversationForStarring();

      await arrives('now');

      expect(shown.ids, next == 'first' ? ['now'] : isEmpty);
    });
  }

  test('sign-out forgets the mark', () async {
    world.controller.markConversationForStarring();
    await world.controller.clearUserData();

    await arrives('next-account');

    expect(starred, isEmpty);
  });
}
