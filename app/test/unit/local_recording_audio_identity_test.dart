import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/playback/local_wal_audio_source.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/audio_player_utils.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';

// Preserve the first sample for the share sheet and give each waveform a distinct second bar.
Int16List _decode(Uint8List frame, int rate, int channels) => Int16List.fromList([frame.first, frame.first * 512]);

class _Inventory extends Fake implements IWalService {
  _Inventory(this.rows);
  final List<Wal> rows;

  @override
  dynamic getSyncs() => this;
  Future<List<Wal>> getAllWals() async => rows;
  @override
  void subscribe(IWalServiceListener subscription, Object context) {}
  @override
  void unsubscribe(Object context) {}
}

void main() {
  const channel = MethodChannel('dev.fluttercommunity.plus/share');
  final player = AudioPlayerUtils.instance;
  late Directory dir;
  late List<int> shared;
  late List<File> copies;
  late final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  setUp(() async {
    dir = await custodyDirectory();
    final previous = walSqliteStoreOverride;
    walSqliteStoreOverride = true;
    addTearDown(() async {
      walSqliteStoreOverride = previous;
      await WalFileManager.resetIndexStoreForTesting();
    });
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
    shared = [];
    copies = [];
    player.debugOpusFrameDecoder = _decode;
    messenger.setMockMethodCallHandler(channel, (call) async {
      for (final path in ((call.arguments as Map)['paths'] as List).cast<String>()) {
        copies.add(File(path));
        final wav = await File(path).readAsBytes();
        expect(String.fromCharCodes(wav.take(4)), 'RIFF');
        shared.add(wav[44]);
      }
      return 'dev.fluttercommunity.plus/share/success';
    });
  });

  tearDown(() async {
    await player.clearUserData();
    player.debugOpusFrameDecoder = null;
    messenger.setMockMethodCallHandler(channel, null);
    await dir.delete(recursive: true);
  });

  const cut = 'cut01234567-89AB-CDEF-0123-456789ABCDEF_';
  for (final (platform, marker, prefix, start, stamp) in [
    ('iOS', 'omibatch', cut, 1798111000, 1798111000),
    ('iOS', 'omibatchlimitless', cut, 1798111000, 1798111000),
    ('Android', 'omibatch', '', 1798112000, 1798112000123),
  ]) {
    test('$platform $marker shares the selected same-second file after reopening the ledger', () async {
      final a = 'audio_${marker}_opus_fs320_16000_1_fs320_$start.bin';
      final b = 'audio_${marker}_${prefix}opus_fs320_16000_1_fs320_$stamp.bin';
      await File('${dir.path}/$a').writeAsBytes([1, 0, 0, 0, 11]);
      await File('${dir.path}/$b').writeAsBytes([1, 0, 0, 0, 22]);
      await nativeReceipt(File('${dir.path}/$a'));
      await nativeReceipt(File('${dir.path}/$b'));
      await (await custodyLedger()).intakeNativeRecordings();
      final ledger = await custodyLedger();
      final view = LocalRecordingsProvider(ledger: ledger, initialize: false);
      addTearDown(view.dispose);
      await view.refresh();
      final rows = await ledger.getAllWals();
      final first = rows.singleWhere((w) => w.filePath == a);
      final second = rows.singleWhere((w) => w.filePath == b);
      expect(first.id, second.id);
      expect([first.timerStart, second.timerStart], [start, start]);
      expect([first.ownerUid, second.ownerUid], ['owner', 'owner']);
      final sync = SyncProvider(walService: _Inventory([first, second]), startBackgroundSync: false);
      addTearDown(sync.dispose);
      await sync.initialized;

      await sync.shareWalAsWav(second);
      final waveA = await sync.getWaveformForWal(first);
      if (marker == 'omibatch') {
        await view.share(view.getById(b)!);
      } else {
        // Limitless flash copies live in Sync, outside the phone-only list.
        await sync.shareWalAsWav(second);
      }
      expect(shared, [22, 22], reason: 'B cold, then B after waveform A primed the playback cache');
      final waveB = await sync.getWaveformForWal(second);
      expect(waveB!.last, greaterThan(waveA!.last));
      if (marker == 'omibatch') {
        expect(await view.getWaveform(view.getById(b)!), waveB);
        await view.saveAudio([view.getById(b)!, view.getById(a)!]);
        expect(shared, [22, 22, 22, 11]);
      }

      final play = sync.toggleWalPlayback(first);
      final indicators = [sync.isWalPlaying(first), sync.isWalPlaying(second)];
      final siblingPlaying = marker == 'omibatch' && view.isPlaying(view.getById(b)!);
      await Future.wait([play, sync.toggleWalPlayback(first)]);
      expect(siblingPlaying, isFalse);
      expect(indicators, [true, false]);
      if (marker == 'omibatch') {
        final pending = view.share(view.getById(b)!);
        view.clearUserData();
        await pending;
        expect(shared, [22, 22, 22, 11], reason: 'retiring the provider cancels a queued share');
      }
    });
  }

  for (final switchAccount in [false, true]) {
    test('device collision shares B in single and combined exports, account switch: $switchAccount', () async {
      var ledger = await custodyLedger();
      const start = 1798111100;
      final source = Wal(timerStart: start, codec: BleAudioCodec.opus, seconds: 1, device: 'synthetic');
      var nonce = 0;
      Future<Wal> persist(int sample) => ledger.persistDeviceChunk(
            source: source,
            frames: List.generate(100, (_) => [sample]),
            timerStart: start,
            admittedGeneration: ledger.sessionGeneration,
            nextCollisionSequence: () => ++nonce,
          );
      final a = await persist(11);
      final cached = File((await player.ensureAudioFileExists(a))!);
      expect((await cached.readAsBytes())[44], 11);
      if (switchAccount) {
        ledger.clearUserData();
        await clearPreferencesForSignOut();
        SharedPreferencesUtil().uid = 'second';
        ledger = await custodyLedger();
      }

      final b = await persist(22);
      expect(b.filePath, contains('_u1_'));
      expect(b.id, a.id);
      expect(b.codec, a.codec);
      expect(b.ownerUid, switchAccount ? 'second' : 'owner');
      if (switchAccount) expect((await ledger.getAllWals()).map((w) => w.filePath), isNot(contains(a.filePath)));

      await player.shareAsAudio(b);
      await player.shareRecordingAsAudio([b]);
      expect(shared, [22, 22]);
      expect(await cached.exists(), !switchAccount);
      expect(await File('${dir.path}/${a.filePath}').exists(), isTrue);
    });
  }

  test('retiring playback removes only temporary WAVs and drops a pending combined share', () async {
    const name = 'audio_omibatch_opus_fs320_16000_1_fs320_1798111000.bin';
    final source = File('${dir.path}/$name');
    await source.writeAsBytes([1, 0, 0, 0, 11]);
    await nativeReceipt(source);
    final ledger = await custodyLedger();
    await ledger.intakeNativeRecordings();
    final wal = (await ledger.getAllWals()).single;
    final decoded = await Future.wait([player.ensureAudioFileExists(wal), player.ensureAudioFileExists(wal)]);
    await player.shareRecordingAsAudio([wal]);
    expect(await copies.single.exists(), isFalse);

    final pending = [
      player.shareRecordingAsAudio([wal]),
      player.shareAsAudio(wal)
    ];
    await player.clearUserData();
    await Future.wait(pending);
    expect(shared, [11]);
    expect(await copies.single.exists(), isFalse);
    for (final path in decoded) {
      expect(await File(path!).exists(), isFalse);
    }
    expect((await source.readAsBytes())[4], 11);
  });

  test('the conversation player isolates same-second parts and retires its temporary files', () async {
    final cache = LocalWalWavCache(
      tempDirectory: () async => dir.path,
      decoder: (wal, path) => File('$path/${wal.ownerUid}-${wal.filePath}.wav').writeAsString(wal.filePath!),
    );
    addTearDown(cache.dispose);
    Wal part(String name, String owner) => Wal(
          timerStart: 1798111000,
          ownerUid: owner,
          device: 'omibatch',
          filePath: name,
          codec: BleAudioCodec.pcm16,
          seconds: 1,
        );
    final first = part('a.bin', 'owner');
    final a = await cache.wavFor(first);
    final b = await cache.wavFor(part('b.bin', 'owner'));
    final c = await cache.wavFor(part('b.bin', 'other'));
    expect({a!.path, b!.path, c!.path}, hasLength(3));
    expect(await cache.wavFor(first), same(a));
    SharedPreferencesUtil().uid = 'second';
    expect(await cache.wavFor(first), isNull);
    await Future.doWhile(() async => await a.exists() || await b.exists() || await c.exists())
        .timeout(const Duration(seconds: 5));
  });

  for (final change in ['switch', 'sign out', 'clear']) {
    test('$change evicts playback without waiting for the next audio action', () async {
      const name = 'audio_omibatch_opus_fs320_16000_1_fs320_1798111000.bin';
      final source = File('${dir.path}/$name');
      await source.writeAsBytes([1, 0, 0, 0, 11]);
      await nativeReceipt(source);
      final ledger = await custodyLedger();
      await ledger.intakeNativeRecordings();
      final wal = (await ledger.getAllWals()).single;
      final cached = File((await player.ensureAudioFileExists(wal))!);
      expect(await cached.exists(), isTrue);
      switch (change) {
        case 'switch':
          SharedPreferencesUtil().uid = 'second';
        case 'sign out':
          await clearPreferencesForSignOut();
        case 'clear':
          await SharedPreferencesUtil().clear();
      }
      // The preferences notification and disk deletion are asynchronous.
      await Future.doWhile(() => cached.exists()).timeout(const Duration(seconds: 5));
      expect(await cached.exists(), isFalse);
      expect((await source.readAsBytes())[4], 11);
    });
  }

  test('an old temporary WAV is never selected after an upgrade', () async {
    const name = 'audio_omibatch_opus_fs320_16000_1_fs320_1798111000.bin';
    final file = File('${dir.path}/$name');
    await file.writeAsBytes([1, 0, 0, 0, 11]);
    await nativeReceipt(file);
    final ledger = await custodyLedger();
    await ledger.intakeNativeRecordings();
    final wal = (await ledger.getAllWals()).single;
    final previous = File((await player.ensureAudioFileExists(wal))!);
    final old = await previous.copy('${dir.path}/omi-audio-legacy.wav');
    await player.clearUserData();
    // Even if the operating system reuses the previous temporary name, the cache is empty.
    await old.copy(previous.path);
    await file.writeAsBytes([1, 0, 0, 0, 22]);
    await player.shareAsAudio(wal);
    await player.shareRecordingAsAudio([wal]);
    expect(shared, [22, 22]);
    expect((await old.readAsBytes())[44], 11);
  });

  test('an identical file name for another owner cannot reuse the previous WAV', () async {
    const name = 'audio_omibatch_opus_fs320_16000_1_fs320_1798111000.bin';
    Wal row(String owner) => Wal(
          timerStart: 1798111000,
          device: 'omibatch',
          ownerUid: owner,
          filePath: name,
          storage: WalStorage.disk,
          codec: BleAudioCodec.opusFS320,
          seconds: 1,
        );
    final file = File('${dir.path}/$name');
    await file.writeAsBytes([1, 0, 0, 0, 11]);
    await player.ensureAudioFileExists(row('first'));
    await file.delete();
    await expectLater(player.shareAsAudio(row('second')), throwsException);
    expect(shared, isEmpty, reason: 'a missing source must not fall back to a different owner');
    await file.writeAsBytes([1, 0, 0, 0, 22]);
    await player.shareAsAudio(row('second'));
    expect(shared, [22]);
  });
}
