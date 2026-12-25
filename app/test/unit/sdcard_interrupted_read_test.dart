import 'dart:async';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/wals/device_file_log.dart';
import 'package:omi/services/wals/sdcard_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

const _framesPerPacket = 5;

/// The storage thread of firmware before 3.0.16 (storage.c of the CV1 and the
/// devkit): one file, one offset. The offset counts what was sent, is saved when
/// the link drops, and is what the next listing reports as already read. The
/// pendant records to the same file whenever the link is down.
class _Pendant implements OmiDeviceConnection {
  _Pendant(int packets) : card = List.generate(packets, (i) => i);

  /// What each packet on the card holds, so a test can see what is missing.
  List<int> card;
  int offset = 0;
  bool up = true;
  @override
  int connectionEpoch = 0;
  int? dropAfter; // packets sent before the link drops
  int inFlight = 0; // of those, how many never reach the phone
  int recordsWhileAway = 0;
  final late = <int>[]; // packets of the read before that arrive soon after the phone listens again
  final surplus = <int>[]; // the same, but only once the next read has started
  bool refusesClear = false; // the card's file system fails
  final cutShort = <int>{}; // packets that arrive incomplete, once
  final missed = <int>{}; // packets that never arrive, once
  final skipped = <int>{}; // packets the pendant fails to send, once
  int? endsAfter; // packets it can read of the card, every time
  List<int> endAnswer = [100];
  bool surplusAfterEnd = false;
  bool noListAfterRead = false; // the first listing after each read stays empty
  bool _noList = false;
  bool stallsAfterAnswer = false; // the answer to READ is all that comes, before the write returns
  void Function(String point)? at;
  void Function(List<int> cleared)? onClear;
  void Function(List<int>)? _onBytes;
  int _reads = 0;
  int _sending = 0;

  bool get idle => _sending == 0;

  void drop() {
    if (!up) return;
    up = false;
    connectionEpoch++;
    _onBytes = null;
    card.addAll([for (var i = 0; i < recordsWhileAway; i++) card.length + i]);
    recordsWhileAway = 0;
  }

  @override
  Future<List<int>> getStorageList() async {
    final empty = !up || _noList;
    _noList = false;
    return empty ? [] : [card.length * 440, offset];
  }

  @override
  Future<BleAudioCodec> getAudioCodec() async => BleAudioCodec.opus;

  @override
  Future<StreamSubscription?> getBleStorageBytesListener({
    required void Function(List<int>) onStorageBytesReceived,
  }) async {
    _onBytes = onStorageBytesReceived;
    Timer(const Duration(milliseconds: 1), () => _deliverAll(late));
    return null;
  }

  @override
  Future<bool> writeToStorage(int numFile, int command, int from) async {
    if (!up) return false;
    if (command == 1) {
      at?.call('clear');
      if (!up) return false;
      // The write only sets a flag. The storage thread clears, and says 200 if it could.
      Timer(const Duration(milliseconds: 5), () {
        _onBytes?.call([0]);
        if (refusesClear) return;
        onClear?.call(card);
        card = [];
        offset = 0;
        at?.call('cleared');
        _onBytes?.call([200]);
      });
      return true;
    }
    if (command == 3) return true;
    if (stallsAfterAnswer) {
      _onBytes?.call([0]);
      return true;
    }
    _deliverAll(surplus);
    // The firmware waits before it sends, so the write returns first.
    _sending++;
    Timer(const Duration(milliseconds: 5), () => _send(++_reads, from ~/ 440).whenComplete(() => _sending--));
    return true;
  }

  void _deliverAll(List<int> packets) {
    for (final packet in packets) {
      _onBytes?.call(_packet(packet));
    }
    packets.clear();
  }

  Future<void> _send(int read, int first) async {
    var again = 0;
    final drop = dropAfter;
    for (var i = first; i < math.min(card.length, endsAfter ?? card.length) && read == _reads; i++) {
      if (i % 50 == 0) {
        await Future<void>.delayed(Duration.zero);
        if (i % 200 == 0) at?.call('packet');
      }
      if (!up) return;
      if (drop != null && i - first >= drop) return this.drop();
      offset = (i + 1) * 440;
      if (drop != null && i - first >= drop - inFlight || missed.remove(i)) continue;
      if (skipped.remove(i)) {
        again++; // The place moves on, what is left to send does not.
        continue;
      }
      _onBytes?.call(cutShort.remove(i) ? _packet(card[i]).sublist(0, 200) : _packet(card[i]));
    }
    if (read != _reads || !up) return;
    // Past the end nothing is read, and the buffer still holds the last packet.
    for (; again > 0; again--) {
      _onBytes?.call(_packet(card.last));
    }
    _noList = noListAfterRead;
    _onBytes?.call(endAnswer);
    if (surplusAfterEnd) _onBytes?.call(_packet(card.last));
  }

