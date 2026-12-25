// Pause and Resume against a pendant with its own mute, its own link and, in some
// cases, a second phone. "Paused" is a claim about the pendant, so every test
// compares what the app says with what the pendant would do.
import 'dart:async';
import 'dart:io';
import 'dart:math';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/phone_call.dart' show PhoneCallState;
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

import '../../support/capture/capture_replay_world.dart';

/// The mute as the firmware keeps it: one bit, stored through restarts, set by any phone.
class _Pendant extends DeviceTransport {
  _Pendant({required this.hasMute});

  /// False for 3.0.22 and earlier.
  final bool hasMute;
  bool muted = false;
  bool linked = true;
  bool refuses = false;
  bool answersReads = true;
  Completer<void>? holdFeatures;
  final writes = <bool>[];

  /// Whether audio spoken now is kept anywhere: old firmware stores it only without a phone.
  bool get stores => hasMute ? !muted : !linked;

  @override
  String get deviceId => 'pendant-1';
  @override
  Future<void> connect() async {}
  @override
  Future<void> disconnect() async {}
  @override
  Future<bool> isConnected() async => linked;
  @override
  Future<bool> ping() async => linked;
  @override
  Stream<List<int>> getCharacteristicStream(String service, String characteristic) => const Stream.empty();
  @override
  Stream<DeviceTransportState> get connectionStateStream => const Stream.empty();
  @override
  Future<void> dispose() async {}

  @override
  Future<List<int>> readCharacteristic(String service, String characteristic) async {
    if (characteristic == OmiDeviceConnection.featuresCharacteristicUuid) {
      await holdFeatures?.future;
      if (!answersReads) throw StateError('read failed');
      return hasMute ? [0, OmiFeatures.captureMute >> 8, 0, 0] : [0, 0, 0, 0];
    }
    if (!answersReads) throw StateError('read failed');
    if (characteristic == OmiDeviceConnection.settingsMuteCharacteristicUuid) return [muted ? 1 : 0];
    return [];
  }

  @override
  Future<void> writeCharacteristic(String service, String characteristic, List<int> data) async {
    if (characteristic != OmiDeviceConnection.settingsMuteCharacteristicUuid) return;
    if (refuses || !linked) throw StateError('pendant refused');
    muted = data.single == 1;
    writes.add(muted);
  }
}

class _Link extends OmiDeviceConnection {
  _Link(super.device, _Pendant super.pendant);

  final _audio = StreamController<List<int>>.broadcast(sync: true);
  int open = 0;

  /// A new physical link on the same connection object.
  @override
  Object physicalLink = Object();

  void emitAudio() => _audio.add([0, 0, 0, ...List<int>.filled(80, 7)]);

  @override
  Future<StreamSubscription?> getBleAudioBytesListener({required void Function(List<int>) onAudioBytesReceived}) async {
    open++;
    return _audio.stream.listen(onAudioBytesReceived);
  }

  @override
  Future<StreamSubscription?> getBleButtonListener({required void Function(List<int>) onButtonReceived}) async => null;
}

