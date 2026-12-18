import 'package:omi/services/sockets/local_stt_failure.dart';
import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/transcription_service.dart';

void main() {
  // The service-level tests attach listen client state, which reads WidgetsBinding.
  TestWidgetsFlutterBinding.ensureInitialized();

  setUpAll(() {
    Env.init(_TestEnvFields());
  });

  group('CompositeTranscriptionSocket raw audio forwarding', () {
    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
    });

    test('permanent local failure keeps capture forwarding and secondary socket alive', () async {
      final primary = _FakeSocket();
      final secondary = _FakeSocket();
      final socket = CompositeTranscriptionSocket(
          primarySocket: primary, secondarySocket: secondary, forwardRawAudioToSecondary: false);
      await socket.connect();
      primary.onError(const LocalSttFailure('permission_denied', canProbeRecovery: true), StackTrace.current);
      expect(socket.status, PureSocketStatus.connected);
      expect(secondary.status, PureSocketStatus.connected);
      final audio = Uint8List.fromList([1, 2, 3]);
      socket.send(audio);
      expect(primary.sent, [same(audio)]);
      expect(secondary.sent, isEmpty);
      await socket.stop();
    });

    test('does not send input frames to the Omi socket when disabled', () async {
      final primary = _FakeSocket();
      final secondary = _FakeSocket();
      final socket = CompositeTranscriptionSocket(
        primarySocket: primary,
        secondarySocket: secondary,
        forwardRawAudioToSecondary: false,
      );

      expect(await socket.connect(), isTrue);
      final audio = Uint8List.fromList([1, 2, 3]);
      socket.send(audio);

      expect(primary.sent, [same(audio)]);
      expect(secondary.sent, isEmpty);
    });

    test('still forwards primary transcripts to Omi when input forwarding is disabled', () async {
      final primary = _FakeSocket();
      final secondary = _FakeSocket();
      final socket = CompositeTranscriptionSocket(
        primarySocket: primary,
        secondarySocket: secondary,
        forwardRawAudioToSecondary: false,
        sttProvider: 'customLive',
      );

      expect(await socket.connect(), isTrue);
      primary.emitMessage(
        jsonEncode([
          {'text': 'private audio, shared transcript'},
        ]),
      );

      expect(secondary.sent, hasLength(1));
      expect(jsonDecode(secondary.sent.single as String), {
        'type': 'suggested_transcript',
        'segments': [
          {'text': 'private audio, shared transcript'},
        ],
        'stt_provider': 'customLive',
      });
    });

    test('routes Omi controls away from the audio-only Custom Live primary', () async {
      final primary = _FakeSocket();
      final secondary = _FakeSocket();
      final socket = CompositeTranscriptionSocket(
        primarySocket: primary,
        secondarySocket: secondary,
        sttProvider: SttProvider.customLive.name,
        forwardRawAudioToSecondary: false,
      );
      addTearDown(socket.stop);

      expect(await socket.connect(), isTrue);
      final controlMessage = jsonEncode({'type': 'speaker_assigned', 'speaker_id': 1});
      socket.send(controlMessage);

      expect(primary.sent, isEmpty);
      expect(secondary.sent, [controlMessage]);
    });

    for (final shareRawAudio in [false, true]) {
      test('Custom Live direct send follows Omi raw-audio consent ($shareRawAudio)', () async {
        final primary = _FakeSocket();
        final secondary = _FakeSocket();
        final socket = CompositeTranscriptionSocket(
          primarySocket: primary,
          secondarySocket: secondary,
          sttProvider: SttProvider.customLive.name,
          forwardRawAudioToSecondary: shareRawAudio,
        );
        addTearDown(socket.stop);

        expect(await socket.connect(), isTrue);
        final audio = <int>[1, 2, 3];
        socket.send(audio);

        expect(primary.sent, [same(audio)]);
        expect(secondary.sent, shareRawAudio ? [same(audio)] : isEmpty);
      });

      test('Custom Live evidence follows Omi raw-audio consent ($shareRawAudio)', () async {
        final primary = _FakeSocket();
        final secondary = _FakeSocket();
        final socket = CompositeTranscriptionSocket(
          primarySocket: primary,
          secondarySocket: secondary,
          sttProvider: SttProvider.customLive.name,
          forwardRawAudioToSecondary: shareRawAudio,
        );
        addTearDown(socket.stop);
        final service = TranscriptSegmentSocketService.withSocket(16000, BleAudioCodec.opus, 'en', socket);

        expect(await socket.connect(), isTrue);
        expect(primary.sent, isEmpty, reason: 'initial client state is Omi-only');
        secondary.sent.clear();
        final audio = Uint8List.fromList([1, 2, 3]);
        service.sendEvidenceFrame(WalFrame(
          payload: audio,
          syncKey: FrameSyncKey([1]),
          captureRoot: '12345678-1234-4234-8234-123456789abc',
          sourceFramePosition: 7,
          sourceClockEpoch: 2,
        ));

        expect(primary.sent, [same(audio)]);
        if (shareRawAudio) {
          expect(secondary.sent, hasLength(2));
          expect(jsonDecode(secondary.sent.first as String)['type'], 'capture_evidence_frame');
          expect(secondary.sent.last, same(audio));
        } else {
          expect(secondary.sent, isEmpty);
        }
        expect(service.binaryAudioBytesSent, audio.length);
      });
    }

    test('preserves evidence and audio order on the Omi record connection for polling STT', () async {
      final primary = _FakeSocket();
      final secondary = _FakeSocket();
      final socket = CompositeTranscriptionSocket(
        primarySocket: primary,
        secondarySocket: secondary,
        sttProvider: SttProvider.custom.name,
      );
      addTearDown(socket.stop);
      expect(await socket.connect(), isTrue);

      final first = Uint8List.fromList([1, 2, 3]);
      final second = Uint8List.fromList([4, 5, 6]);
      socket.sendEvidenceAudioFrame('first evidence', first);
      socket.sendEvidenceAudioFrame('second evidence', second);

      expect(primary.sent, [same(first), same(second)]);
      expect(secondary.sent, ['first evidence', same(first), 'second evidence', same(second)]);
    });

    test('keeps forwarding input frames by default', () async {
      final primary = _FakeSocket();
      final secondary = _FakeSocket();
      final socket = CompositeTranscriptionSocket(primarySocket: primary, secondarySocket: secondary);

      expect(await socket.connect(), isTrue);
      final audio = Uint8List.fromList([4, 5, 6]);
      socket.send(audio);

      expect(primary.sent, [same(audio)]);
      expect(secondary.sent, [same(audio)]);
    });

    test('freemium on-device composite stays unnamed and does not forward audio', () {
      const config = CustomSttConfig(
        provider: SttProvider.customLive,
        url: 'wss://stt.example.test/live',
        identity: 'freemium:on-device',
        sendRawAudioToOmi: false,
      );

      expect(TranscriptSocketServiceFactory.includeSpeechProfileForCustomSecondary(config.sttConfigId), isFalse);

      final service = TranscriptSocketServiceFactory.createFromCustomConfig(16000, BleAudioCodec.pcm16, 'en', config);

      expect(service.socket, isA<CompositeTranscriptionSocket>());
      expect((service.socket as CompositeTranscriptionSocket).forwardRawAudioToSecondary, isFalse);
    });

    test('user custom STT still requests a speech profile on the Omi secondary', () {
      expect(
        TranscriptSocketServiceFactory.includeSpeechProfileForCustomSecondary('custom:deepgram'),
        isTrue,
      );
    });

    test('factory applies the persisted forwarding setting', () {
      const config = CustomSttConfig(
        provider: SttProvider.customLive,
        url: 'wss://stt.example.test/live',
        sendRawAudioToOmi: false,
      );

      final service = TranscriptSocketServiceFactory.createFromCustomConfig(16000, BleAudioCodec.pcm16, 'en', config);

      expect(service.socket, isA<CompositeTranscriptionSocket>());
      expect((service.socket as CompositeTranscriptionSocket).forwardRawAudioToSecondary, isFalse);
    });

    test('speech-profile on-device fallback honors the raw-audio setting too', () {
      // A local-only config must not leak raw audio to the Omi secondary in
      // the speech-profile flow either; suggested transcripts still flow.
      const config = CustomSttConfig(
        provider: SttProvider.custom,
        url: 'https://stt.example.test/poll',
        requestType: SttRequestType.multipartForm,
        sendRawAudioToOmi: false,
      );

      final service = TranscriptSocketServiceFactory.createSpeechProfileOnDevice(
        16000,
        BleAudioCodec.pcm16,
        'en',
        config,
      );

      expect(service.socket, isA<CompositeTranscriptionSocket>());
      expect((service.socket as CompositeTranscriptionSocket).forwardRawAudioToSecondary, isFalse);
    });

    test('blocks unsupported-codec Omi fallback when raw audio forwarding is disabled', () {
      const config = CustomSttConfig(
        provider: SttProvider.customLive,
        url: 'wss://stt.example.test/live',
        sendRawAudioToOmi: false,
      );

      expect(
        TranscriptSocketServiceFactory.shouldBlockUnsupportedCodecFallback(BleAudioCodec.lc3FS1030, config),
        isTrue,
      );
    });

    test('allows unsupported-codec Omi fallback only when raw audio forwarding is enabled', () {
      const config = CustomSttConfig(
        provider: SttProvider.customLive,
        url: 'wss://stt.example.test/live',
        sendRawAudioToOmi: true,
      );

      expect(
        TranscriptSocketServiceFactory.shouldBlockUnsupportedCodecFallback(BleAudioCodec.lc3FS1030, config),
        isFalse,
      );
    });

    test('does not block a supported custom STT codec', () {
      const config = CustomSttConfig(
        provider: SttProvider.customLive,
        url: 'wss://stt.example.test/live',
        sendRawAudioToOmi: false,
      );

      expect(TranscriptSocketServiceFactory.shouldBlockUnsupportedCodecFallback(BleAudioCodec.pcm16, config), isFalse);
    });
  });

  group('CompositeTranscriptionSocket when the Omi socket fails', () {
    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
    });

    CompositeTranscriptionSocket build(
      _ScriptedSocket primary,
      _ScriptedSocket secondary, {
      bool keepPrimary = true,
    }) {
      return CompositeTranscriptionSocket(
        primarySocket: primary,
        secondarySocket: secondary,
        keepPrimaryWhenSecondaryFails: keepPrimary,
        secondaryRetryInitialDelay: const Duration(milliseconds: 10),
        secondaryRetryMaxDelay: const Duration(milliseconds: 40),
      );
    }

    test('default behaviour is unchanged: a failed Omi connect fails the composite', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(connectResults: [false]);
      // Default constructor: keepPrimaryWhenSecondaryFails is not passed.
      final socket = CompositeTranscriptionSocket(primarySocket: primary, secondarySocket: secondary);

      expect(socket.keepPrimaryWhenSecondaryFails, isFalse);

      expect(await socket.connect(), isFalse);
      expect(socket.status, PureSocketStatus.notConnected);
      expect(primary.status, PureSocketStatus.disconnected);
    });

    test('a failed Omi connect keeps the custom STT socket live and degraded', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(connectResults: [false, false, false, false, false]);
      final listener = _RecordingListener();
      final socket = build(primary, secondary)..setListener(listener);

      expect(await socket.connect(), isTrue);
      expect(socket.status, PureSocketStatus.connected);
      expect(socket.secondaryDegraded, isTrue);
      expect(listener.connected, 1);

      final audio = Uint8List.fromList([7, 8, 9]);
      socket.send(audio);
      expect(primary.sent, [same(audio)]);
      expect(secondary.sent, isEmpty);

      primary.emitMessage(jsonEncode([
        {'text': 'turn on the lights'},
      ]));
      expect(secondary.sent, isEmpty, reason: 'transcripts cannot reach Omi while degraded');
      await socket.stop();
    });

    test('a thrown initial Omi connect keeps the custom STT socket live and retries', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(
        connectErrors: [StateError('header provider failed')],
        connectResults: [true],
      );
      final socket = build(primary, secondary);

      expect(await socket.connect(), isTrue);
      expect(socket.status, PureSocketStatus.connected);
      expect(socket.secondaryDegraded, isTrue);
      expect(primary.status, PureSocketStatus.connected);

      final audio = Uint8List.fromList([3, 1, 4]);
      socket.send(audio);
      expect(primary.sent, [same(audio)]);
      expect(secondary.sent, isEmpty);

      await Future<void>.delayed(const Duration(milliseconds: 40));
      expect(secondary.connectCalls, 2);
      expect(secondary.status, PureSocketStatus.connected);
      expect(socket.secondaryDegraded, isFalse);
      await socket.stop();
    });

    test('an Omi socket that drops mid-session does not tear down the composite', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(connectResults: [true, false, false, false, false, false]);
      final listener = _RecordingListener();
      final socket = build(primary, secondary)..setListener(listener);

      expect(await socket.connect(), isTrue);
      expect(socket.secondaryDegraded, isFalse);

      secondary.emitClosed(1011);
      expect(socket.status, PureSocketStatus.connected);
      expect(socket.secondaryDegraded, isTrue);
      expect(listener.closed, isEmpty);
      expect(primary.status, PureSocketStatus.connected);
      await socket.stop();
    });

    test('an Omi socket error mid-session does not tear down the composite', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket();
      final listener = _RecordingListener();
      final socket = build(primary, secondary)..setListener(listener);

      expect(await socket.connect(), isTrue);
      secondary.emitError(StateError('Omi connection failed'), StackTrace.current);

      expect(socket.status, PureSocketStatus.connected);
      expect(socket.secondaryDegraded, isTrue);
      expect(listener.closed, isEmpty);
      expect(primary.status, PureSocketStatus.connected);

      final audio = Uint8List.fromList([4, 2]);
      socket.send(audio);
      expect(primary.sent, [same(audio)]);
      expect(secondary.sent, isEmpty);
      await socket.stop();
    });

    test('the custom STT socket closing still tears everything down', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket();
      final listener = _RecordingListener();
      final socket = build(primary, secondary)..setListener(listener);

      expect(await socket.connect(), isTrue);
      primary.emitClosed(1001);
      expect(socket.status, PureSocketStatus.disconnected);
      expect(listener.closed, [1001]);
    });

    test('the Omi socket is retried in the background and restored', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(connectResults: [false, false, true]);
      final socket = build(primary, secondary);

      expect(await socket.connect(), isTrue);
      expect(socket.secondaryDegraded, isTrue);

      await Future<void>.delayed(const Duration(milliseconds: 150));
      expect(secondary.connectCalls, 3);
      expect(socket.secondaryDegraded, isFalse);

      final audio = Uint8List.fromList([1]);
      socket.send(audio);
      expect(secondary.sent, [same(audio)]);
      await socket.stop();
    });

    test('stopping the composite cancels Omi retries', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(connectResults: [false, true]);
      final socket = build(primary, secondary);

      expect(await socket.connect(), isTrue);
      await socket.stop();
      await Future<void>.delayed(const Duration(milliseconds: 60));

      expect(secondary.connectCalls, 1);
      expect(socket.secondaryDegraded, isFalse);
    });

    test('the service reports no delivery to Omi while degraded with raw-audio forwarding', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(connectResults: [false, false, false, false, false]);
      final service =
          TranscriptSegmentSocketService.withSocket(16000, BleAudioCodec.pcm16, 'en', build(primary, secondary));

      expect(service.deliversToOmi, isTrue, reason: 'nothing degraded before connecting');
      await service.start();
      expect(service.state, SocketServiceState.connected);
      expect(service.deliversToOmi, isFalse);
      await service.stop();
    });

    test('raw-audio opt-out keeps marking frames synced while degraded (no later upload)', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(connectResults: [false, false, false, false, false]);
      final composite = CompositeTranscriptionSocket(
        primarySocket: primary,
        secondarySocket: secondary,
        forwardRawAudioToSecondary: false,
        keepPrimaryWhenSecondaryFails: true,
        secondaryRetryInitialDelay: const Duration(milliseconds: 10),
        secondaryRetryMaxDelay: const Duration(milliseconds: 40),
      );
      final service = TranscriptSegmentSocketService.withSocket(16000, BleAudioCodec.pcm16, 'en', composite);

      await service.start();
      expect(composite.secondaryDegraded, isTrue);
      expect(service.deliversToOmi, isTrue);
      await service.stop();
    });

    test('raw-audio opt-out buffers transcripts and flushes them after Omi reconnects', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(connectResults: [false, true]);
      final composite = CompositeTranscriptionSocket(
        primarySocket: primary,
        secondarySocket: secondary,
        forwardRawAudioToSecondary: false,
        keepPrimaryWhenSecondaryFails: true,
        secondaryRetryInitialDelay: const Duration(milliseconds: 10),
        secondaryRetryMaxDelay: const Duration(milliseconds: 40),
      );
      final service = TranscriptSegmentSocketService.withSocket(16000, BleAudioCodec.pcm16, 'en', composite);

      await service.start();
      expect(composite.secondaryDegraded, isTrue);
      expect(service.deliversToOmi, isTrue, reason: "the user's raw-audio opt-out must not queue audio for upload");

      primary.emitMessage(jsonEncode([
        {'text': 'transcript retained while Omi is offline'},
      ]));
      expect(secondary.sent, isEmpty);

      await Future<void>.delayed(const Duration(milliseconds: 40));
      expect(composite.secondaryDegraded, isFalse);
      expect(secondary.sent, hasLength(1));
      expect(jsonDecode(secondary.sent.single as String), {
        'type': 'suggested_transcript',
        'segments': [
          {'text': 'transcript retained while Omi is offline'},
        ],
      });
      await service.stop();
    });

    test('raw-audio opt-out does not replay buffered transcripts into a later session', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(connectResults: [false, true]);
      final composite = CompositeTranscriptionSocket(
        primarySocket: primary,
        secondarySocket: secondary,
        forwardRawAudioToSecondary: false,
        keepPrimaryWhenSecondaryFails: true,
        secondaryRetryInitialDelay: const Duration(seconds: 5),
      );

      expect(await composite.connect(), isTrue);
      expect(composite.secondaryDegraded, isTrue);
      primary.emitMessage(jsonEncode([
        {'text': 'belongs only to the first session'},
      ]));
      expect(secondary.sent, isEmpty);

      await composite.stop();
      expect(await composite.connect(), isTrue);
      expect(composite.secondaryDegraded, isFalse);
      expect(secondary.sent, isEmpty);
      await composite.stop();
    });

    test('a primary close clears degraded state so a reconnect retries Omi again', () async {
      final primary = _ScriptedSocket();
      final secondary = _ScriptedSocket(connectResults: [false, false, false, false, false, false, false, true]);
      final socket = build(primary, secondary);

      expect(await socket.connect(), isTrue);
      expect(socket.secondaryDegraded, isTrue);

      primary.emitClosed(1006);
      expect(socket.status, PureSocketStatus.disconnected);
      expect(socket.secondaryDegraded, isFalse);
      final callsAfterClose = secondary.connectCalls;
      await Future<void>.delayed(const Duration(milliseconds: 60));
      expect(secondary.connectCalls, callsAfterClose, reason: 'no retries after the primary closed');

      expect(await socket.connect(), isTrue);
      expect(socket.secondaryDegraded, isTrue);
      await Future<void>.delayed(const Duration(milliseconds: 400));
      expect(socket.secondaryDegraded, isFalse, reason: 'retry loop runs again on the reconnected composite');
      await socket.stop();
    });

    test('a retry still pending across stop and reconnect cannot disturb the new session', () async {
      final primary = _ScriptedSocket();
      final gate = Completer<bool>();
      // 1st connect fails (initial), 2nd hangs on [gate] (background retry), later calls succeed.
      final secondary = _GatedSocket([Future.value(false), gate.future]);
      final socket = CompositeTranscriptionSocket(
        primarySocket: primary,
        secondarySocket: secondary,
        keepPrimaryWhenSecondaryFails: true,
        secondaryRetryInitialDelay: const Duration(milliseconds: 10),
        secondaryRetryMaxDelay: const Duration(milliseconds: 20),
      );

      expect(await socket.connect(), isTrue);
      expect(socket.secondaryDegraded, isTrue);
      await Future<void>.delayed(const Duration(milliseconds: 40));
      expect(secondary.connectCalls, 2, reason: 'background retry is in flight');

      await socket.stop();
      expect(await socket.connect(), isTrue);
      expect(socket.secondaryDegraded, isFalse, reason: 'the new session connected the secondary itself');

      gate.complete(true); // the stale retry's connect returns after the new session started
      await Future<void>.delayed(const Duration(milliseconds: 150));

      expect(secondary.disconnectCalls, 1, reason: 'only the stop() disconnect; the stale retry must not tear down');
      expect(secondary.connectCalls, 3, reason: 'no retry timer was rescheduled by the stale attempt');
      expect(secondary.status, PureSocketStatus.connected);
      expect(socket.secondaryDegraded, isFalse);

      final audio = Uint8List.fromList([2]);
      socket.send(audio);
      expect(secondary.sent, [same(audio)]);
      await socket.stop();
    });

    test('live custom STT turns degraded mode on and reports delivery to Omi', () {
      const config = CustomSttConfig(
        provider: SttProvider.customLive,
        url: 'wss://stt.example.test/live',
      );
      final service = TranscriptSocketServiceFactory.createFromCustomConfig(16000, BleAudioCodec.pcm16, 'en', config);
      final composite = service.socket as CompositeTranscriptionSocket;

      expect(composite.keepPrimaryWhenSecondaryFails, isTrue);
      expect(service.deliversToOmi, isTrue);
    });
  });

  group('CompositeTranscriptionSocket when Omi stops answering transcripts', () {
    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
    });

    CompositeTranscriptionSocket connect(
      FakeAsync async,
      _ScriptedSocket primary,
      _ScriptedSocket secondary, {
      bool keepPrimary = true,
      IPureSocketListener? listener,
    }) {
      final socket = CompositeTranscriptionSocket(
        primarySocket: primary,
        secondarySocket: secondary,
        sttProvider: SttProvider.deepgramLive.name,
        keepPrimaryWhenSecondaryFails: keepPrimary,
        secondaryRetryInitialDelay: const Duration(milliseconds: 10),
        secondaryRetryMaxDelay: const Duration(milliseconds: 40),
      );
      if (listener != null) socket.setListener(listener);
      unawaited(socket.connect());
      async.flushMicrotasks();
      expect(socket.status, PureSocketStatus.connected);
      return socket;
    }

    void speak(_ScriptedSocket primary, String text) => primary.emitMessage(
          jsonEncode([
            {'text': text},
          ]),
        );

    void omiAnswers(_ScriptedSocket secondary, String text) => secondary.emitMessage(
          jsonEncode([
            {'text': text, 'speaker': 'SPEAKER_00'},
          ]),
        );

    test('restarts only the Omi socket after two sends go unanswered for 30 s', () {
      fakeAsync((async) {
        final primary = _ScriptedSocket();
        final secondary = _ScriptedSocket(notifyOnDisconnect: true);
        final listener = _RecordingListener();
        final socket = connect(async, primary, secondary, listener: listener);

        speak(primary, 'turn on the lights');
        async.elapse(const Duration(seconds: 10));
        speak(primary, 'turn on the lights please');
        async.elapse(const Duration(seconds: 19));
        expect(secondary.disconnectCalls, 0);

        async.elapse(const Duration(seconds: 1));
        expect(secondary.disconnectCalls, 1);
        expect(socket.secondaryDegraded, isTrue);

        async.elapse(const Duration(milliseconds: 20));
        expect(secondary.connectCalls, 2);
        expect(socket.secondaryDegraded, isFalse);

        expect(primary.disconnectCalls, 0);
        expect(primary.status, PureSocketStatus.connected);
        expect(socket.status, PureSocketStatus.connected);
        expect(listener.closed, isEmpty);

        // The reconnected Omi leg still feeds the composite listener.
        omiAnswers(secondary, 'turn on the lights');
        expect(listener.messages, hasLength(1));

        unawaited(socket.stop());
        async.flushMicrotasks();
      });
    });

    test('does not restart when only one send is unanswered', () {
      fakeAsync((async) {
        final primary = _ScriptedSocket();
        final secondary = _ScriptedSocket();
        final socket = connect(async, primary, secondary);

        speak(primary, 'hello');
        async.elapse(const Duration(minutes: 2));

        expect(secondary.disconnectCalls, 0);
        expect(socket.secondaryDegraded, isFalse);
        unawaited(socket.stop());
        async.flushMicrotasks();
      });
    });

    test('does not restart when Omi answers with segments', () {
      fakeAsync((async) {
        final primary = _ScriptedSocket();
        final secondary = _ScriptedSocket();
        final socket = connect(async, primary, secondary);

        speak(primary, 'one');
        speak(primary, 'two');
        async.elapse(const Duration(seconds: 5));
        omiAnswers(secondary, 'one two');
        async.elapse(const Duration(minutes: 2));

        expect(secondary.disconnectCalls, 0);
        expect(socket.secondaryDegraded, isFalse);
        expect(async.nonPeriodicTimerCount, 0);

        // The answer restarted the count: two new sends need their own 30 s.
        speak(primary, 'three');
        speak(primary, 'four');
        async.elapse(const Duration(seconds: 25));
        expect(secondary.disconnectCalls, 0);
        async.elapse(const Duration(seconds: 5));
        expect(secondary.disconnectCalls, 1);
        unawaited(socket.stop());
        async.flushMicrotasks();
      });
    });

    test('gives a send after a long quiet gap time to be answered', () {
      fakeAsync((async) {
        final primary = _ScriptedSocket();
        final secondary = _ScriptedSocket();
        final socket = connect(async, primary, secondary);

        speak(primary, 'a segment Omi drops');
        async.elapse(const Duration(minutes: 2));
        speak(primary, 'hello again');
        async.elapse(const Duration(seconds: 5));
        expect(secondary.disconnectCalls, 0);

        async.elapse(const Duration(seconds: 5));
        expect(secondary.disconnectCalls, 1);
        unawaited(socket.stop());
        async.flushMicrotasks();
      });
    });

    test('transcripts flushed after an Omi reconnect are watched too', () {
      fakeAsync((async) {
        final primary = _ScriptedSocket();
        final secondary = _ScriptedSocket();
        final socket = CompositeTranscriptionSocket(
          primarySocket: primary,
          secondarySocket: secondary,
          forwardRawAudioToSecondary: false,
          keepPrimaryWhenSecondaryFails: true,
          secondaryRetryInitialDelay: const Duration(milliseconds: 10),
        );
        unawaited(socket.connect());
        async.flushMicrotasks();

        secondary.emitClosed(1006);
        speak(primary, 'one');
        speak(primary, 'two');
        async.elapse(const Duration(milliseconds: 20));
        expect(socket.secondaryDegraded, isFalse);
        expect(secondary.sent, hasLength(2));

        async.elapse(const Duration(seconds: 30));
        expect(secondary.disconnectCalls, 1);
        unawaited(socket.stop());
        async.flushMicrotasks();
      });
    });

    test('a non-segment message from Omi does not count as an answer', () {
      fakeAsync((async) {
        final primary = _ScriptedSocket();
        final secondary = _ScriptedSocket();
        final socket = connect(async, primary, secondary);

        speak(primary, 'one');
        speak(primary, 'two');
        async.elapse(const Duration(seconds: 5));
        secondary.emitMessage(jsonEncode({'type': 'service_status', 'status': 'ready'}));
        async.elapse(const Duration(seconds: 30));

        expect(secondary.disconnectCalls, 1);
        unawaited(socket.stop());
        async.flushMicrotasks();
      });
    });

    test('keeps restarts at least 60 s apart', () {
      fakeAsync((async) {
        final primary = _ScriptedSocket();
        final secondary = _ScriptedSocket(notifyOnDisconnect: true);
        final socket = connect(async, primary, secondary);

        speak(primary, 'one');
        speak(primary, 'two');
        async.elapse(const Duration(seconds: 30));
        expect(secondary.disconnectCalls, 1);

        async.elapse(const Duration(seconds: 1));
        expect(socket.secondaryDegraded, isFalse);
        speak(primary, 'three');
        speak(primary, 'four');
        async.elapse(const Duration(seconds: 55));
        expect(secondary.disconnectCalls, 1);

        async.elapse(const Duration(seconds: 5));
        expect(secondary.disconnectCalls, 2);
        expect(primary.disconnectCalls, 0);
        unawaited(socket.stop());
        async.flushMicrotasks();
      });
    });

    test('a composite without Omi-only recovery never restarts the Omi socket', () {
      fakeAsync((async) {
        final primary = _ScriptedSocket();
        final secondary = _ScriptedSocket();
        final socket = connect(async, primary, secondary, keepPrimary: false);

        speak(primary, 'one');
        speak(primary, 'two');
        async.elapse(const Duration(minutes: 2));

        expect(secondary.disconnectCalls, 0);
        expect(async.nonPeriodicTimerCount, 0);
        unawaited(socket.stop());
        async.flushMicrotasks();
      });
    });

    test('stopping the composite cancels the answer watch', () {
      fakeAsync((async) {
        final primary = _ScriptedSocket();
        final secondary = _ScriptedSocket();
        final socket = connect(async, primary, secondary);

        speak(primary, 'one');
        speak(primary, 'two');
        expect(async.nonPeriodicTimerCount, 1);
        unawaited(socket.stop());
        async.flushMicrotasks();

        expect(async.nonPeriodicTimerCount, 0);
      });
    });
  });
}

