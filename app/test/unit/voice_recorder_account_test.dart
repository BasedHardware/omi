// Owns one rule: a chat voice note belongs to the account that recorded it. Only that account is offered it after
// a restart, and one note being put away never costs the next one its audio.

import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/main.dart' show appProviders;
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/signed_in_accounts.dart';

class _Mic implements IMicRecorderService {
  late Function(Uint8List bytes) hear;

  @override
  Future<void> start({
    required Function(Uint8List bytes) onByteReceived,
    Function()? onRecording,
    Function()? onStop,
    Function()? onInitializing,
    Function()? onStalled,
    Function(bool began)? onInterruption,
  }) async =>
      hear = onByteReceived;

  @override
  void stop() {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// Refuses every write and keeps what it held.
class _FullStore extends InMemorySharedPreferencesStore {
  _FullStore(super.data) : super.withData();

  @override
  Future<bool> setValue(String valueType, String key, Object value) async => false;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const paths = MethodChannel('plugins.flutter.io/path_provider');
  const permissions = MethodChannel('flutter.baseflow.com/permissions/methods');

  late Directory folder;
  late SignedInAccounts accounts;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    accounts = SignedInAccounts.install('first');
    folder = Directory.systemTemp.createTempSync('voice_note_account_');
    messenger.setMockMethodCallHandler(paths, (_) async => folder.path);
    messenger.setMockMethodCallHandler(
      permissions,
      (call) async => call.method == 'requestPermissions' ? {for (final p in call.arguments as List) p: 1} : 1,
    );
  });

  tearDown(() {
    messenger.setMockMethodCallHandler(paths, null);
    messenger.setMockMethodCallHandler(permissions, null);
    folder.deleteSync(recursive: true);
  });

  /// A second of sound in which every sample byte is [mark], so a transcript can tell whose it was.
  Uint8List sound(int mark, {int seconds = 1}) => Uint8List(32000 * seconds)..fillRange(0, 32000 * seconds, mark);

  Future<String> readMark(List<File> files) async {
    final bytes = await files.single.readAsBytes();
    expect(bytes.skip(44).toSet(), hasLength(1), reason: 'a note holds one recording only');
    return 'sound ${bytes.last}';
  }

  /// Records a note that cannot be sent, as when the phone is offline, then the app is closed.
  Future<File> leaveUnsentNote(int mark) async {
    final mic = _Mic();
    final before = folder.listSync(recursive: true).map((e) => e.path).toSet();
    final provider = VoiceRecorderProvider(mic: mic, transcriber: (_) async => throw const SocketException('offline'));
    await provider.startRecording();
    mic.hear(sound(mark));
    await provider.processRecording();
    expect(provider.state, VoiceRecorderState.transcribeFailed);
    provider.dispose();
    return folder.listSync(recursive: true).whereType<File>().singleWhere((f) => !before.contains(f.path));
  }

  Future<VoiceRecorderProvider> restart() async {
    final provider = VoiceRecorderProvider(mic: _Mic(), transcriber: readMark);
    addTearDown(provider.dispose);
    await provider.checkPendingRecording();
    return provider;
  }

  test('an unsent note is offered after a restart only to the account that recorded it', () async {
    final note = await leaveUnsentNote(1);

    accounts.arrive('second');
    expect((await restart()).state, VoiceRecorderState.idle);
    expect(note.existsSync(), isTrue);

    accounts.leave();
    expect((await restart()).state, VoiceRecorderState.idle);
    expect(note.existsSync(), isTrue);

    accounts.arrive('first');
    final provider = await restart();
    expect(provider.state, VoiceRecorderState.pendingRecovery);
    String? words;
    provider.setCallbacks(onTranscriptReady: (transcript, _) => words = transcript);
    await provider.retry();
    expect(words, 'sound 1');
  });

  test('a note the next account records does not replace the one still waiting', () async {
    await leaveUnsentNote(1);
    accounts.arrive('second');
    await leaveUnsentNote(2);

    for (final (account, words) in [('first', 'sound 1'), ('second', 'sound 2')]) {
      accounts.arrive(account);
      final provider = await restart();
      String? heard;
      provider.setCallbacks(onTranscriptReady: (transcript, _) => heard = transcript);
      await provider.retry();
      expect(heard, words);
    }
  });

