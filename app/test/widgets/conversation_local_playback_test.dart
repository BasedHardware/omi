import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/audio.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/playback/local_conversation_audio.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart';

final _start = DateTime.utc(2026, 11, 28, 9);

/// Stands in for just_audio's native player. [loads] counts sources handed to the platform;
/// [canLoad] false fails every load the way AVPlayer reports an unreadable source.
class _FakePlayer {
  int loads = 0;
  bool canLoad = true;
  final speeds = <double>[];
  MockStreamHandlerEventSink? events;
  MockStreamHandlerEventSink? data;

  void _emitReady() {
    data?.success({'playing': false, 'speed': 1.0});
    events?.success({
      'processingState': 3,
      'updateTime': DateTime.now().millisecondsSinceEpoch,
      'updatePosition': 0,
      'bufferedPosition': 0,
      'duration': 60000000,
      'icyMetadata': null,
      'currentIndex': null,
    });
  }

  void install(WidgetTester tester) {
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(const MethodChannel('com.ryanheise.just_audio.methods'), (call) async {
      if (call.method != 'init') return <String, dynamic>{};
      final id = (call.arguments as Map)['id'] as String;
      messenger.setMockMethodCallHandler(MethodChannel('com.ryanheise.just_audio.methods.$id'), (call) async {
        if (call.method == 'load') {
          loads++;
          if (!canLoad) throw PlatformException(code: '-11800', message: 'The operation could not be completed');
          _emitReady();
          return <String, dynamic>{'duration': 60000000};
        }
        if (call.method == 'setSpeed') {
          speeds.add((call.arguments as Map)['speed'] as double);
        }
        return <String, dynamic>{};
      });
      for (final stream in ['events', 'data']) {
        messenger.setMockStreamHandler(
          EventChannel('com.ryanheise.just_audio.$stream.$id'),
          MockStreamHandler.inline(
            onListen: (_, sink) {
              if (stream == 'events') {
                events = sink;
              } else {
                data = sink;
              }
            },
          ),
        );
      }
      return null;
    });
  }
}

Wal _wal(int offset) => Wal(
      timerStart: _start.millisecondsSinceEpoch ~/ 1000 + offset,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: 'audio_omi_$offset.bin',
      conversationId: 'conv-local',
      ownerUid: 'uid',
    );

LocalConversationAudio _full() => LocalConversationAudio.match(
      ServerConversation(
        id: 'conv-local',
        createdAt: _start,
        startedAt: _start,
        finishedAt: _start.add(const Duration(minutes: 2)),
        structured: Structured('t', ''),
      ),
      [_wal(0), _wal(60)],
      ownerUid: 'uid',
    );