class _TestEnvFields implements EnvFields {
  @override
  String? get apiBaseUrl => 'https://api.example.test/';

  @override
  String? get googleClientId => null;

  @override
  String? get googleClientSecret => null;

  @override
  @override
  String? get intercomAndroidApiKey => null;

  @override
  String? get intercomAppId => null;

  @override
  String? get intercomIOSApiKey => null;

  @override
  String? get posthogApiKey => null;

  @override
  bool? get useAuthCustomToken => false;

  @override
  bool? get useWebAuth => false;
}

class _FakeSocket implements IPureSocket {
  final List<dynamic> sent = [];
  IPureSocketListener? _listener;
  PureSocketStatus _status = PureSocketStatus.notConnected;

  @override
  PureSocketStatus get status => _status;

  @override
  Future<bool> connect() async {
    _status = PureSocketStatus.connected;
    _listener?.onConnected();
    return true;
  }

  @override
  Future<void> disconnect() async {
    _status = PureSocketStatus.disconnected;
  }

  @override
  void onClosed() => _listener?.onClosed();

  @override
  void onConnected() => _listener?.onConnected();

  @override
  void onError(Object err, StackTrace trace) => _listener?.onError(err, trace);

  @override
  void onMessage(dynamic message) => _listener?.onMessage(message);