  group('a note saved before notes had an owner', () {
    late File note;
    setUp(() async {
      await WalFileManager.init();
      note = File('${folder.path}/old.wav')..writeAsBytesSync([...List.filled(44, 0), 7, 7]);
      await SharedPreferencesUtil().saveString('voice_recorder_pending_wav_path', note.path);
    });

    test('is offered to the only account this phone knows, and is theirs from then on', () async {
      await SharedPreferencesUtil().saveStringList('pairedDeviceIds:first', ['PENDANT']);
      expect((await restart()).state, VoiceRecorderState.pendingRecovery);
      final provider = await restart();
      String? words;
      provider.setCallbacks(onTranscriptReady: (transcript, _) => words = transcript);
      await provider.retry();
      expect(words, 'sound 7');
    });

    final traces = <String, Future<void> Function()>{
      'paired a pendant': () => SharedPreferencesUtil().saveStringList('pairedDeviceIds:other', ['PENDANT']),
      'was deleted': () => saveDeletedAccountUids(['other']),
      'has a recording': () => File('${folder.path}/wals.json').writeAsString(jsonEncode({
            'wals': [
              {
                'file_path': 'audio_phone_opus_fs320_16000_1_fs320_1720000000.bin',
                'timer_start': 1720000000,
                'codec': 'opus_fs320',
                'storage': 'disk',
                'status': 'miss',
                'owner_uid': 'other',
                'seconds': 1,
                'total_frames': 50,
              }
            ],
          })),
      'has a recording an older version named': () =>
          File('${folder.path}/omibatch_owners.json').writeAsString('{"audio_omibatch_1.bin":"other"}'),
      'has a recording cut off by a closed app': () =>
          File('${folder.path}/audio_omibatch_1.bin.owner.json').writeAsString('{"uid":"other"}'),
    };
    for (final MapEntry(key: trace, value: leave) in traces.entries) {
      test('stays unoffered when another account $trace here', () async {
        await leave();
        expect((await restart()).state, VoiceRecorderState.idle);
        expect(note.existsSync(), isTrue);
      });
    }

    test('is offered the next time chat opens when this phone could not be read the first time', () async {
      messenger.setMockMethodCallHandler(paths, (_) async => throw PlatformException(code: 'busy'));
      final provider = await restart();
      expect(provider.state, VoiceRecorderState.idle);
      messenger.setMockMethodCallHandler(paths, (_) async => folder.path);
      await provider.checkPendingRecording();
      expect(provider.state, VoiceRecorderState.pendingRecovery);
    });

    test('is offered, and keeps its old place, when its new one cannot be saved', () async {
      final store = SharedPreferencesStorePlatform.instance;
      addTearDown(() => SharedPreferencesStorePlatform.instance = store);
      SharedPreferencesStorePlatform.instance = _FullStore(await store.getAll());
      expect((await restart()).state, VoiceRecorderState.pendingRecovery);

      // The app is closed: only what was really saved is left.
      await (await SharedPreferences.getInstance()).reload();
      expect((await restart()).state, VoiceRecorderState.pendingRecovery);
    });

    test('leaves with the account that signs out, so the next one is not offered it', () async {
      final provider = VoiceRecorderProvider(mic: _Mic());
      addTearDown(provider.dispose);
      await provider.clearUserData(ownerUid: 'first');
      accounts.arrive('second');
      expect((await restart()).state, VoiceRecorderState.idle);
      expect(note.existsSync(), isFalse);
    });
  });

  /// A note [account] could not send in an earlier run.
  File savedNote(String account) {
    final note = File('${folder.path}/$account.wav')..writeAsBytesSync([...List.filled(44, 0), 1, 1]);
    SharedPreferencesUtil().saveString('voice_recorder_pending_wav_path:$account', note.path);
    return note;
  }

  testWidgets('the clean-up of a leaving account that never opened chat keeps the note of the next one',
      (tester) async {
    final note = savedNote('second');
    accounts.arrive('second');
    late BuildContext app;
    await tester.pumpWidget(MultiProvider(
      providers: [appProviders().whereType<ChangeNotifierProvider<VoiceRecorderProvider>>().single],
      child: Builder(builder: (context) {
        app = context;
        return const SizedBox();
      }),
    ));
    // The first use of the app's recorder.
    final recorder = app.read<VoiceRecorderProvider>();
    await tester.runAsync(() => recorder.clearUserData(ownerUid: 'first'));
    expect(note.existsSync(), isTrue);
    await recorder.checkPendingRecording();
    expect(recorder.state, VoiceRecorderState.pendingRecovery);
  });

