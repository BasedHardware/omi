// Owns the platform microphone and encoder for one explicitly started session.
// Its caller supplies admission checks and the shared capture frame consumer.
import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_sound/flutter_sound.dart';
import 'package:audio_session/audio_session.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/audio_sources/microphone_frames.dart';
import 'package:opus_dart/opus_dart.dart';

/// Owns the platform tap and codec for one uninterrupted input epoch.
class MicrophoneInput {
  final FlutterSoundRecorder _tap = FlutterSoundRecorder();
  final _bytes = StreamController<Uint8List>(sync: true);
  SimpleOpusEncoder? _encoder;
  MicrophoneFrames? _frames;
  AudioSession? _androidFocus;
  Future<void> Function()? _releaseIosSession;
  late final StreamSubscription<Uint8List> _subscription;
  late final void Function(WalFrame) _consume;
  Future<void>? _opening;
  Future<void>? _closing;
  Object? _error;
  Object? _lease;
  StreamSubscription<AudioInterruptionEvent>? _interruptions;
  bool _opened = false;
  bool _accepting = true;

  Future<void> start(void Function(WalFrame) consume, void Function() interrupted, {required bool Function() admits}) =>
      _opening = _start(consume, interrupted, admits);

  Future<void> _start(void Function(WalFrame) consume, void Function() interrupted, bool Function() admits) async {
    _consume = consume;
    _subscription = _bytes.stream.listen((chunk) {
      if (!_accepting || _error != null || !admits()) return;
      try {
        _frames!.add(chunk, consume);
      } catch (error) {
        _error = error;
        interrupted();
      }
    }, onError: (Object error) {
      _error = error;
      interrupted();
    }, onDone: () {
      if (_closing == null) interrupted();
    });
    _lease = MicrophoneAccess.acquire();
    final session = await AudioSession.instance;
    _interruptions = session.interruptionEventStream.listen((event) {
      if (event.begin && _closing == null) interrupted();
    });
    if (_closing != null) return;
    await _tap.openRecorder();
    _opened = true;
    if (_closing != null) return;
    final encoder = _encoder = SimpleOpusEncoder(sampleRate: 16000, channels: 1, application: Application.voip);
    _frames = MicrophoneFrames.opus(encoder);
    if (Platform.isIOS) {
      final av = AVAudioSession();
      final category = await av.category;
      final options = await av.categoryOptions;
      final mode = await av.mode;
      await av.setCategory(
          AVAudioSessionCategory.record, AVAudioSessionCategoryOptions.none, AVAudioSessionMode.defaultMode);
      _releaseIosSession = () async {
        // CallKit and playback can take the session during an interruption.
        if (await av.category != AVAudioSessionCategory.record) return;
        await av.setActive(false, avOptions: AVAudioSessionSetActiveOptions.notifyOthersOnDeactivation);
        await av.setCategory(category, options, mode);
      };
      if (!await av.setActive(true)) throw StateError('Audio session unavailable');
    } else if (Platform.isAndroid) {
      if (!await session.setActive(true, androidAudioFocusGainType: AndroidAudioFocusGainType.gainTransient)) {
        throw StateError('Audio focus unavailable');
      }
      _androidFocus = session;
    }
    if (_closing != null || !admits()) throw StateError('Microphone start superseded');
    await _tap.startRecorder(codec: Codec.pcm16, sampleRate: 16000, numChannels: 1, toStream: _bytes.sink);
  }

  Future<void> stop() {
    if (!_accepting) return _closing ?? Future.value();
    // Freeze the accepted prefix synchronously, before releasing this input identity.
    _accepting = false;
    try {
      if (_error == null) _frames?.finish(_consume);
    } catch (error) {
      _error = error;
    }
    return _closing = _stop();
  }

  Future<void> _stop() async {
    try {
      try {
        await _opening;
      } catch (_) {
        // Still close any resources acquired by the failed start.
      }
      if (_opened && _tap.isRecording) await _tap.stopRecorder();
    } finally {
      try {
        await _bytes.close();
        if (_error case final error?) throw error;
      } finally {
        try {
          await _interruptions?.cancel();
          await _subscription.cancel();
          if (_opened) await _tap.closeRecorder();
        } finally {
          try {
            await _androidFocus?.setActive(false);
            await _releaseIosSession?.call();
          } finally {
            MicrophoneAccess.release(_lease);
            _encoder?.destroy();
          }
        }
      }
    }
  }
}