void main() {
  final device = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
  late Directory directory;
  late CaptureReplayWorld world;
  late _Pendant pendant;
  late _Link link;

  bool saysPaused() => world.controller.isPaused && !world.controller.pausePending;

  Future<void> connect() async {
    pendant.linked = true;
    link = _Link(device, pendant);
    await world.controller.streamDeviceRecording(device: device);
    await world.settle();
  }

  Future<void> drop({bool short = true}) async {
    pendant.linked = false;
    world.controller.updateRecordingDevice(null, reconnectDeviceId: short ? device.id : null);
    await world.settle();
  }

  Future<void> boot({bool hasMute = true}) async {
    pendant = _Pendant(hasMute: hasMute);
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initialPrefs: {'uid': 'owner'},
      pendantCodec: BleAudioCodec.opus,
    );
    SharedPreferencesUtil().btDevice = device;
    world.deviceConnectionOverride = (_) async => pendant.linked ? link : null;
    await connect();
    expect(world.controller.isPaused, isFalse);
  }

  setUp(() async {
    OmiDeviceConnection.captureMuteRetryDelay = Duration.zero;
    directory = await Directory.systemTemp.createTemp('pendant_mute_');
  });
  tearDown(() async {
    await world.dispose();
    directory.deleteSync(recursive: true);
  });

  group('Paused is said only on this link\'s own word', () {
    test('a pendant whose mute cannot be read is not called Paused', () async {
      await boot();
      await world.controller.pauseCapture();
      await world.settle();
      expect(saysPaused(), isTrue);
      await drop();
      pendant.muted = false; // A second phone resumed it.
      pendant.answersReads = false;
      await connect();
      expect(pendant.stores, isTrue);
      expect(saysPaused(), isFalse);
      expect(world.controller.isPaused, isTrue, reason: 'Resume stays in reach');

      pendant.answersReads = true;
      await world.elapse(const Duration(minutes: 1));
      expect(world.controller.isPaused, isFalse, reason: 'the pendant answered: somebody resumed it');
    });

    test('a confirmed pause is not claimed for a pendant that is away', () async {
      await boot();
      await world.controller.pauseCapture();
      await world.settle();
      expect(saysPaused(), isTrue);
      await drop();
      expect(saysPaused(), isFalse);
      expect(world.controller.isPaused, isTrue);
      await connect();
      expect(saysPaused(), isTrue);
      expect(pendant.writes, [true]);
    });

    test('a pause saved by an older app version is asked again, not trusted', () async {
      await boot();
      await drop();
      await world.controller.pauseCapture();
      await SharedPreferencesUtil().remove('pendantMuteRequests');
      await SharedPreferencesUtil().remove('undeliveredPause');
      await world.reconstructProcess();
      expect(saysPaused(), isFalse);
      await connect();
      expect(pendant.muted, isTrue);
      expect(saysPaused(), isTrue);
    });
  });

  group('a pendant without the pause command (3.0.22 and earlier)', () {
    test('is Paused only while the link is up and this phone drops its audio', () async {
      await boot(hasMute: false);
      await drop();
      await world.controller.pauseCapture();
      expect(pendant.stores, isTrue);
      expect(saysPaused(), isFalse);

      await connect();
      link.emitAudio();
      await world.settle();
      expect(saysPaused(), isTrue);
      expect(link.open, 0, reason: 'nothing from the new link is taken');

      await drop();
      expect(pendant.stores, isTrue);
      expect(saysPaused(), isFalse);
    });

    test('a pause on a live link stops being Paused when the link drops', () async {
      await boot(hasMute: false);
      await world.controller.pauseCapture();
      await world.settle();
      expect(saysPaused(), isTrue);
      await drop();
      expect(saysPaused(), isFalse);
      await connect();
      expect(saysPaused(), isTrue);
      expect(link.open, 0);
    });

    test('after the app was closed, it drops audio before it says Paused', () async {
      await boot(hasMute: false);
      await world.controller.pauseCapture();
      await world.settle();
      await world.reconstructProcess();
      expect(saysPaused(), isFalse);
      expect(world.controller.isPaused, isTrue);
      await connect();
      link.emitAudio();
      await world.settle();
      expect(link.open, 0);
      expect(saysPaused(), isTrue);
    });

    test('a failed read does not pass for old firmware', () async {
      await boot(hasMute: false);
      await world.controller.pauseCapture();
      await world.settle();
      await drop();
      pendant.answersReads = false;
      await connect();
      expect(saysPaused(), isFalse);
    });
  });

  group('the pendant is asked before it is told', () {
    test('coming back does not undo a pause another phone made', () async {
      await boot();
      await drop();
      pendant.muted = true;
      await connect();
      expect(pendant.writes, isEmpty);
      expect(pendant.muted, isTrue);
      expect(saysPaused(), isTrue);
      expect(link.open, 0);
    });

    test('taking back a pause the pendant never heard does not undo another phone\'s pause', () async {
      await boot();
      await drop();
      await world.controller.pauseCapture();
      await world.controller.resumeCapture();
      pendant.muted = true; // A second phone, before or after: nothing can say.
      await connect();
      expect(pendant.muted, isTrue);
      expect(saysPaused(), isTrue);
      await world.controller.resumeCapture();
      await world.settle();
      expect(pendant.muted, isFalse);
      expect(world.controller.isPaused, isFalse);
    });

    test('a short drop that keeps the recording still reads the new link', () async {
      await boot();
      await world.controller.pauseCapture();
      await world.settle();
      link.physicalLink = Object(); // The link was replaced; capture was never told it was gone.
      expect(saysPaused(), isFalse);
      await connect();
      expect(saysPaused(), isTrue);
      expect(pendant.writes, [true]);
    });
  });

  group('a Resume the pendant has not answered', () {
    /// Paused on the pendant, which is away now, and then resumed on the phone.
    Future<void> resumeAway() async {
      await world.controller.pauseCapture();
      await world.settle();
      await drop();
      await world.controller.resumeCapture();
      await world.settle();
    }

    void expectWaiting() {
      expect(world.controller.isPaused, isTrue, reason: 'nothing may look like recording over a muted pendant');
      expect(world.controller.resumePending, isTrue);
    }

    test('is waited for while the pendant is away or silent, also after a restart', () async {
      await boot();
      await resumeAway();
      expectWaiting();
      await world.reconstructProcess();
      expectWaiting();
      pendant.answersReads = false;
      await connect();
      await world.elapse(const Duration(minutes: 5)); // Past every retry.
      expect(pendant.muted, isTrue);
      expectWaiting();
      expect(link.open, 0);

      // Another phone resumed it: that is the answer.
      await drop();
      pendant
        ..answersReads = true
        ..muted = false;
      await connect();
      expect(world.controller.isPaused, isFalse);
      expect(link.open, 1);
    });

    test('is not sent over a pause that can be newer, and works when it is asked again', () async {
      await boot();
      await resumeAway();
      // A second phone resumes and pauses again. The pendant looks as it did before.
      pendant
        ..muted = false
        ..muted = true;
      await connect();
      expect(pendant.writes, [true], reason: 'only the pause of this phone');
      expect(saysPaused(), isTrue);
      await world.controller.resumeCapture();
      await world.settle();
      expect(pendant.muted, isFalse);
      expect(world.controller.isPaused, isFalse);
      expect(link.open, 1);
    });

    test('is not sent either once an answer was lost', () async {
      await boot();
      await world.controller.pauseCapture();
      await world.settle();
      pendant.refuses = true;
      await expectLater(world.controller.resumeCapture(), throwsStateError);
      expectWaiting();
      await drop();
      await world.controller.resumeCapture();
      pendant
        ..refuses = false
        ..writes.clear();
      await connect();
      expect(pendant.writes, isEmpty);
      expect(saysPaused(), isTrue);
    });

    test('ends as Paused when the pendant answers that it is still muted', () async {
      await boot();
      await world.controller.pauseCapture();
      await world.settle();
      pendant.refuses = true;
      await expectLater(world.controller.resumeCapture(), throwsStateError);
      expectWaiting();
      await world.elapse(const Duration(seconds: 10));
      expect(saysPaused(), isTrue);
      expect(world.controller.resumePending, isFalse);
    });

    test('made during a call is sent after it, on the same link', () async {
      await boot();
      await world.controller.pauseCapture();
      await world.settle();
      world.omiCall.value = PhoneCallState.active;
      await world.settle();
      await world.controller.resumeCapture();
      await world.settle();
      expect(pendant.muted, isTrue, reason: 'the call is not for the pendant');
      world.omiCall.value = PhoneCallState.idle;
      await world.settle();
      expect(pendant.muted, isFalse);
      expect(world.controller.isPaused, isFalse);
      expect(link.open, 2, reason: 'once before the pause, once after the call');
    });

    test('is enough for a pendant without the pause command, once it is known to be one', () async {
      await boot(hasMute: false);
      await resumeAway();
      expectWaiting();
      pendant.answersReads = false;
      await connect();
      expectWaiting();
      pendant.answersReads = true;
      await world.elapse(const Duration(seconds: 10));
      expect(world.controller.isPaused, isFalse);
      expect(link.open, 1);
    });
  });

  test('requests are kept per account: one does not replace another', () async {
    await boot();
    await drop();
    await world.controller.pauseCapture();
    final prefs = SharedPreferencesUtil();
    await clearPreferencesForSignOut();
    prefs.uid = 'someone-else';
    await world.reconstructProcess();
    await connect();
    await world.controller.pauseCapture();
    await world.controller.resumeCapture();
    await world.settle();
    await drop();
    await world.controller.pauseCapture();
    pendant.writes.clear();
    await drop(short: false);
    await clearPreferencesForSignOut();
    prefs.uid = 'owner';
    await world.reconstructProcess();
    await connect();
    expect(pendant.writes, [true], reason: 'the pause of the first account');
    expect(saysPaused(), isTrue);

    pendant.muted = false;
    await drop(short: false);
    prefs.uid = 'someone-else';
    await world.reconstructProcess();
    await connect();
    expect(pendant.writes, [true, true], reason: 'and that of the second');
  });

  group('delivering a waiting pause', () {
    test('stops after a few refusals, still says so, and asks again on a new link', () async {
      await boot();
      await drop();
      await world.controller.pauseCapture();
      pendant.refuses = true;
      await connect();
      var asked = 0;
      world.deviceConnectionOverride = (_) async {
        asked++;
        return pendant.linked ? link : null;
      };
      Future<void> wait() async {
        for (var i = 0; i < 40; i++) {
          await world.elapse(const Duration(seconds: 30));
        }
      }

      await wait();
      expect(asked, inInclusiveRange(4, 8));
      final spent = asked;
      await wait();
      expect(asked, spent);
      expect(saysPaused(), isFalse);
      expect(world.controller.isPaused, isTrue);

      await drop();
      pendant.refuses = false;
      await connect();
      expect(pendant.muted, isTrue);
      expect(saysPaused(), isTrue);
    });

    test('is not sent for another account that signed in while the pendant was being reached', () async {
      await boot();
      await drop();
      await world.controller.pauseCapture();
      pendant.refuses = true;
      await connect();
      pendant.refuses = false;
      final hold = pendant.holdFeatures = Completer<void>();
      await world.elapse(const Duration(seconds: 3)); // The retry is on its way.
      SharedPreferencesUtil().uid = 'someone-else';
      hold.complete();
      pendant.holdFeatures = null;
      await world.settle();
      expect(pendant.writes, isEmpty);
      SharedPreferencesUtil().uid = 'owner';
      await drop();
      await connect();
      expect(pendant.muted, isTrue, reason: 'the owner\'s own request is still there');
    });

    test('waits through sign-out, names nobody, and is not replayed for another account', () async {
      await boot();
      await drop();
      await world.controller.pauseCapture();
      final prefs = SharedPreferencesUtil();
      await clearPreferencesForSignOut();
      final saved = prefs.getString(SharedPreferencesUtil.pendantMuteRequestsKey);
      expect(saved, isNotEmpty);
      expect(saved, isNot(contains('owner')));
      prefs.uid = 'someone-else';
      await world.reconstructProcess();
      await connect();
      expect(pendant.writes, isEmpty);
      await drop(short: false);
      prefs.uid = 'owner';
      await world.reconstructProcess();
      await connect();
      expect(pendant.writes, [true]);
    });

    test('is delivered even if another phone emptied the pendant since', () async {
      await boot();
      await drop();
      await world.controller.pauseCapture();
      pendant.muted = false;
      await connect();
      expect(pendant.muted, isTrue);
      expect(saysPaused(), isTrue);
    });
  });

  for (final hasMute in [true, false]) {
    group('any order of taps, drops, refusals, failed reads, restarts and a second phone (mute $hasMute)', () {
      for (var seed = 0; seed < 30; seed++) {
        test('never says Paused over a pendant that keeps audio (seed $seed)', () async {
          await boot(hasMute: hasMute);
          final random = Random(seed);
          final trace = <String>[];
          bool? wanted; // This phone's last tap, until the pendant confirmed it.

          void check() {
            final reason = '${trace.join(', ')}: paused ${world.controller.isPaused}, '
                'pending ${world.controller.pausePending}, muted ${pendant.muted}';
            if (saysPaused()) {
              expect(pendant.linked, isTrue, reason: reason);
              expect(pendant.stores, isFalse, reason: reason);
            }
            if (pendant.writes.isNotEmpty) {
              if (!pendant.writes.last) expect(wanted, isFalse, reason: 'unmuted unasked: $reason');
              pendant.writes.clear();
            }
            if (wanted == false && pendant.linked) {
              if (!world.controller.isPaused) expect(pendant.muted, isFalse, reason: 'looks resumed: $reason');
              if (!world.controller.resumePending) wanted = null;
            }
          }

          Future<void> tap(bool pause) async {
            if (world.controller.isPaused == pause) return;
            trace.add(pause ? 'pause' : 'resume');
            wanted = pause;
            try {
              await (pause ? world.controller.pauseCapture() : world.controller.resumeCapture());
            } on StateError catch (_) {
              // The screen says it failed.
            }
            await world.settle();
          }

          for (var step = 0; step < 16; step++) {
            switch (random.nextInt(9)) {
              case 0 || 1:
                await tap(true);
              case 2:
                await tap(false);
              case 3 || 4:
                trace.add(pendant.linked ? 'drop' : 'link');
                await (pendant.linked ? drop(short: random.nextBool()) : connect());
              case 5:
                pendant.refuses = !pendant.refuses;
                trace.add(pendant.refuses ? 'refuse' : 'accept');
              case 6:
                pendant.answersReads = !pendant.answersReads;
                trace.add(pendant.answersReads ? 'answer' : 'silent');
              case 7:
                final wait = random.nextBool() ? 10 : 200;
                trace.add('wait $wait s');
                await world.elapse(Duration(seconds: wait));
              case 8:
                if (pendant.linked) {
                  trace.add('restart');
                  pendant.linked = false;
                  await world.reconstructProcess();
                } else if (hasMute) {
                  pendant.muted = random.nextBool();
                  trace.add('second phone sets ${pendant.muted}');
                }
            }
            check();
          }

          pendant
            ..refuses = false
            ..answersReads = true;
          if (pendant.linked) await drop();
          await connect();
          await world.elapse(const Duration(seconds: 90));
          trace.add('settled');
          check();
          expect(world.controller.pausePending, isFalse, reason: trace.join(', '));
          if (hasMute) expect(world.controller.isPaused, pendant.muted, reason: trace.join(', '));
        });
      }
    });
  }
}