  @override
  void send(dynamic message) => sent.add(message);

  @override
  void setListener(IPureSocketListener listener) => _listener = listener;

  @override
  Future<void> stop() => disconnect();

  void emitMessage(dynamic message) => _listener?.onMessage(message);
}

class _RecordingListener implements IPureSocketListener {
  int connected = 0;
  final List<int?> closed = [];
  final List<dynamic> messages = [];

  @override
  void onConnected() => connected++;

  @override
  void onMessage(dynamic message) => messages.add(message);

  @override
  void onClosed([int? closeCode]) => closed.add(closeCode);

  @override
  void onError(Object err, StackTrace trace) {}
}

/// Fake socket whose successive connect() calls return [connectResults]
/// (true once the list is exhausted).
class _ScriptedSocket implements IPureSocket {
  _ScriptedSocket({List<bool>? connectResults, List<Object>? connectErrors, this.notifyOnDisconnect = false})
      : _connectResults = [...?connectResults],
        _connectErrors = [...?connectErrors];

  final List<bool> _connectResults;
  final List<Object> _connectErrors;

  /// Like PureSocket, report the close to the listener on disconnect().
  final bool notifyOnDisconnect;
  final List<dynamic> sent = [];
  int connectCalls = 0;
  int disconnectCalls = 0;
  IPureSocketListener? _listener;
  PureSocketStatus _status = PureSocketStatus.notConnected;

