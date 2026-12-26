import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/limitless_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/wals/flash_page_wal_sync.dart';
import 'package:omi/services/wals/limitless_page_check.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

import 'limitless_golden_test.dart' as wire;

/// A Pendant that keeps its pages until they are confirmed and serves them from the oldest one on.
class _Pendant extends wire.FakeDeviceTransport {
  _Pendant(this.oldest, this.newest) {
    onWrite = _receive;
  }

  int oldest;
  final int newest;
  final unreadable = <int>{};
  final logPages = <int>{};

  /// How many more times a page loses one of its packets on the way.
  final loseNext = <int, int>{};

  /// The link is lost once this page was asked for again this often.
  int? loseLinkAtRequest;
  bool linked = true;
  bool loseConfirmation = false;
  int requests = 0;
  final served = <int, int>{};
  final confirmed = <int>[];
  void Function(int)? onConfirm;
  Timer? _serving;
  int _message = 1000;

  static final int _start = DateTime.now().millisecondsSinceEpoch - 3600000;

  static List<int> frame(int page) => [0xb8, 0x80 | (page >> 6), 0x80 | (page & 63), ...List.filled(37, 0x91)];

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    if (!linked) throw StateError('link lost');
    await super.writeCharacteristic(serviceUuid, characteristicUuid, data);
  }

  void _receive(List<int> data) {
    final command = wire.decodeWrapperCommand(data);
    final body = command['messageBytes'] as List<int>? ?? const [];
    switch (command['messageNumber']) {
      case 7:
        final upTo = wire.decodeVarint(body, 1)[0] as int;
        onConfirm?.call(upTo);
        confirmed.add(upTo);
        if (!loseConfirmation) oldest = max(oldest, upTo + 1);
        loseConfirmation = false;
      case 8:
        _serving?.cancel();
        if (body[1] == 1) _serve();
      case 21:
        final status = [
          ...wire.intField(1, oldest),
          ...wire.intField(2, newest),
          ...wire.intField(3, 7),
          ...wire.intField(4, 90000),
          ...wire.intField(5, 95232),
        ];
        final packet = wire.bleWrapper(_message++, 0, 1, [...wire.intField(1, 85), ...wire.bytesField(5, status)]);
        scheduleMicrotask(() => _answer(packet));
    }
  }

  void _answer(List<int> packet) {
    if (linked) emit(limitlessRxCharUuid, packet);
  }

  void _serve() {
    requests++;
    if (requests == loseLinkAtRequest) linked = false;
    var page = oldest;
    _serving = Timer.periodic(const Duration(milliseconds: 1), (timer) {
      if (page > newest || !linked) return timer.cancel();
      for (var i = 0; i < 8 && page <= newest; i++) {
        _send(page++);
      }
    });
  }

  void _send(int page) {
    served.update(page, (n) => n + 1, ifAbsent: () => 1);
    final sound = unreadable.contains(page) ? List.filled(80, 0x11) : wire.bytesField(1, frame(page));
    final content = logPages.contains(page)
        ? wire.bytesField(3, wire.bytesField(10, List.filled(60, 0x41)))
        : wire.audioWrapper(sound);
    final message = wire.pendantMessage(
      wire.storageBufferBytes(
        session: 7,
        seq: page + 5,
        index: page,
        page: wire.flashPageBytes(_start + page * 1400, [content]),
      ),
    );
    final id = _message++;
    final lose = loseNext[page] ?? 0;
    if (lose > 0) loseNext[page] = lose - 1;
    emit(limitlessRxCharUuid, wire.bleWrapper(id, 0, 2, message.sublist(0, 20)));
    if (lose <= 0) emit(limitlessRxCharUuid, wire.bleWrapper(id, 1, 2, message.sublist(20)));
  }
}

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _LocalSync implements LocalWalSync {
  final added = <Wal>[];

  @override
  int get sessionGeneration => 1;

  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async {
    wal.ownerUid ??= SharedPreferencesUtil().uid;
    added.add(wal);
  }

  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async => true;

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => added.contains(wal);

  @override
  void releaseStorageAdmission(int bytes) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory folder;
  late _Pendant pendant;
  late _LocalSync local;
  late FlashPageWalSyncImpl sync;
  const pathProvider = MethodChannel('plugins.flutter.io/path_provider');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  setUp(() async {
    folder = await Directory.systemTemp.createTemp('limitless_damaged_pages_');
    messenger.setMockMethodCallHandler(pathProvider, (_) async => folder.path);
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
  });

  tearDown(() async {
    await sync.stop();
    messenger.setMockMethodCallHandler(pathProvider, null);
    if (folder.existsSync()) folder.deleteSync(recursive: true);
  });

  Future<Wal> connect({int oldest = 100, int newest = 140}) async {
    final device = BtDevice(name: 'Pendant', id: 'limitless-1', type: DeviceType.limitless, rssi: -50);
    pendant = _Pendant(oldest, newest);
    final connection = LimitlessDeviceConnection(
      device,
      pendant,
      streamHealthWindow: const Duration(minutes: 1),
      setupSettleDelay: const Duration(milliseconds: 5),
      storageStatusTimeout: const Duration(milliseconds: 50),
    );
    await connection.connect();
    addTearDown(connection.disconnect);
    final wal = Wal(
      timerStart: 1700000000,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.flashPage,
      device: device.id,
      fileNum: 7,
      storageOffset: oldest,
      storageTotalBytes: newest,
    );
    local = _LocalSync();
    sync = FlashPageWalSyncImpl(_Listener(), pollInterval: const Duration(milliseconds: 10))
      ..testDevice = device
      ..testConnection = connection
      ..testWals = [wal];
    sync.setLocalSync(local);
    return wal;
  }

  /// The pages whose sound is on the phone, once for every copy of it.
  Future<String> savedPages() async {
    final pages = <int>[];
    for (final wal in local.added) {
      final bytes = await File((await Wal.getFilePath(wal.filePath))!).readAsBytes();
      for (var i = 0; i + 40 <= bytes.length; i++) {
        if (bytes[i] != 0xb8 || bytes[i + 3] != 0x91) continue;
        pages.add((bytes[i + 1] & 63) << 6 | bytes[i + 2] & 63);
        i += 39;
      }
    }
    return (pages..sort()).join(' ');
  }

  List<File> rawPages() => Directory('${folder.path}/limitless_damaged_pages').existsSync()
      ? Directory('${folder.path}/limitless_damaged_pages').listSync(recursive: true).whereType<File>().toList()
      : [];

  List<int> range(int first, int last) => [for (var i = first; i <= last; i++) i];

  String without(Set<int> gone, [int first = 100, int last = 140]) =>
      range(first, last).where((page) => !gone.contains(page)).join(' ');

  test('a clean sync asks once and confirms the last page', () async {
    final wal = await connect();
    pendant.logPages.addAll([105, 106]);
    await sync.syncWal(wal: wal);
    expect(pendant.requests, 1);
    expect(pendant.confirmed.last, 140);
    expect(await savedPages(), without({105, 106}));
    expect(rawPages(), isEmpty);
  });

  test('a page that loses a packet once is asked for again and saved, each page once', () async {
    final wal = await connect();
    pendant.loseNext[120] = 1;
    await sync.syncWal(wal: wal);
    expect(wal.status, WalStatus.synced);
    expect(pendant.requests, 2);
    expect(pendant.confirmed.first, 119, reason: 'the first confirmation stops before the damaged page');
    expect(pendant.confirmed.last, 140);
    expect(await savedPages(), without({}));
    expect(rawPages(), isEmpty);
  });

  test('pages served again because a confirmation got lost are not saved twice', () async {
    final wal = await connect();
    pendant
      ..loseNext[120] = 1
      ..loseConfirmation = true;
    await sync.syncWal(wal: wal);
    expect(pendant.served[110], 2);
    expect(await savedPages(), without({}));
  });

  test('a page that is always unreadable is kept as raw bytes before it is confirmed', () async {
    final wal = await connect();
    pendant.unreadable.add(120);
    pendant.onConfirm = (upTo) {
      if (upTo >= 120) expect(rawPages(), hasLength(1));
    };
    await sync.syncWal(wal: wal);
    expect(wal.status, WalStatus.synced);
    expect(pendant.served[120], LimitlessPageCheck.askAgainLimit + 1);
    expect(pendant.confirmed.last, 140);
    expect(await savedPages(), without({120}));
    expect(rawPages().single.path, endsWith('7_120.page'));
    expect(utf8.decode(rawPages().single.readAsBytesSync(), allowMalformed: true), contains('\u0011' * 80));

    await DamagedPages.purge('someone-else');
    expect(rawPages(), hasLength(1));
    await DamagedPages.purge('owner');
    expect(rawPages(), isEmpty);
  });

  test('a page that never arrives does not stop the sync', () async {
    final wal = await connect();
    pendant.loseNext[120] = 1000;
    await sync.syncWal(wal: wal);
    expect(wal.status, WalStatus.synced);
    expect(pendant.requests, LimitlessPageCheck.askAgainLimit + 1);
    expect(await savedPages(), without({120}));
  });

  test('damaged first and last pages end the sync too', () async {
    final wal = await connect();
    pendant.unreadable.addAll([100, 140]);
    await sync.syncWal(wal: wal);
    expect(pendant.confirmed.last, 140);
    expect(await savedPages(), without({100, 140}));
    expect(rawPages(), hasLength(2));
  });

  test('a damaged last page is confirmed although no sound comes with it', () async {
    final wal = await connect();
    pendant.unreadable.add(140);
    await sync.syncWal(wal: wal);
    expect(pendant.confirmed.last, 140);
    expect(await savedPages(), without({140}));
  });

  test('many damaged pages in a row share the requests', () async {
    final wal = await connect();
    pendant.unreadable.addAll(range(105, 134));
    await sync.syncWal(wal: wal);
    expect(rawPages(), hasLength(30));
    expect(pendant.requests, lessThan(20), reason: 'three requests for each page would be 90');
    expect(await savedPages(), without({...range(105, 134)}));
  });

  test('a link lost while asking again confirms nothing damaged, and the limit still holds afterwards', () async {
    final wal = await connect();
    pendant
      ..unreadable.add(120)
      ..loseLinkAtRequest = 3;
    await expectLater(sync.syncWal(wal: wal), throwsException);
    expect(pendant.confirmed.last, 119);
    expect(rawPages(), isEmpty);
    expect(wal.status, WalStatus.miss);

    pendant.linked = true;
    await sync.syncWal(wal: wal);
    expect(wal.status, WalStatus.synced);
    expect(pendant.served[120], LimitlessPageCheck.askAgainLimit + 1);
    expect(await savedPages(), without({120}));
    expect(rawPages(), hasLength(1));
  });

  test('raw bytes that cannot be saved leave the page on the Pendant', () async {
    final wal = await connect();
    pendant.unreadable.add(120);
    File('${folder.path}/limitless_damaged_pages').writeAsStringSync('in the way');
    await expectLater(sync.syncWal(wal: wal), throwsException);
    expect(pendant.oldest, 120);
  });

  test('pages of the earlier request that arrive late are not taken for the answer', () {
    Map<String, dynamic> page(int index) => {'index': index, 'opus_frames': <List<int>>[]};
    final check = LimitlessPageCheck()..begin('limitless-1', 1);
    expect(check.take([page(1), page(3)])!.askAgain, isTrue);
    expect(check.take([page(4), page(5)]), isNull);
    final answer = check.take([page(6), page(2), page(3)])!;
    expect(answer.askAgain, isFalse);
    expect(answer.pages.map((p) => p['index']), [2, 3]);

    // Also in a later round, when the earlier one had come further.
    final later = LimitlessPageCheck()..begin('limitless-1', 1);
    final unreadable = {
      ...page(2),
      'unreadable': <int>[1]
    };
    expect(later.take([page(1), unreadable, for (var i = 3; i < 10; i++) page(i)])!.askAgain, isTrue);
    expect(later.take([unreadable, page(3)])!.askAgain, isTrue);
    expect(later.take([page(4), page(5)]), isNull);
    expect(later.take([page(2), page(3)])!.pages.map((p) => p['index']), [2, 3]);
  });
}
