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

  /// The link breaks right after the pendant took a write, before it can be read back.
  bool breaksAfterWrite = false;

  /// The pendant takes a write, but the phone never hears so.
  bool losesAnswers = false;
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
    if (breaksAfterWrite) answersReads = false;
    if (losesAnswers) throw StateError('no answer');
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

  /// The phone's app starts again. Taps are forgotten, what is saved is not.
  Future<void> restart() => world.reconstructProcess();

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

  test('a pause kept for the next account is not sent to an Omi that records', () async {
    await boot();
    await world.controller.pauseCapture();
    await world.settle();
    expect(pendant.muted, isTrue);
    await world.controller.clearUserData();
    await SharedPreferencesUtil().clear(); // Use a Different Account.
    world.killProcess();
    await restart();
    expect(world.controller.isPaused, isTrue, reason: 'the pause belongs to the phone');

    SharedPreferencesUtil()
      ..uid = 'someone-else'
      ..btDevice = device;
    pendant = _Pendant(hasMute: true);
    await connect();
    expect(pendant.writes, isEmpty);
    expect(world.controller.isPaused, isFalse);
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
      await restart();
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
      await restart();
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
      await restart();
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

    void expectSent() {
      expect(pendant.muted, isFalse);
      expect(world.controller.isPaused, isFalse);
      expect(link.open, 1, reason: 'and its audio is taken');
    }

    /// Stays paused, and one more tap is enough.
    Future<void> expectAskedAgain() async {
      expect(pendant.muted, isTrue);
      expect(pendant.writes, isEmpty);
      expect(saysPaused(), isTrue);
      expect(world.controller.resumePending, isFalse);
      expect(link.open, 0);
      await drop();
      await connect();
      expect(saysPaused(), isTrue);
      await world.controller.resumeCapture();
      await world.settle();
      expect(pendant.muted, isFalse);
      expect(world.controller.isPaused, isFalse);
    }

    test('is sent by itself when the pendant comes back muted within 10 minutes', () async {
      await boot();
      await resumeAway();
      await world.elapse(const Duration(minutes: 10));
      expectWaiting();
      await connect();
      expectSent();
      expect(pendant.writes, [true, false]);
    });

    test('is asked for again after more than 10 minutes', () async {
      await boot();
      await resumeAway();
      pendant.writes.clear();
      await world.elapse(const Duration(minutes: 10, seconds: 1));
      await connect();
      await expectAskedAgain();
    });

    test('counts from the last tap', () async {
      await boot();
      await resumeAway();
      await world.elapse(const Duration(minutes: 9));
      await world.controller.resumeCapture();
      await world.elapse(const Duration(minutes: 9));
      await connect();
      expectSent();
    });

    test('is as old as the phone\'s own clock says, whatever its date says', () async {
      await boot();
      var sinceBoot = const Duration(hours: 5);
      world.bootClock = () => sinceBoot;
      await resumeAway();
      sinceBoot += const Duration(minutes: 11); // The date was set back: it moved by nothing.
      pendant.writes.clear();
      await connect();
      await expectAskedAgain();
      await world.controller.pauseCapture();
      await world.settle();
      await drop();
      await world.controller.resumeCapture();
      sinceBoot += const Duration(minutes: 1);
      await world.elapse(const Duration(minutes: 30)); // The date was set forward.
      await connect();
      expect(pendant.muted, isFalse);
      expect(world.controller.isPaused, isFalse);
    });

    test('is old on a phone without such a clock', () async {
      await boot();
      world.bootClock = () => null;
      await resumeAway();
      pendant.writes.clear();
      await connect();
      await expectAskedAgain();
    });

    test('is old once the app was started again', () async {
      await boot();
      await resumeAway();
      pendant.writes.clear();
      await restart();
      expectWaiting();
      await connect();
      await expectAskedAgain();
    });

    test('made after the app was started again is sent', () async {
      await boot();
      await world.controller.pauseCapture();
      await world.settle();
      await restart();
      await world.controller.resumeCapture();
      await connect();
      expectSent();
    });

    test('is sent although the pendant refused it before, for as long as it counts', () async {
      await boot();
      await world.controller.pauseCapture();
      await world.settle();
      pendant.refuses = true;
      await expectLater(world.controller.resumeCapture(), throwsStateError);
      expectWaiting();
      await world.elapse(const Duration(seconds: 3));
      expectWaiting();
      pendant.refuses = false;
      await world.elapse(const Duration(seconds: 10));
      expect(pendant.muted, isFalse);
      expect(world.controller.isPaused, isFalse);
    });

    test('ends when the pendant refused it to the last: Paused, and a new tap works', () async {
      await boot();
      await world.controller.pauseCapture();
      await world.settle();
      pendant.refuses = true;
      await expectLater(world.controller.resumeCapture(), throwsStateError);
      for (final seconds in [2, 5, 15]) {
        await world.elapse(Duration(seconds: seconds));
        expectWaiting();
      }
      await world.elapse(const Duration(seconds: 30));
      expect(saysPaused(), isTrue);
      expect(world.controller.resumePending, isFalse);
      pendant.refuses = false;
      await world.controller.resumeCapture();
      await world.settle();
      expect(pendant.muted, isFalse);
      expect(world.controller.isPaused, isFalse);
    });

    test('ends as recording when the pendant took the last try without an answer', () async {
      await boot();
      await world.controller.pauseCapture();
      await world.settle();
      pendant.refuses = true;
      await expectLater(world.controller.resumeCapture(), throwsStateError);
      for (final seconds in [2, 5, 15]) {
        await world.elapse(Duration(seconds: seconds));
      }
      expectWaiting();
      pendant
        ..refuses = false
        ..losesAnswers = true;
      await world.elapse(const Duration(seconds: 30));
      expect(pendant.muted, isFalse);
      expect(world.controller.isPaused, isFalse);
    });

    test('a pause this phone sent and heard no answer to is its own, not another phone\'s', () async {
      await boot();
      pendant.losesAnswers = true;
      await expectLater(world.controller.pauseCapture(), throwsStateError);
      expect(pendant.muted, isTrue);
      await drop();
      pendant.losesAnswers = false;
      await world.controller.pauseDeviceRecording();
      expect(world.controller.isPaused, isTrue);
      await world.controller.resumeCapture();
      await connect();
      expect(pendant.muted, isFalse);
      expect(world.controller.isPaused, isFalse);
    });

    group('and a second phone', () {
      test('that resumed and paused again unseen cannot be told from this phone\'s own pause', () async {
        await boot();
        await resumeAway();
        pendant
          ..muted = false
          ..muted = true;
        await connect();
        expectSent();
      });

      test('paused again after the pendant had taken this Resume: stays paused', () async {
        await boot();
        await world.controller.pauseCapture();
        await world.settle();
        pendant.breaksAfterWrite = true;
        await expectLater(world.controller.resumeCapture(), throwsStateError);
        expect(pendant.muted, isFalse);
        await drop();
        pendant
          ..breaksAfterWrite = false
          ..answersReads = true
          ..muted = true
          ..writes.clear();
        link.open = 0;
        await connect();
        await expectAskedAgain();
      });

      test('paused a pendant this phone had left recording: stays paused, also after a second tap', () async {
        await boot();
        await drop();
        await world.controller.pauseCapture();
        await world.controller.resumeCapture();
        pendant.muted = true;
        await world.controller.resumeCapture();
        await connect();
        await expectAskedAgain();
      });

      test('paused it while a Pause from before a restart was still waiting: stays paused', () async {
        await boot();
        await drop();
        await world.controller.pauseCapture();
        await restart();
        await world.controller.resumeCapture();
        pendant.muted = true;
        await connect();
        await expectAskedAgain();
      });
    });

    group('and a second account on this phone', () {
      final prefs = SharedPreferencesUtil();

      Future<void> signIn(String uid) async {
        await drop(short: false);
        prefs.uid = uid;
      }

      test('is not sent for the other account, and is sent for its own', () async {
        await boot();
        await resumeAway();
        pendant.writes.clear();
        await signIn('someone-else');
        await connect();
        expect(pendant.writes, isEmpty);
        expect(saysPaused(), isTrue);
        await signIn('owner');
        await connect();
        expect(pendant.writes, [false]);
        expect(world.controller.isPaused, isFalse);
      });

      test('is not sent over a pause the other account made after it', () async {
        await boot();
        await resumeAway();
        await signIn('someone-else');
        await connect();
        await world.controller.resumeCapture();
        await world.controller.pauseCapture();
        await world.settle();
        expect(pendant.muted, isTrue);
        pendant.writes.clear();
        await signIn('owner');
        await connect();
        expect(pendant.writes, isEmpty);
        expect(saysPaused(), isTrue);
      });
    });

    test('is not sent over a pause the other account asked for while the pendant was away', () async {
      await boot();
      await resumeAway();
      pendant.writes.clear();
      SharedPreferencesUtil().uid = 'someone-else';
      await world.controller.pauseDeviceRecording();
      SharedPreferencesUtil().uid = 'owner';
      await connect();
      expect(pendant.writes, isEmpty);
      expect(saysPaused(), isTrue);
    });

    test('is forgotten when the other account pauses, also if the link never drops', () async {
      await boot();
      final prefs = SharedPreferencesUtil();
      await world.controller.pauseCapture();
      await world.settle();
      pendant.refuses = true;
      await expectLater(world.controller.resumeCapture(), throwsStateError);
      pendant.refuses = false;
      prefs.uid = 'someone-else';
      await world.controller.resumeCapture();
      await world.controller.pauseCapture();
      await world.settle();
      expect(pendant.muted, isTrue);
      pendant.writes.clear();
      prefs.uid = 'owner';
      expect(world.controller.resumePending, isFalse);
      await world.elapse(const Duration(minutes: 1));
      await world.controller.streamDeviceRecording(device: device); // The same link.
      await world.settle();
      expect(pendant.writes, isEmpty);
      expect(saysPaused(), isTrue);
    });

    test('is not made fresh again by the tap of another account', () async {
      await boot();
      await resumeAway();
      pendant.writes.clear();
      await world.elapse(const Duration(minutes: 11));
      SharedPreferencesUtil().uid = 'someone-else';
      await world.controller.resumeCapture();
      SharedPreferencesUtil().uid = 'owner';
      await connect();
      expect(pendant.writes, isEmpty);
      expect(saysPaused(), isTrue);
    });

    test('is not sent to another pendant', () async {
      await boot();
      await resumeAway();
      pendant.writes.clear();
      final other = BtDevice(id: 'pendant-2', name: 'Omi', type: DeviceType.omi, rssi: -40);
      pendant.linked = true; // Muted too.
      link = _Link(other, pendant);
      SharedPreferencesUtil().btDevice = other;
      await world.controller.streamDeviceRecording(device: other);
      await world.settle();
      expect(pendant.writes, isEmpty);
      expect(saysPaused(), isTrue);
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

    for (final away in [false, true]) {
      test('ends after 10 minutes of a call on a connected pendant (tapped while away $away)', () async {
        await boot();
        await world.controller.pauseCapture();
        await world.settle();
        world.omiCall.value = PhoneCallState.active;
        await world.settle();
        if (away) await drop();
        await world.controller.resumeCapture();
        if (away) await connect();
        await world.elapse(const Duration(minutes: 10));
        if (away) expectWaiting();
        await world.elapse(const Duration(seconds: 1));
        expect(saysPaused(), isTrue);
        expect(world.controller.resumePending, isFalse);
        world.omiCall.value = PhoneCallState.idle;
        await world.settle();
        expect(pendant.muted, isTrue);
        expect(saysPaused(), isTrue);
        await world.controller.resumeCapture();
        await world.settle();
        expect(pendant.muted, isFalse);
        expect(world.controller.isPaused, isFalse);
      });
    }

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
    await restart();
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
    await restart();
    await connect();
    expect(pendant.writes, [true], reason: 'the pause of the first account');
    expect(saysPaused(), isTrue);

    pendant.muted = false;
    await drop(short: false);
    prefs.uid = 'someone-else';
    await restart();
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
      await restart();
      await connect();
      expect(pendant.writes, isEmpty);
      await drop(short: false);
      prefs.uid = 'owner';
      await restart();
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
      for (var seed = 0; seed < 60; seed++) {
        test('never says Paused over a pendant that keeps audio (seed $seed)', () async {
          await boot(hasMute: hasMute);
          final random = Random(seed);
          final trace = <String>[];
          bool? wanted; // This phone's last tap, until the pendant confirmed it or the app gave up.
          DateTime? resumedAt; // Null as well once the app was started again.
          var alone = true; // No second phone.
          bool fresh() => resumedAt != null && world.clock.now().difference(resumedAt!) <= const Duration(minutes: 10);

          void check() {
            final reason = '${trace.join(', ')}: paused ${world.controller.isPaused}, '
                'pending ${world.controller.pausePending}, muted ${pendant.muted}';
            if (saysPaused()) {
              expect(pendant.linked, isTrue, reason: reason);
              expect(pendant.stores, isFalse, reason: reason);
            }
            if (pendant.writes.isNotEmpty) {
              if (!pendant.writes.last) {
                expect(wanted, isFalse, reason: 'unmuted unasked: $reason');
                expect(fresh(), isTrue, reason: 'unmuted for an old tap: $reason');
              }
              pendant.writes.clear();
            }
            if (wanted == false && pendant.linked) {
              if (!world.controller.isPaused) expect(pendant.muted, isFalse, reason: 'looks resumed: $reason');
              if (!world.controller.resumePending) {
                if (alone && fresh() && saysPaused()) expect(pendant.refuses, isTrue, reason: 'gave up early: $reason');
                wanted = null;
              }
            }
          }

          Future<void> tap(bool pause) async {
            if (world.controller.isPaused == pause) return;
            trace.add(pause ? 'pause' : 'resume');
            wanted = pause;
            resumedAt = pause ? null : world.clock.now();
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
                final wait = const [10, 200, 700][random.nextInt(3)];
                trace.add('wait $wait s');
                await world.elapse(Duration(seconds: wait));
              case 8:
                if (pendant.linked) {
                  trace.add('restart');
                  pendant.linked = false;
                  resumedAt = null;
                  await restart();
                } else if (hasMute) {
                  pendant.muted = random.nextBool();
                  alone = false;
                  trace.add('second phone sets ${pendant.muted}');
                }
            }
            check();
          }

          pendant
            ..refuses = false
            ..answersReads = true;
          if (pendant.linked) await drop();
          final counts = wanted == false && fresh();
          await connect();
          if (alone && counts) expect(pendant.muted, isFalse, reason: 'a fresh Resume was lost: ${trace.join(', ')}');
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
