import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/audio.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/playback/audio_unavailable_line.dart';
import 'package:omi/services/playback/local_conversation_audio.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart';

const _sentence = "Audio for this recording isn't available. Your transcript is safe.";
const _id = 'conv-words';

/// Ended three days ago, six minutes long, words from start to end, no sound.
final _start = DateTime.now().toUtc().subtract(const Duration(days: 3));

Map<String, dynamic> _line(int index, double start, double end) => {
      'id': 's$index',
      'text': 'We agreed on the next step.',
      'speaker': 'SPEAKER_00',
      'speaker_id': 0,
      'is_user': true,
      'start': start,
      'end': end,
    };

const _absent = Object();

const _onPhone = {
  'device_class': 'phone',
  'generated_at': '2026-12-01T00:00:00Z',
  'model_id': 'local',
  'runtime': 'local',
};

/// A server answer; [changes] replaces fields and [_absent] leaves one out.
ServerConversation _conversation([Map<String, dynamic> changes = const {}]) {
  final json = <String, dynamic>{
    'id': _id,
    'created_at': _start.toIso8601String(),
    'started_at': _start.toIso8601String(),
    'finished_at': _start.add(const Duration(minutes: 6)).toIso8601String(),
    'structured': {'title': 'Weekly review', 'overview': ''},
    'status': 'completed',
    'source': 'omi',
    'transcript_segments': [for (var i = 0; i < 4; i++) _line(i, i * 90.0, i * 90.0 + 60)],
    'audio_files': <Object>[],
    'private_cloud_sync_enabled': true,
    'capture_coverage': 'mapped',
    ...changes,
  }..removeWhere((_, value) => identical(value, _absent));
  return ServerConversation.fromJson(json);
}

final Map<String, dynamic> _listedFile = {
  'audio_files': [
    {
      'id': 'a',
      'uid': 'uid',
      'conversation_id': _id,
      'chunk_timestamps': [_start.millisecondsSinceEpoch / 1000],
      'provider': 'gcs',
      'started_at': _start.toIso8601String(),
      'duration': 360.0,
    },
  ],
};

AudioUrlsResponse _urls({String? file, String? dense, int? pollAfterMs}) => AudioUrlsResponse(
      files: [if (file != null) AudioFileUrlInfo(id: 'a', status: file, duration: 360)],
      conversationAudio: dense == null ? null : ConversationAudioUrlInfo(status: dense),
      pollAfterMs: pollAfterMs,
    );

Wal _wal({
  int offset = 0,
  WalStatus status = WalStatus.synced,
  WalStorage storage = WalStorage.disk,
  bool removed = false,
  String? conversationId,
  String? clockRun,
  String owner = 'uid',
  bool? capturedOnDeviceOnly,
  bool holdForUser = false,
  bool onDeviceOnly = false,
  bool keptForAllowance = false,
  Map<String, dynamic>? onDeviceConversation,
}) {
  final wal = Wal(
    timerStart: _start.millisecondsSinceEpoch ~/ 1000 + offset,
    codec: BleAudioCodec.opus,
    seconds: 60,
    status: status,
    storage: storage,
    device: 'omi',
    filePath: 'audio_omi_$offset.bin',
    conversationId: conversationId,
    clockRun: clockRun,
    ownerUid: owner,
    capturedOnDeviceOnly: capturedOnDeviceOnly,
    holdForUser: holdForUser,
    onDeviceOnly: onDeviceOnly,
    keptForAllowance: keptForAllowance,
  )..onDeviceConversation = onDeviceConversation;
  if (removed) wal.markAudioReclaimed();
  return wal;
}