  @override
  PureSocketStatus get status => _status;

  @override
  Future<bool> connect() async {
    connectCalls++;
    if (_connectErrors.isNotEmpty) {
      _status = PureSocketStatus.notConnected;
      throw _connectErrors.removeAt(0);
    }
    final ok = _connectResults.isEmpty ? true : _connectResults.removeAt(0);
    _status = ok ? PureSocketStatus.connected : PureSocketStatus.notConnected;
    if (ok) _listener?.onConnected();
    return ok;
  }

  @override
  Future<void> disconnect() async {
    disconnectCalls++;
    _status = PureSocketStatus.disconnected;
    if (notifyOnDisconnect) _listener?.onClosed(1000);
  }

  @override
  Future<void> stop() => disconnect();

  @override
  void send(dynamic message) => sent.add(message);

  @override
  void setListener(IPureSocketListener listener) => _listener = listener;

  @override
  void onClosed() => _listener?.onClosed();

  @override
  void onConnected() => _listener?.onConnected();

  @override
  void onError(Object err, StackTrace trace) => _listener?.onError(err, trace);

  @override
  void onMessage(dynamic message) => _listener?.onMessage(message);

  void emitMessage(dynamic message) => _listener?.onMessage(message);

  void emitClosed([int? code]) {
    _status = PureSocketStatus.disconnected;
    _listener?.onClosed(code);
  }

