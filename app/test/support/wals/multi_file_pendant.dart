import 'dart:async';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

class Recording {
  Recording(this.start, this.packets, this.sample);

  /// The recording start in the file name; 0 for a file without a clock.
  final int start;
  final int packets, sample;
  int get size => packets * 440;

  /// The file as `write_to_storage` in transport.c packs it: 440-byte blocks of whole
  /// frames, each after its length. The length of the frame that did not fit follows
  /// the last one, and what the buffer held before stays behind it.
  late final Uint8List bytes = () {
    const maxWriteSize = 440;
    final file = BytesBuilder(), block = Uint8List(maxWriteSize);
    // Numbered, so that no two blocks are alike.
    final frame = Uint8List.fromList([0xb8, 0, 0, ...List.filled(36, sample)]);
    final packetSize = frame.length + 1;
    var number = 0;
    var offset = 0;
    while (file.length < size) {
      block[offset] = frame.length;
      if (offset + packetSize > maxWriteSize - 1) {
        file.add([...block]);
        block[0] = frame.length;
        offset = 0;
      }
      ByteData.sublistView(frame).setUint16(1, number++);
      block.setAll(offset + 1, frame);
      offset += packetSize;
      if (offset == maxWriteSize - 1) {
        file.add([...block]);
        offset = 0;
      }
    }
    return file.takeBytes();
  }();
}

/// The storage thread of firmware 3.0.17-3.0.19 (lib/core/storage.c at those
/// tags). READ and STOP are taken at once; LIST and DELETE wait for the thread,
/// which looks for a LIST first and a DELETE second. Numbers name an entry of a
/// list refreshed only by LIST and by a DELETE that worked. A file read to its
/// end is deleted by the pendant itself, unless it is still recording to it;
/// that leaves the list alone and is followed by the end byte 100. Deleting a
/// file that is already gone works.
class MultiFilePendant {
  MultiFilePendant(this.files, {this.recording, this.chunk = 440});

  /// Audio bytes in one packet: `get_ble_chunk_size` in storage.c takes the smaller of
  /// 440 and what the link carries (MTU - 7), so 440 needs an MTU of 447.
  int chunk;

  List<Recording> files;

  /// The file it records to while no phone is connected.
  final Recording? recording;

  /// Files one LIST answer holds: 50, or fewer on a link with small packets.
  int listLimit = 50;

  Duration ownDeleteTime = Duration.zero;
  Duration deleteTime = Duration.zero;
  bool loseNextDeleteReply = false;

  /// Runs at each point where something can go wrong.
  void Function(String point)? at;

  /// What arrives for a packet that was sent.
  List<List<int>> Function(List<int> packet)? onAir;

  /// The end byte after a file never comes.
  bool losesEnd = false;

  int lists = 0;
  final reads = <Recording>[];
  final deletes = <Recording>[];
  void Function(Recording file)? onPhoneDelete;

  PendantLink? link;
  List<Recording> _list = [];
  bool _listWanted = false, _stop = false, _awake = false;
  int _deleteWanted = -1;
  Recording? _reading;
  PendantLink? _readBy;
  int _next = 0;

  PendantLink connect() => link = PendantLink(this);

  void restart() {
    _list = [];
    _listWanted = _stop = false;
    _deleteWanted = -1;
    _reading = null;
    link?.drop();
  }

  void _notify(List<int> value) => link?._deliver(value);

  /// Something that arrives without a command.
  void send(List<int> value) => _notify(value);

  void command(List<int> data) {
    switch (data[0]) {
      case 0x10:
        _listWanted = true;
      case 0x11:
        if (_list.isEmpty) _list = [...files];
        if (data[1] >= _list.length) return _notify([5]);
        _reading = _list[data[1]];
        reads.add(_reading!);
        _readBy = link;
        _next = ByteData.sublistView(Uint8List.fromList(data), 2).getUint32(0);
        _notify([0]);
      case 0x12:
        if (_list.isNotEmpty && data[1] >= _list.length) return _notify([5]);
        _deleteWanted = data[1];
      case 0x03:
        // After the last packet it is too late: the pendant goes on to delete the file.
        if (_next < (_reading?.size ?? 0)) _reading = null;
        _stop = true;
        _notify([0]);
      default:
        return _notify([6]);
    }
    if (_awake) return;
    _awake = true;
    unawaited(Future(_thread));
  }