void main() {
  var fetches = 0;

  setUp(() async {
    PlatformManager.initializeForLocalHarness();
    SharedPreferences.setMockInitialValues({'uid': 'uid'});
    await SharedPreferencesUtil.init();
    RetentionTuning.resetForTesting();
    RetentionTuning.apply({'audio_unavailable_line': 1});
    fetches = 0;
  });

  tearDown(() {
    RetentionTuning.resetForTesting();
    TranscriptionPendingConversations.unmark(_id);
    AudioUnavailableLine.phoneHoldsNothing = AudioUnavailableLine.ledgerHoldsNothing;
  });

  Future<void> pumpBar(
    WidgetTester tester,
    ServerConversation conversation, {
    List<Wal> ledger = const [],
    bool? savesSound = true,
    ConversationTab tab = ConversationTab.transcript,
    FutureOr<ApiResult<AudioUrlsResponse>> Function()? answer,
    Locale locale = const Locale('en'),
    UserProvider? user,
  }) async {
    AudioUnavailableLine.phoneHoldsNothing =
        (c) async => !ledger.any((wal) => AudioUnavailableLine.mayHoldSound(wal, c, 'uid'));
    final account = user ?? UserProvider(privateCloudSyncFetcher: () async => savesSound);
    if (user == null) {
      addTearDown(account.dispose);
      await account.loadPrivateCloudSyncStatus();
    }
    await tester.pumpWidget(ChangeNotifierProvider<UserProvider>.value(
      value: account,
      child: MaterialApp(
        locale: locale,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: Align(
            alignment: Alignment.bottomCenter,
            child: ConversationBottomBar(
              mode: ConversationBottomBarMode.detail,
              selectedTab: tab,
              onTabSelected: (_) {},
              onStopPressed: () {},
              conversation: conversation,
              findLocalAudio: (_) async => LocalConversationAudio.none,
              fetchAudioUrls: (_) async {
                fetches++;
                return await (answer?.call() ?? ApiSuccess(_urls()));
              },
            ),
          ),
        ),
      ),
    ));
    await tester.pump();
    await tester.pump();
  }

  void expectLine() {
    expect(find.text(_sentence), findsOneWidget);
    expect(find.byKey(const ValueKey('detail_audio_player')), findsNothing);
    expect(find.byKey(const ValueKey('detail_ask_omi_round')), findsOneWidget);
  }

  void expectBarAsBefore() {
    expect(find.text(_sentence), findsNothing);
    expect(find.byKey(const ValueKey('detail_audio_player')), findsNothing);
    expect(find.byKey(const ValueKey('detail_ask_omi')), findsOneWidget);
  }

  testWidgets('complete words, no sound anywhere: the line stands beside Ask Omi, quiet, nothing to press',
      (tester) async {
    await pumpBar(tester, _conversation());
    expectLine();
    expect(tester.widget<Text>(find.text(_sentence)).style!.color, OmiColors.textSecondary);
    final area = find.byKey(const ValueKey('detail_audio_unavailable'));
    expect(find.descendant(of: area, matching: find.byType(Icon)), findsNothing);
    expect(find.descendant(of: area, matching: find.byType(InkWell)), findsNothing);
    expect(find.text('Try Again'), findsNothing);
  });

  testWidgets('the switch is off by default, and off means nothing is even asked', (tester) async {
    RetentionTuning.apply(null);
    await pumpBar(tester, _conversation());
    expectBarAsBefore();
    expect(fetches, 0);
  });

  testWidgets('not on the Summary tab', (tester) async {
    await pumpBar(tester, _conversation(), tab: ConversationTab.summary);
    expectBarAsBefore();
  });

  final now = DateTime.now().toUtc();
  final unproven = <String, Map<String, dynamic>>{
    // The words are missing in part, or nobody says they are complete.
    'coverage incomplete': {'capture_coverage': 'incomplete'},
    'coverage unknown': {'capture_coverage': 'unknown'},
    'coverage absent': {'capture_coverage': _absent},
    'marked partial': {
      'record_audio_partial': {
        'version': 1,
        'reason': 'tail_lost_or_unproven',
        'generation': 0,
        'applied_generation': 0
      },
    },
    'no words': {'transcript_segments': <Object>[]},
    'words not loaded': {'transcript_segments': _absent},
    'a long stretch without words in the middle': {
      'transcript_segments': [_line(0, 0, 60), _line(1, 200, 350)],
    },
    'a long stretch without words at the end': {
      'transcript_segments': [_line(0, 0, 100), _line(1, 110, 200)],
    },
    'a long stretch without words at the start': {
      'transcript_segments': [_line(0, 130, 350)],
    },
    'a short recording without words': {
      'finished_at': _start.add(const Duration(minutes: 1)).toIso8601String(),
      'transcript_segments': <Object>[],
    },
    'no recorded start': {'started_at': null},
    'no recorded end': {'finished_at': null},
    // Something is still running or held.
    'processing': {'status': 'processing'},
    'in progress': {'status': 'in_progress'},
    'failed': {'status': 'failed'},
    'processing deferred': {'processing_deferred': true},
    'transcription overdue': {'transcription_wait': 'overdue'},
    'a transcription state this app does not know': {'transcription_wait': 'new_state'},
    'still recording': {'recording': true},
    'held for the allowance': {'transcription_admission': 'allowance_held'},
    'still transcribing on Home': {'home_step': 'transcribing'},
    'tile still writing': {'tile_state': 'writing'},
    'recording pieces': {
      'recording_pieces': [
        {'recording_id': 'r', 'audio_file_id': 'a', 'start': 0.0, 'end': 360.0},
      ],
    },
    'locked': {'is_locked': true},
    'discarded': {'discarded': true},
    // Sound may still arrive.
    'ended a short time ago': {
      'finished_at': now.subtract(const Duration(hours: 23)).toIso8601String(),
      'started_at': now.subtract(const Duration(hours: 23, minutes: 6)).toIso8601String(),
    },
    'reached the server a short time ago': {
      'created_at': now.subtract(const Duration(hours: 1)).toIso8601String(),
    },
    // The person's own choice.
    'sound was not saved for this recording': {'private_cloud_sync_enabled': false},
    'processed on the phone': {
      'client_processing': {
        'schema_version': 1,
        'transcript_sha256': 'x',
        'structure': {'title': 'Weekly review'},
        'provenance': _onPhone,
      },
    },
    'made on the phone': {'on_device_provenance': _onPhone},
    'a phone-only row': {'id': 'ondevice-1'},
  };
  for (final MapEntry(key: name, value: changes) in unproven.entries) {
    testWidgets('no line: $name', (tester) async {
      await pumpBar(tester, _conversation(changes));
      expectBarAsBefore();
      expect(fetches, 0, reason: 'the server is asked last');
    });
  }

  testWidgets('no line: the server just said this recording is not transcribed yet', (tester) async {
    TranscriptionPendingConversations.mark(_id);
    addTearDown(() => TranscriptionPendingConversations.unmark(_id));
    await pumpBar(tester, _conversation());
    expectBarAsBefore();
    TranscriptionPendingConversations.unmark(_id);
  });

  testWidgets('no line on lines carried over from an older copy', (tester) async {
    final row = _conversation({'transcript_segments': <Object>[]}).keepingTranscriptOf(_conversation());
    expect(row.transcriptCarried, isTrue);
    await pumpBar(tester, row);
    expectBarAsBefore();
  });

  testWidgets("a cached copy never shows the line; the server's copy then does", (tester) async {
    final user = UserProvider(privateCloudSyncFetcher: () async => true);
    addTearDown(user.dispose);
    await user.loadPrivateCloudSyncStatus();
    await pumpBar(tester, ServerConversation.fromJson(_conversation(_listedFile).toJson()), user: user);
    expectBarAsBefore();
    expect(fetches, 0);
    await pumpBar(tester, _conversation(), user: user);
    expectLine();
  });

  testWidgets('the line goes when the sound arrives', (tester) async {
    final user = UserProvider(privateCloudSyncFetcher: () async => true);
    addTearDown(user.dispose);
    await user.loadPrivateCloudSyncStatus();
    await pumpBar(tester, _conversation(), user: user);
    expectLine();
    await pumpBar(tester, _conversation(_listedFile), user: user);
    expect(find.text(_sentence), findsNothing);
    expect(find.byKey(const ValueKey('detail_audio_player')), findsOneWidget);
  });

  testWidgets('the line goes when a newer copy no longer qualifies, and when the switch goes off', (tester) async {
    final user = UserProvider(privateCloudSyncFetcher: () async => true);
    addTearDown(user.dispose);
    await user.loadPrivateCloudSyncStatus();
    await pumpBar(tester, _conversation(), user: user);
    expectLine();
    await pumpBar(tester, _conversation({'capture_coverage': 'incomplete'}), user: user);
    expectBarAsBefore();
    await pumpBar(tester, _conversation(), user: user);
    expectLine();
    RetentionTuning.apply(null);
    await pumpBar(tester, _conversation(), user: user);
    expectBarAsBefore();
  });

  group('the account setting', () {
    testWidgets('no line with audio storage switched off', (tester) async {
      await pumpBar(tester, _conversation(), savesSound: false);
      expectBarAsBefore();
    });
    testWidgets('no line while the setting is not known', (tester) async {
      await pumpBar(tester, _conversation(), savesSound: null);
      expectBarAsBefore();
    });
  });

  group('files on this phone', () {
    final blocking = <String, Wal Function()>{
      'waiting to upload': () => _wal(status: WalStatus.miss),
      'uploaded, not confirmed': () => _wal(status: WalStatus.uploaded, removed: true),
      'synced and still kept': () => _wal(),
      'refused by the server': () => _wal(status: WalStatus.uploadRejected),
      'still on the pendant': () => _wal(status: WalStatus.miss, storage: WalStorage.sdcard),
      'stamped with this conversation, other time': () => _wal(offset: 90000, conversationId: _id),
      'time only estimated': () => _wal(offset: 90000, status: WalStatus.miss, clockRun: 'run-1'),
      'time before clocks were set': () => _wal(offset: 1000 - _start.millisecondsSinceEpoch ~/ 1000),
      'made into this conversation on the phone': () => _wal(offset: 90000, onDeviceConversation: {'id': _id}),
      'on this phone only': () => _wal(removed: true, onDeviceOnly: true),
      'kept for the allowance': () => _wal(removed: true, keptForAllowance: true),
      'kept on this phone by choice': () => _wal(removed: true, capturedOnDeviceOnly: true),
      'held by the person': () => _wal(removed: true, holdForUser: true),
    };
    for (final MapEntry(key: name, value: wal) in blocking.entries) {
      testWidgets('no line: $name', (tester) async {
        await pumpBar(tester, _conversation(), ledger: [wal()]);
        expectBarAsBefore();
      });
    }
    testWidgets('files that cannot hold this sound do not matter', (tester) async {
      await pumpBar(tester, _conversation(), ledger: [
        _wal(removed: true),
        _wal(offset: 90000, status: WalStatus.miss),
        _wal(status: WalStatus.miss, owner: 'someone-else'),
      ]);
      expectLine();
    });
    testWidgets('no line when the ledger cannot be read', (tester) async {
      AudioUnavailableLine.phoneHoldsNothing = (_) async => throw StateError('ledger');
      expect(await AudioUnavailableLine.applies(_conversation(), answer: _urls()), isFalse);
    });
  });

  group("the server's answer", () {
    test('a listed file that is not unavailable, or may still be prepared, is sound', () {
      expect(AudioUnavailableLine.serverHasNoSound(_urls(file: 'unavailable')), isTrue);
      expect(AudioUnavailableLine.serverHasNoSound(_urls(file: 'pending')), isFalse);
      expect(AudioUnavailableLine.serverHasNoSound(_urls(file: 'cached')), isFalse);
    });

    final answers = <String, ApiResult<AudioUrlsResponse>>{
      'audio list still being repaired': ApiSuccess(_urls(pollAfterMs: 5000)),
      'conversation audio in preparation': ApiSuccess(_urls(dense: 'pending')),
      'conversation audio ready': ApiSuccess(_urls(dense: 'cached')),
      'no connection': const ApiFailure(ApiProblem(ApiProblemKind.transport)),
    };
    for (final MapEntry(key: name, value: answer) in answers.entries) {
      testWidgets('no line: $name', (tester) async {
        await pumpBar(tester, _conversation(), answer: () => answer);
        expectBarAsBefore();
        expect(fetches, 1);
      });
    }
  });

  group('the player stops', () {
    Future<void> play(WidgetTester tester, ServerConversation conversation, ApiResult<AudioUrlsResponse> answer) async {
      await pumpBar(tester, conversation, answer: () => answer);
      expect(find.byKey(const ValueKey('detail_audio_player')), findsOneWidget);
      expect(find.text(_sentence), findsNothing, reason: 'nothing is known before Play');
      await tester.tap(find.bySemanticsLabel('Play'));
      await tester.pump();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 700));
    }

    void expectPlayerAsBefore() {
      expect(find.text(_sentence), findsNothing);
      expect(find.byKey(const ValueKey('detail_audio_player')), findsOneWidget);
      expect(find.text('Try Again'), findsOneWidget);
    }

    testWidgets('every listed file unavailable: the line replaces the player', (tester) async {
      await play(tester, _conversation(_listedFile), ApiSuccess(_urls(file: 'unavailable', dense: 'unavailable')));
      expectLine();
      expect(find.text('Try Again'), findsNothing);
    });
    testWidgets('the same answer with incomplete words keeps the player and Try Again', (tester) async {
      await play(tester, _conversation({..._listedFile, 'capture_coverage': 'incomplete'}),
          ApiSuccess(_urls(file: 'unavailable', dense: 'unavailable')));
      expectPlayerAsBefore();
    });
    testWidgets('no connection keeps the player and Try Again', (tester) async {
      await play(tester, _conversation(_listedFile), const ApiFailure(ApiProblem(ApiProblemKind.transport)));
      expectPlayerAsBefore();
    });
  });

  testWidgets('every language has its own sentence and fits beside Ask Omi', (tester) async {
    tester.view.physicalSize = const Size(320, 640);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final seen = <String>{};
    for (final locale in AppLocalizations.supportedLocales) {
      await tester.pumpWidget(const SizedBox.shrink());
      await pumpBar(tester, _conversation(), locale: locale);
      final text =
          find.descendant(of: find.byKey(const ValueKey('detail_audio_unavailable')), matching: find.byType(Text));
      expect(text, findsOneWidget, reason: '$locale');
      expect(seen.add(tester.widget<Text>(text).data!), isTrue, reason: '$locale repeats another language');
      expect(tester.takeException(), isNull, reason: '$locale');
    }
  });
}