void main() {
  setUp(PlatformManager.initializeForLocalHarness);

  Future<void> pumpBar(
    WidgetTester tester, {
    required bool serverAudio,
    required LocalConversationAudio local,
    required Future<ApiResult<AudioUrlsResponse>> Function(String) fetch,
    Future<LocalConversationAudio> Function()? localAnswer,
  }) async {
    final conversation = ServerConversation(
      id: 'conv-local',
      createdAt: _start,
      startedAt: _start,
      finishedAt: _start.add(const Duration(minutes: 2)),
      structured: Structured('An on-device call', ''),
      audioFiles: serverAudio
          ? [
              AudioFile(
                  id: 'a',
                  uid: 'uid',
                  conversationId: 'conv-local',
                  chunkTimestamps: const [],
                  duration: 120,
                  startedAt: _start)
            ]
          : const [],
    );
    final provider = ConversationDetailProvider()
      ..selectedDate = conversationLocalDayKey(conversation.createdAt)
      ..setCachedConversation(conversation);
    addTearDown(provider.dispose);
    final wav = File('${Directory.systemTemp.path}/omi-local-playback-test.wav');
    await tester.runAsync(() => wav.writeAsBytes(List.filled(44 + 3200, 0)));
    await tester.pumpWidget(
      MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: ChangeNotifierProvider<ConversationDetailProvider>.value(
          value: provider,
          child: Scaffold(
            body: ConversationBottomBar(
              mode: ConversationBottomBarMode.detail,
              selectedTab: ConversationTab.transcript,
              onTabSelected: (_) {},
              onStopPressed: () {},
              conversation: conversation,
              fetchAudioUrls: fetch,
              findLocalAudio: (_) => localAnswer?.call() ?? Future.value(local),
              decodeLocalWal: (wal, dir) async => wav,
            ),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();
  }

  /// Taps in the real zone: a stream source starts just_audio's process-wide loopback proxy, an
  /// HttpServer whose idle timer must not become a fake-clock timer left pending by the test.
  Future<void> tapInRealZone(WidgetTester tester, Finder finder) async {
    await tester.runAsync(() async {
      await tester.tap(finder);
      await Future<void>.delayed(const Duration(milliseconds: 200));
    });
  }

  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 10; i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 30)));
      await tester.pump(const Duration(milliseconds: 30));
    }
  }

  testWidgets('a conversation with no server audio plays from the phone when the phone holds it all', (tester) async {
    final player = _FakePlayer()..install(tester);
    var fetches = 0;
    await pumpBar(tester, serverAudio: false, local: _full(), fetch: (_) async {
      fetches++;
      return ApiSuccess(AudioUrlsResponse(files: []));
    });
    expect(find.bySemanticsLabel('Play'), findsOneWidget, reason: 'the player shows for local-only audio');
    await tapInRealZone(tester, find.bySemanticsLabel('Play'));
    await settle(tester);
    expect(fetches, 0, reason: 'local audio needs no server round trip');
    expect(player.loads, 1);
    expect(find.text('Audio Unavailable'), findsNothing);
    expect(find.text("Couldn't Load Audio"), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await settle(tester);
  });

  testWidgets('local playback applies the remembered speed to its player', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().playbackSpeed = 2.0;
    expect(SharedPreferencesUtil().playbackSpeed, 2.0);
    final player = _FakePlayer()..install(tester);
    await pumpBar(
      tester,
      serverAudio: false,
      local: _full(),
      fetch: (_) async => ApiSuccess(AudioUrlsResponse(files: [])),
    );

    await tapInRealZone(tester, find.bySemanticsLabel('Play'));
    await settle(tester);

    expect(player.loads, 1, reason: 'the phone audio should load on the local path');
    expect(player.speeds, contains(2.0));
    await tester.pumpWidget(const SizedBox.shrink());
    await settle(tester);
  });

  testWidgets('partial local coverage plays from the server', (tester) async {
    _FakePlayer().install(tester);
    var fetches = 0;
    await pumpBar(tester, serverAudio: true, local: LocalConversationAudio.partialMissingFile, fetch: (_) async {
      fetches++;
      return ApiSuccess(AudioUrlsResponse(files: []));
    });
    await tapInRealZone(tester, find.bySemanticsLabel('Play'));
    await settle(tester);
    expect(fetches, 1);
  });

  testWidgets('a local load that fails falls back to the server once', (tester) async {
    final player = _FakePlayer()
      ..canLoad = false
      ..install(tester);
    var fetches = 0;
    await pumpBar(tester, serverAudio: true, local: _full(), fetch: (_) async {
      fetches++;
      return ApiSuccess(AudioUrlsResponse(files: []));
    });
    await tapInRealZone(tester, find.bySemanticsLabel('Play'));
    await settle(tester);
    expect(player.loads, 1, reason: 'the local playlist was tried first');
    expect(fetches, 1, reason: 'then the server');
    expect(find.text('Audio Unavailable'), findsOneWidget, reason: 'the server had nothing either');
  });

  testWidgets('phone-only audio with a file gone shows Audio unavailable instead of vanishing', (tester) async {
    _FakePlayer().install(tester);
    var fetches = 0;
    await pumpBar(tester, serverAudio: false, local: LocalConversationAudio.partialMissingFile, fetch: (_) async {
      fetches++;
      return ApiSuccess(AudioUrlsResponse(files: []));
    });
    expect(find.text('Audio Unavailable'), findsOneWidget);
    await tapInRealZone(tester, find.byKey(const Key('detail_audio_retry')));
    await settle(tester);
    expect(find.text('Audio Unavailable'), findsOneWidget, reason: 'Try Again says so again');
    expect(fetches, 0);
  });

  testWidgets('phone-only retry stays available after the last matching WAL disappears', (tester) async {
    var coverage = LocalConversationAudio.partialMissingFile;
    var probes = 0;
    await pumpBar(tester,
        serverAudio: false,
        local: coverage,
        localAnswer: () async {
          probes++;
          return coverage;
        },
        fetch: (_) => throw StateError('phone-only playback contacted the server'));
    expect(find.text('Audio Unavailable'), findsOneWidget);
    coverage = LocalConversationAudio.none;
    final retry = find.byKey(const Key('detail_audio_retry'));
    await tapInRealZone(tester, retry);
    await settle(tester);
    expect(probes, 2);
    expect(find.text('Audio Unavailable'), findsOneWidget);
    expect(retry.hitTestable(), findsOneWidget);
  });

  testWidgets('retry picks up phone-only coverage recovered after opening', (tester) async {
    final player = _FakePlayer()..install(tester);
    var coverage = LocalConversationAudio.partialMissingFile;
    await pumpBar(tester,
        serverAudio: false,
        local: coverage,
        localAnswer: () async => coverage,
        fetch: (_) => throw StateError('phone-only playback contacted the server'));
    expect(find.text('Audio Unavailable'), findsOneWidget);
    coverage = _full();
    await tapInRealZone(tester, find.byKey(const Key('detail_audio_retry')));
    await settle(tester);
    expect(player.loads, 1);
    expect(find.text('Audio Unavailable'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    await settle(tester);
  });

  testWidgets('a tap before the open-time probe answers waits for it and plays locally', (tester) async {
    final player = _FakePlayer()..install(tester);
    final answer = Completer<LocalConversationAudio>();
    var fetches = 0;
    await pumpBar(tester,
        serverAudio: true,
        local: _full(),
        localAnswer: () => answer.future,
        fetch: (_) async {
          fetches++;
          return ApiSuccess(AudioUrlsResponse(files: []));
        });
    await tapInRealZone(tester, find.bySemanticsLabel('Play'));
    answer.complete(_full());
    await settle(tester);
    expect(fetches, 0);
    expect(player.loads, 1);
    await tester.pumpWidget(const SizedBox.shrink());
    await settle(tester);
  });

  testWidgets('no server audio and nothing on the phone: no player', (tester) async {
    _FakePlayer().install(tester);
    await pumpBar(tester,
        serverAudio: false,
        local: LocalConversationAudio.none,
        fetch: (_) async => ApiSuccess(AudioUrlsResponse(files: [])));
    expect(find.bySemanticsLabel('Play'), findsNothing);
  });
}