  Future<void> _thread() async {
    while (_listWanted || _deleteWanted >= 0 || _stop || _reading != null) {
      if (_listWanted) {
        _listWanted = false;
        lists++;
        _list = [...files];
        at?.call('list');
        final shown = _list.take(listLimit).toList();
        final reply = ByteData(1 + 8 * shown.length)..setUint8(0, shown.length);
        for (final (i, file) in shown.indexed) {
          reply
            ..setUint32(1 + 8 * i, file.start)
            ..setUint32(5 + 8 * i, file.size);
        }
        _notify(reply.buffer.asUint8List());
      }
      if (_deleteWanted >= 0) {
        final index = _deleteWanted;
        _deleteWanted = -1;
        if (_list.isEmpty) _list = [...files];
        if (index >= _list.length) {
          _notify([5]);
        } else {
          final target = _list[index];
          at?.call('before delete');
          await Future<void>.delayed(deleteTime);
          deletes.add(target);
          onPhoneDelete?.call(target);
          files = [
            for (final file in files)
              if (!identical(file, target)) file
          ];
          _list = [...files];
          at?.call('after delete');
          if (!loseNextDeleteReply) _notify([0]);
          loseNextDeleteReply = false;
        }
      }
      _stop = false;
      final reading = _reading;
      if (reading != null) await _send(reading);
    }
    _awake = false;
  }

  Future<void> _send(Recording file) async {
    final start = ByteData(4)..setUint32(0, file.start);
    while (_next < file.size) {
      final last = file.size - _next <= chunk;
      if (_next ~/ 440 % 50 == 0 && _next % 440 < chunk || last) {
        at?.call('packet');
        await Future<void>.delayed(Duration.zero);
      }
      if (_stop || !identical(_reading, file)) return;
      // The link of an app that was killed is gone, even if the next app is here.
      if (link?.up != true || !identical(link, _readBy)) {
        _reading = null;
        return;
      }
      final end = math.min(_next + chunk, file.size);
      final packet = [...start.buffer.asUint8List(), ...file.bytes.sublist(_next, end)];
      (onAir?.call(packet) ?? [packet]).forEach(_notify);
      _next = end;
    }
    // The last packet arrives. An app that dies before that loses it, whatever it does.
    await Future<void>.delayed(Duration.zero);
    at?.call('sent');
    // A READ taken since the last packet has renamed the file the thread deletes.
    final deleted = _reading;
    if (deleted == null) return;
    await Future<void>.delayed(ownDeleteTime);
    if (!identical(deleted, recording)) {
      files = [
        for (final other in files)
          if (!identical(other, deleted)) other
      ];
      at?.call('own delete');
    }
    if (!losesEnd) _notify([100]);
    at?.call('end');
    _reading = null;
  }
}

/// One phone's connection to the pendant. [die] is the app being killed: nothing
/// it was waiting for ever answers.
class PendantLink extends DeviceTransport {
  PendantLink(this._pendant);

  final MultiFilePendant _pendant;
  final _data = StreamController<List<int>>.broadcast();
  final _state = StreamController<DeviceTransportState>.broadcast();
  bool up = true, dead = false;

  void _deliver(List<int> value) {
    if (up && !dead) _data.add(value);
  }

  /// A link that goes down and comes back, as a pendant out of reach does.
  void drop() {
    if (dead || !up) return;
    up = false;
    _state.add(DeviceTransportState.disconnected);
    Timer(const Duration(milliseconds: 500), () {
      if (dead) return;
      up = true;
      _state.add(DeviceTransportState.connected);
    });
  }

  void die() {
    dead = true;
    up = false;
  }