  // Each frame carries its packet number.
  static List<int> _packet(int i) {
    final value = List<int>.filled(440, 0);
    for (var f = 0; f < _framesPerPacket; f++) {
      value.setAll(f * 81, [80, i >> 8, i & 0xFF]);
    }
    return value;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// The phone's recording store. An app that is killed never gets another answer.
class _Phone implements LocalWalSync {
  _Phone([List<int>? saved]) : saved = saved ?? [];

  _Phone restarted() {
    dead = true;
    return _Phone([...saved]);
  }

  final List<int> saved; // packet numbers, once per frame
  final wals = <Wal>[];
  bool full = false, dead = false;
  void Function(String point)? at;

  Future<T> _answer<T>(T Function() reply) => dead ? Completer<T>().future : Future.value(reply());

  @override
  int get sessionGeneration => 1;

  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) => _answer(() {
        at?.call('admit');
        return !full;
      });

  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async {
    final bytes = await File((await Wal.getFilePath(wal.filePath))!).readAsBytes();
    await _answer(() => at?.call('save'));
    await _answer(() => wals.add(wal));
    for (var i = 0; i < bytes.length;) {
      final length = ByteData.sublistView(bytes, i, i + 4).getUint32(0, Endian.little);
      saved.add(bytes[i + 4] << 8 | bytes[i + 5]);
      i += 4 + length;
    }
  }

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) => _answer(() => wals.contains(wal));

  @override
  void releaseStorageAdmission(int bytes) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

/// The reader's stall timer: runs out as soon as the pendant has nothing more to
/// send, however slow this computer is.
class _StallTimer implements Timer {
  _StallTimer(_Pendant Function() pendant, void Function() onStall) {
    var quiet = 0;
    _poll = Timer.periodic(const Duration(milliseconds: 5), (_) {
      quiet = pendant().idle ? quiet + 1 : 0;
      if (quiet < 6) return;
      cancel();
      onStall();
    });
  }

  late final Timer _poll;

  @override
  void cancel() => _poll.cancel();

  @override
  bool get isActive => _poll.isActive;

