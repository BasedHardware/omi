import 'package:audio_session/audio_session.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/utils/audio_player_utils.dart';

class _Session extends Fake implements AVAudioSession {
  _Session(this.currentCategory);

  AVAudioSessionCategory currentCategory;
  AVAudioSessionCategoryOptions currentOptions = AVAudioSessionCategoryOptions.none;
  AVAudioSessionMode currentMode = AVAudioSessionMode.defaultMode;
  final activations = <bool>[];
  int configurations = 0;
  bool activationAllowed = true;

  @override
  Future<AVAudioSessionCategory> get category async => currentCategory;
  @override
  Future<AVAudioSessionCategoryOptions> get categoryOptions async => currentOptions;
  @override
  Future<AVAudioSessionMode> get mode async => currentMode;

  @override
  Future<void> setCategory(AVAudioSessionCategory? category,
      [AVAudioSessionCategoryOptions? options,
      AVAudioSessionMode? mode,
      AVAudioSessionRouteSharingPolicy? policy]) async {
    configurations++;
    currentCategory = category!;
    currentOptions = options!;
    currentMode = mode!;
  }

  @override
  Future<bool> setActive(bool active, {AVAudioSessionSetActiveOptions? avOptions}) async {
    activations.add(active);
    if (!active) expect(avOptions, AVAudioSessionSetActiveOptions.notifyOthersOnDeactivation);
    return !active || activationAllowed;
  }
}

void main() {
  for (final ambient in [AVAudioSessionCategory.soloAmbient, AVAudioSessionCategory.ambient]) {
    test('WAL explicitly activates playback for ${ambient.name} and restores the original session', () async {
      final session = _Session(ambient);
      final release = await acquireWalPlaybackSession(session);
      expect(session.currentCategory, AVAudioSessionCategory.playback);
      expect(
          session.currentOptions,
          ambient == AVAudioSessionCategory.ambient
              ? AVAudioSessionCategoryOptions.mixWithOthers
              : AVAudioSessionCategoryOptions.none);
      expect(session.activations, [true]);
      await release!();
      expect(session.currentCategory, ambient);
      expect(session.currentOptions, AVAudioSessionCategoryOptions.none);
      expect(session.activations, [true, false]);
    });
  }

  test('borrows existing nonambient sessions without claiming audio focus', () async {
    for (final category in [
      AVAudioSessionCategory.record,
      AVAudioSessionCategory.playAndRecord,
      AVAudioSessionCategory.playback,
      AVAudioSessionCategory.multiRoute
    ]) {
      final session = _Session(category);
      expect(await acquireWalPlaybackSession(session), isNull);
      expect(session.configurations, 0);
      expect(session.activations, isEmpty);
    }
  });

  test('a recorder taking over before playback finishes keeps its active session', () async {
    final session = _Session(AVAudioSessionCategory.soloAmbient);
    final release = await acquireWalPlaybackSession(session);
    session.currentCategory = AVAudioSessionCategory.playAndRecord;
    await release!();
    expect(session.currentCategory, AVAudioSessionCategory.playAndRecord);
    expect(session.activations, [true]);
  });

  test('reconfigured playback mode or options belong to the new owner', () async {
    for (final changeMode in [true, false]) {
      final session = _Session(AVAudioSessionCategory.soloAmbient);
      final release = await acquireWalPlaybackSession(session);
      if (changeMode) {
        session.currentMode = AVAudioSessionMode.spokenAudio;
      } else {
        session.currentOptions = AVAudioSessionCategoryOptions.duckOthers;
      }
      await release!();
      expect(session.currentCategory, AVAudioSessionCategory.playback);
      expect(session.activations, [true]);
    }
  });

  test('leaving Recording Details can cancel a requested Play before native startup', () async {
    final player = AudioPlayerUtils.instance;
    final wal = Wal(timerStart: 1000, codec: BleAudioCodec.pcm16, seconds: 1, filePath: 'qa.wav');
    final start = player.togglePlayback(wal);
    expect(player.isPlaying(wal.id), isTrue);
    expect(player.isProcessingAudio, isTrue);
    // The detail screen uses this same call in dispose() for its selected recording.
    final stop = player.togglePlayback(wal);
    await Future.wait([start, stop]);
    expect(player.currentPlayingId, isNull);
    expect(player.isProcessingAudio, isFalse);
  });

  test('conversation takeover cancels pending WAL play and waits for the same queued stop', () async {
    final player = AudioPlayerUtils.instance;
    final wal = Wal(timerStart: 1000, codec: BleAudioCodec.pcm16, seconds: 1, filePath: 'qa.wav');
    final start = player.togglePlayback(wal);
    final stop = player.stopForConversationPlayback();
    expect(player.currentPlayingId, isNull);
    expect(player.isProcessingAudio, isTrue);
    expect(identical(player.stopForConversationPlayback(), stop), isTrue);
    await Future.wait([start, stop]);
    expect(player.isProcessingAudio, isFalse);
  });

  test('failed activation restores the ambient category', () async {
    final session = _Session(AVAudioSessionCategory.soloAmbient)..activationAllowed = false;
    await expectLater(acquireWalPlaybackSession(session), throwsStateError);
    expect(session.currentCategory, AVAudioSessionCategory.soloAmbient);
  });
}