  void emitError(Object error, StackTrace trace) {
    _status = PureSocketStatus.disconnected;
    _listener?.onError(error, trace);
  }
}

/// Fake socket whose connect() results come from [_results] in order (true
/// once exhausted). Like PureSocket it refuses connect() while connecting or
/// connected, and a disconnect retires any pending attempt (it returns false
/// without touching the status).
class _GatedSocket implements IPureSocket {
  _GatedSocket(List<Future<bool>> results) : _results = [...results];

  final List<Future<bool>> _results;
  final List<dynamic> sent = [];
  int connectCalls = 0;
  int disconnectCalls = 0;
  int _generation = 0;
  IPureSocketListener? _listener;
  PureSocketStatus _status = PureSocketStatus.notConnected;

  @override
  PureSocketStatus get status => _status;

  @override
  Future<bool> connect() async {
    connectCalls++;
    if (_status == PureSocketStatus.connecting || _status == PureSocketStatus.connected) return false;
    final generation = ++_generation;
    _status = PureSocketStatus.connecting;
    final ok = await (_results.isEmpty ? Future.value(true) : _results.removeAt(0));
    if (generation != _generation) return false;
    _status = ok ? PureSocketStatus.connected : PureSocketStatus.notConnected;
    if (ok) _listener?.onConnected();
    return ok;
  }

  @override
  Future<void> disconnect() async {
    disconnectCalls++;
    _generation++;
    _status = PureSocketStatus.disconnected;
  }

  @override
  Future<void> stop() => disconnect();

  @override
  void send(dynamic message) => sent.add(message);

  @override
  void setListener(IPureSocketListener listener) => _listener = listener;

  @override
  void onClosed() => _listener?.onClosed();

  @override
  void onConnected() => _listener?.onConnected();

  @override
  void onError(Object err, StackTrace trace) => _listener?.onError(err, trace);

  @override
  void onMessage(dynamic message) => _listener?.onMessage(message);
}