  Future<T> _answer<T>(T Function() reply) {
    if (dead) return Completer<T>().future;
    if (!up) throw StateError('link is down');
    return Future.value(reply());
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) => _answer(() {
        if (characteristicUuid == storageDataStreamCharacteristicUuid) _pendant.command(data);
      });

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) => _answer(() {
        if (characteristicUuid == audioCodecCharacteristicUuid) return [21];
        if (characteristicUuid == firmwareRevisionCharacteristicUuid) return '3.0.19'.codeUnits;
        if (characteristicUuid != storageReadControlCharacteristicUuid) return const [];
        final status = ByteData(16)
          ..setUint32(0, _pendant.files.fold(0, (total, file) => total + file.size), Endian.little)
          ..setUint32(4, _pendant.files.length, Endian.little);
        return status.buffer.asUint8List();
      });

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) => _data.stream;
  @override
  String get deviceId => 'pendant-1';
  @override
  Stream<DeviceTransportState> get connectionStateStream => _state.stream;
  @override
  Future<void> connect() async {}
  @override
  Future<void> disconnect() async {}
  @override
  Future<bool> isConnected() async => up || dead;
  @override
  Future<bool> ping() async => true;
  @override
  Future<void> dispose() async => _data.close();
}

/// The phone's recording store. [saved] and the files are what survives an app
/// that is killed; [restarted] opens them again.
class PhoneStore implements LocalWalSync, IWalSyncListener {
  PhoneStore([List<Wal>? saved]) : saved = saved ?? [];

  PhoneStore restarted() {
    _dead = true;
    return PhoneStore([...saved]);
  }

  final List<Wal> saved;
  bool diskFull = false, _dead = false;
  void Function(String point)? at;
  int generation = 1;

  Future<T> _answer<T>(T Function() reply) => _dead ? Completer<T>().future : Future.value(reply());

  @override
  int get sessionGeneration => generation;
  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) => _answer(() {
        if (admittedGeneration != generation) throw StateError('signed out');
        at?.call('save');
        saved.add(wal..ownerUid ??= 'owner');
      });
  @override
  Future<List<Wal>> getAllWals() => _answer(() => saved);
  @override
  Future<void Function()?> reserveStorageSpool(int bytes, {required int admittedGeneration}) =>
      _answer(() => diskFull ? null : () {});
  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) => _answer(() {
        at?.call('admit');
        return !diskFull;
      });
  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) => _answer(() => saved.contains(wal));
  @override
  void releaseStorageAdmission(int bytes) {}
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);

  /// Saved audio as recording start -> frames per sample byte.
  Future<Map<int, Map<int, int>>> audio(Iterable<Recording> recorded) async {
    final result = <int, Map<int, int>>{};
    for (final wal in [...saved]) {
      final start = recorded.map((r) => r.start).where((s) => s <= wal.timerStart).reduce(math.max);
      final frames = result.putIfAbsent(start, () => {});
      final bytes = await File((await Wal.getFilePath(wal.filePath))!).readAsBytes();
      for (var i = 0; i + 39 <= bytes.length;) {
        if (bytes[i] == 0xb8 && bytes.sublist(i + 3, i + 39).every((b) => b == bytes[i + 3])) {
          frames.update(bytes[i + 3], (n) => n + 1, ifAbsent: () => 1);
          i += 39;
        } else {
          i++;
        }
      }
    }
    return result;
  }

  /// The numbers of all saved frames, or of those from one file.
  Future<Set<int>> numbers([Recording? file]) async {
    final found = <int>{};
    for (final wal in file == null ? [...saved] : _of(file).toList()) {
      final bytes = await File((await Wal.getFilePath(wal.filePath))!).readAsBytes();
      for (var i = 0; i + 43 <= bytes.length; i += 43) {
        found.add(ByteData.sublistView(bytes).getUint16(i + 5)); // After the frame's length and first byte.
      }
    }
    return found;
  }

  Iterable<Wal> _of(Recording file) =>
      saved.where((wal) => wal.timerStart >= file.start && wal.timerStart < file.start + file.packets * 10 ~/ 50 + 1);

  int framesOf(Recording file) => _of(file).fold(0, (total, wal) => total + wal.totalFrames);
}