  @override
  int get tick => 0;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late _Pendant pendant;
  late _Phone phone;
  final device = BtDevice(id: 'p1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.15');

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('sdcard_interrupted_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => dir.path,
    );
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    pendant = _Pendant(600); // 3000 frames
    phone = _Phone();
  });
  tearDown(() {
    DeviceFileLog.now = DateTime.now;
    dir.deleteSync(recursive: true);
  });

  SDCardWalSyncImpl launchApp() => SDCardWalSyncImpl(_Listener())
    ..testConnection = pendant
    ..setLocalSync(phone);

  Future<T> fastStall<T>(Future<T> Function() body) => runZoned(body,
      zoneSpecification: ZoneSpecification(
        createTimer: (self, parent, zone, duration, f) => duration.inSeconds >= 5
            ? Zone.root.run(() => _StallTimer(() => pendant, () => zone.runGuarded(f)))
            : parent.createTimer(zone, duration.inMilliseconds < 500 ? duration : duration ~/ 50, f),
        print: (self, parent, zone, line) {},
      ));

  Future<void> expectEverythingOnce() async {
    expect(phone.saved, [
      for (var i = 0; i < 600; i++)
        for (var f = 0; f < _framesPerPacket; f++) i
    ]);
    expect(pendant.card, isEmpty);
  }

  /// The pendant comes back, the app lists the card and syncs.
  Future<void> reconnectAndSync(SDCardWalSyncImpl sync) async {
    pendant
      ..up = true
      ..dropAfter = null;
    sync.setDevice(device);
    await sync.getMissingWals();
    await fastStall(sync.syncAll);
  }

  test('audio sent before a dropped link is kept, once', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant
      ..dropAfter = 300
      ..inFlight = 4;
    await fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));

    await reconnectAndSync(sync);
    await expectEverythingOnce();
  });

  test('a reconnect that lists the card before the old read gives up does not repeat audio', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.dropAfter = 300;
    final read = fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));
    while (pendant.up) {
      await Future<void>.delayed(const Duration(milliseconds: 5));
    }
    pendant
      ..up = true
      ..dropAfter = null;
    sync.setDevice(device);
    await sync.getMissingWals();
    await read;

    await sync.syncAll();
    await expectEverythingOnce();
  });

  test('an app killed in the middle of a transfer reads that audio again', () async {
    final killed = launchApp()..setDevice(device);
    await killed.getMissingWals();
    pendant.dropAfter = 300;
    unawaited(killed.syncAll().then((_) {}, onError: (_) {}));
    while (pendant.up) {
      await Future<void>.delayed(const Duration(milliseconds: 5));
    }
    expect(phone.saved, isEmpty);
    phone = phone.restarted();

    pendant
      ..up = true
      ..dropAfter = null;
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    await sync.syncAll();
    await expectEverythingOnce();
  });

  test('a phone with no room keeps the audio on the card', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.dropAfter = 300;
    phone.full = true;
    await fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));

    phone.full = false;
    await reconnectAndSync(sync);
    await expectEverythingOnce();
  });

  test('a recording made after the card was cleared starts at its own beginning', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    await sync.syncAll();
    phone.saved.clear();

    pendant.card = List.generate(600, (i) => i);
    sync.setDevice(device);
    await sync.getMissingWals();
    await sync.syncAll();
    await expectEverythingOnce();
  });

  test('a phone that never read this card does not trust what the card says it sent', () async {
    // Another phone lost the link after 300 packets and never came back.
    pendant.offset = 300 * 440;
    await reconnectAndSync(launchApp());
    await expectEverythingOnce();
  });

  test('another account on the same phone starts at the beginning too', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.dropAfter = 300;
    await fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));
    expect(phone.saved, hasLength(300 * _framesPerPacket));

    await SharedPreferencesUtil.rawPreferences!.setString('uid', 'someone else');
    phone.saved.clear();
    await reconnectAndSync(launchApp());
    await expectEverythingOnce();
  });

  test('a packet cut short is read again: the saved position stays before it', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant
      ..cutShort.add(100)
      ..dropAfter = 300;
    await fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));
    expect(phone.saved.toSet(), {for (var i = 0; i < 100; i++) i});

    await reconnectAndSync(sync);
    await expectEverythingOnce();
  });

  test('a card read past a packet cut short is read again, and only what follows that packet is saved again', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.cutShort.add(100);
    await expectLater(sync.syncAll(), throwsA(anything));
    expect(pendant.card, hasLength(600));
    expect(phone.saved, hasLength(599 * _framesPerPacket));

    sync.setDevice(device);
    await sync.getMissingWals();
    await sync.syncAll();
    expect(phone.saved.toSet(), {for (var i = 0; i < 600; i++) i});
    expect(phone.saved.where((packet) => packet < 100), hasLength(100 * _framesPerPacket));
    expect(pendant.card, isEmpty);
  });

  for (final firmware in ['3.0.15', '3.0.16']) {
    final device = BtDevice(id: 'p1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: firmware);

    Future<Object?> syncOnce(SDCardWalSyncImpl sync) async {
      sync.setDevice(device);
      await sync.getMissingWals();
      return fastStall(() => sync.syncAll().then<Object?>((_) => null, onError: (Object e) => e));
    }

    test('$firmware: a card that keeps failing is saved once, and read three times, then once a day', () async {
      pendant.endsAfter = 300;
      final sync = launchApp();
      for (var i = 0; i < 5; i++) {
        await syncOnce(sync);
      }
      expect(pendant._reads, 3);
      expect(await syncOnce(launchApp()), isNull, reason: 'also after the app started again');
      expect(pendant._reads, 3);
      DeviceFileLog.now = () => DateTime.now().add(const Duration(days: 1, minutes: 1));
      await syncOnce(sync);
      await syncOnce(sync);
      expect(pendant._reads, 4);
      expect(phone.saved, hasLength(300 * _framesPerPacket));
      expect(pendant.card, hasLength(600));

      expect(await sync.getMissingWals(), hasLength(1), reason: 'still there for the person');
      sync.prepareManualRetry();
      await syncOnce(sync);
      expect(pendant._reads, 5);

      SharedPreferencesUtil().uid = 'other';
      phone.saved.clear();
      await syncOnce(sync);
      expect(pendant._reads, 6);
      expect(phone.saved, hasLength(300 * _framesPerPacket));

      SharedPreferencesUtil().uid = 'owner';
      pendant
        ..endsAfter = null
        ..card.addAll([for (var i = 600; i < 800; i++) i]); // It recorded more, so it is not the same.
      phone.saved.clear();
      expect(await syncOnce(sync), isNull);
      expect(phone.saved.toSet(), {for (var i = 300; i < 800; i++) i});
      expect(pendant.card, isEmpty);
    });

    test('$firmware: a card that cannot be listed after a read is read three times, then once a day', () async {
      pendant.noListAfterRead = true;
      final sync = launchApp();
      for (var i = 0; i < 5; i++) {
        await syncOnce(sync);
      }
      expect(pendant._reads, 3);
      expect(pendant.card, hasLength(600));

      pendant.noListAfterRead = false;
      DeviceFileLog.now = () => DateTime.now().add(const Duration(days: 1, minutes: 1));
      expect(await syncOnce(sync), isNull);
      expect(pendant._reads, 4);
      await expectEverythingOnce();
    });

    test('$firmware: an answer that comes before the write returns does not leave the read waiting for good', () async {
      pendant.stallsAfterAnswer = true;
      final sync = launchApp()..setDevice(device);
      await sync.getMissingWals();
      final result = await fastStall(() => sync.syncAll().then<Object?>((_) => null, onError: (Object e) => e))
          .timeout(const Duration(seconds: 10), onTimeout: () => 'still waiting');
      expect(result, isA<TimeoutException>());
    });

    final notTheEnd = <String, void Function()>{
      'another answer than the end': () => pendant.endAnswer = [4],
      'a packet after the end': () => pendant.surplusAfterEnd = true,
    };
    for (final MapEntry(key: name, value: fault) in notTheEnd.entries) {
      test('$firmware: a card is not cleared after $name', () async {
        fault();
        expect(await syncOnce(launchApp()), isNotNull);
        expect(pendant.card, hasLength(600));
        expect(phone.saved, hasLength(3000));
      });
    }
  }

  test('a packet that never arrived is noticed and the card is read from its start', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.missed.add(100);
    await expectLater(sync.syncAll(), throwsA(anything));
    expect(pendant.card, hasLength(600));

    await reconnectAndSync(sync);
    expect(phone.saved.toSet(), {for (var i = 0; i < 600; i++) i});
    expect(pendant.card, isEmpty);
  });

  final hidden = <String, void Function()>{
    'more late packets of the read before than are missing': () => pendant.surplus.addAll([598, 599]),
    'one late packet of the read before': () => pendant.late.add(599),
  };
  for (final MapEntry(key: name, value: hide) in hidden.entries) {
    test('a missing packet is noticed despite $name', () async {
      final sync = launchApp()..setDevice(device);
      await sync.getMissingWals();
      hide();
      pendant.missed.add(100);
      await fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));
      expect(pendant.card, hasLength(600), reason: 'packet 100 is nowhere else');

      await reconnectAndSync(sync);
      expect(phone.saved.toSet(), {for (var i = 0; i < 600; i++) i});
      expect(pendant.card, isEmpty);
    });
  }

  test('a packet the pendant skipped is noticed although it repeats the last one instead', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.skipped.add(100);
    await fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));
    expect(pendant.card, hasLength(600), reason: 'packet 100 is nowhere else');

    sync.prepareManualRetry();
    await reconnectAndSync(sync);
    expect(phone.saved.toSet(), {for (var i = 0; i < 600; i++) i});
    expect(pendant.card, isEmpty);
  });

  test('a card cleared and filled again since is read from its start', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.dropAfter = 300;
    await fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));

    phone.saved.clear();
    pendant.card = List.generate(600, (i) => 1000 + i);
    await expectLater(reconnectAndSync(sync), throwsA(anything));
    while (!pendant.idle) {
      await Future<void>.delayed(const Duration(milliseconds: 5));
    }
    await reconnectAndSync(sync);
    expect(phone.saved.toSet(), {for (var i = 0; i < 600; i++) 1000 + i});
    expect(pendant.card, isEmpty);
  });

  test('the last seconds of a card stay on offer after a read broke off, also when it never grows', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.dropAfter = 550; // 2.5 seconds left
    await fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));

    phone = phone.restarted();
    final next = launchApp();
    await reconnectAndSync(next);
    await expectEverythingOnce();
  });

  test('a new recording under ten seconds is not offered', () async {
    pendant = _Pendant(150);
    final sync = launchApp()..setDevice(device);
    expect(await sync.getMissingWals(), isEmpty);
  });

  test('a card that is not the one just read is not cleared', () async {
    for (final packets in [300, 600, 700]) {
      pendant = _Pendant(600);
      phone = _Phone();
      final sync = launchApp()..setDevice(device);
      await sync.getMissingWals();
      phone.at = (point) {
        if (point != 'save') return;
        // Another phone empties the pendant, which then records something else.
        pendant
          ..drop()
          ..card = List.generate(packets, (i) => 1000 + i)
          ..offset = 0
          ..up = true;
      };
      await expectLater(sync.syncAll(), throwsA(anything));
      expect(pendant.card, hasLength(packets));
      phone.at = null;
      SharedPreferences.setMockInitialValues({'uid': 'owner $packets'});
      await SharedPreferencesUtil.init();
    }
  });

  test('a card the pendant could not clear is not called done, and is not saved twice', () async {
    pendant.refusesClear = true;
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    await fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));
    expect(pendant.card, hasLength(600));

    pendant.refusesClear = false;
    await reconnectAndSync(sync);
    await expectEverythingOnce();
  });

  test('a card another phone emptied is read from its start, also when the known packet is there again', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.dropAfter = 300;
    await fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));

    phone.saved.clear();
    pendant
      ..card = List.generate(600, (i) => i == 299 ? i : 1000 + i)
      ..offset = 0;
    await reconnectAndSync(sync);
    expect(phone.saved.toSet(), {for (var i = 0; i < 600; i++) i == 299 ? i : 1000 + i});
    expect(pendant.card, isEmpty);
  });

  // Every point of a sync, with everything that can go wrong at it.
  late SDCardWalSyncImpl app;
  final faults = <String, void Function()>{
    'the link drops': () => (pendant..recordsWhileAway = 100).drop(),
    'the app is killed': () {
      pendant.drop();
      phone = phone.restarted();
      app = launchApp();
    },
    'the disk is full': () => phone.full = true,
    'a packet never arrives': () => pendant.missed.add(pendant.offset ~/ 440),
    'the pendant skips a packet': () => pendant.skipped.add(pendant.offset ~/ 440),
    'a packet is cut short': () => pendant.cutShort.add(pendant.offset ~/ 440),
    'the user cancels': () => app.cancelSync(),
    'the card cannot be cleared': () => pendant.refusesClear = true,
  };

  Future<int> walk(Map<int, void Function()> events) async {
    if (dir.existsSync()) dir.deleteSync(recursive: true);
    dir.createSync();
    phone = _Phone();
    // Long enough for more than one chunk.
    pendant = _Pendant(2000);
    final lost = <int>{};
    pendant.onClear = (card) => lost.addAll(card.toSet().difference(phone.saved.toSet()));
    app = launchApp()..setDevice(device);
    await app.getMissingWals();
    var points = 0;
    void at(String _) => events[points++]?.call();
    pendant.at = at;
    phone.at = at;
    final first = app;
    var done = false;
    unawaited(first.syncAll().then((_) => done = true, onError: (_) => done = true));
    while (!done && identical(first, app)) {
      await Future<void>.delayed(const Duration(milliseconds: 5));
    }
    pendant
      ..at = null
      ..refusesClear = false;
    phone
      ..at = null
      ..full = false;
    final recorded = {...pendant.card, for (var i = 0; i < 2000; i++) i};
    final errors = <Object>[];
    for (var round = 0; round < 6 && pendant.card.isNotEmpty; round++) {
      try {
        await reconnectAndSync(app);
      } catch (e) {
        errors.add(e);
      }
      app.prepareManualRetry();
      // A new recording is offered from ten seconds on.
      if (pendant.card.isNotEmpty && pendant.card.length < 200) {
        pendant
          ..recordsWhileAway = 200
          ..drop();
        recorded.addAll(pendant.card);
      }
    }
    expect(lost, isEmpty, reason: 'cleared before the phone had it');
    expect(recorded.difference({...phone.saved, ...pendant.card}), isEmpty,
        reason: 'neither on the phone nor the card');
    expect(pendant.card, isEmpty, reason: 'never finished: $errors');
    return points;
  }

  for (final MapEntry(key: name, value: fault) in faults.entries) {
    test('no recording is lost when $name, at any point of a sync', () async {
      await fastStall(() async {
        final points = await walk({});
        expect(points, greaterThan(12));
        for (var point = 0; point < points; point++) {
          try {
            await walk({point: fault});
          } catch (e) {
            fail('at point $point: $e');
          }
        }
      });
    }, timeout: const Timeout(Duration(minutes: 3)));
  }

  test('no recording is lost when several things go wrong in one sync', () async {
    await fastStall(() async {
      for (var seed = 0; seed < 40; seed++) {
        final random = math.Random(seed);
        final all = faults.values.toList();
        try {
          await walk({for (var i = 0; i < 3; i++) random.nextInt(16): all[random.nextInt(all.length)]});
        } catch (e) {
          fail('with seed $seed: $e');
        }
      }
    });
  }, timeout: const Timeout(Duration(minutes: 3)));
}