  test('a clean-up deletes the open note of the account that leaves, never of another one', () async {
    final note = savedNote('first');
    final provider = await restart();
    await provider.clearUserData(ownerUid: 'second');
    expect(provider.state, VoiceRecorderState.pendingRecovery);
    expect(note.existsSync(), isTrue);

    await provider.clearUserData(ownerUid: 'first');
    expect(provider.state, VoiceRecorderState.idle);
    expect(note.existsSync(), isFalse);
  });

  test('a clean-up deletes the saved note of an account that never opened chat in this run', () async {
    final note = savedNote('first');
    final provider = VoiceRecorderProvider(mic: _Mic(), transcriber: readMark);
    addTearDown(provider.dispose);
    await provider.clearUserData(ownerUid: 'first');
    expect(note.existsSync(), isFalse);
    expect(SharedPreferencesUtil().getString('voice_recorder_pending_wav_path:first'), isEmpty);
  });

  test('someone who signs in after a signed-out start is offered their note, once', () async {
    final note = savedNote('first');
    accounts.leave();
    final provider = await restart();
    expect(provider.state, VoiceRecorderState.idle);

    accounts.arrive('first');
    await provider.checkPendingRecording();
    expect(provider.state, VoiceRecorderState.pendingRecovery);

    provider.close();
    while (note.existsSync()) {
      await Future<void>.delayed(const Duration(milliseconds: 1));
    }
    savedNote('first');
    await provider.checkPendingRecording();
    expect(provider.state, VoiceRecorderState.idle, reason: 'the note was already dealt with in this run');
  });

  test('looking for a saved note leaves the one being recorded alone', () async {
    savedNote('first');
    final provider = VoiceRecorderProvider(mic: _Mic());
    addTearDown(provider.dispose);
    await provider.startRecording();
    await provider.checkPendingRecording();
    expect(provider.state, VoiceRecorderState.recording);
  });

  for (final next in ['second', 'first']) {
    final who = next == 'first' ? 'the same account, back again,' : 'the next account';

    /// [next] records while the first account's note, in the state [reach] left it in, is still being put away.
    Future<void> recordDuringRetirement(Future<void> Function(VoiceRecorderProvider, _Mic) reach) async {
      final mic = _Mic();
      final sent = <String>[];
      final provider = VoiceRecorderProvider(
        mic: mic,
        transcriber: (files) async {
          sent.add(await readMark(files));
          return sent.last;
        },
      );
      addTearDown(provider.dispose);
      await provider.startRecording();
      mic.hear(sound(1, seconds: 60));
      await reach(provider, mic);

      final retired = provider.clearUserData(ownerUid: 'first');
      accounts
        ..leave()
        ..arrive(next);
      String? words;
      var closed = 0;
      provider.setCallbacks(onTranscriptReady: (transcript, _) => words = transcript, onClose: () => closed++);
      await provider.startRecording();
      mic.hear(sound(2));
      await retired;
      expect(provider.state, VoiceRecorderState.recording);
      expect(closed, 0, reason: 'the note being recorded is not closed by the old one');
      await provider.processRecording();

      expect(sent, ['sound 2']);
      expect(words, 'sound 2');
      await pumpEventQueue();
      expect(folder.listSync(recursive: true).whereType<File>(), isEmpty, reason: 'both notes are cleaned up');
    }

    test('$who keeps a note begun while the last recording is still closing', () async {
      await recordDuringRetirement((_, __) async {});
    });

    test('$who keeps a note begun while the last one is being prepared', () async {
      Future<void>? preparing;
      await recordDuringRetirement((provider, _) async {
        preparing = provider.processRecording();
      });
      await preparing;
    });

    test('$who keeps a note begun while the last one is being converted', () async {
      Future<void>? preparing;
      await recordDuringRetirement((provider, _) async {
        preparing = provider.processRecording();
        bool converting() => folder.listSync(recursive: true).any((file) => file.path.endsWith('.wav'));
        while (!converting()) {
          await Future<void>.delayed(Duration.zero);
        }
      });
      await preparing;
    });
  }
}
