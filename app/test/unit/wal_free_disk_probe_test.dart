// Free-space probes behind WAL storage admission: concurrent callers share one
// volume query, and nothing outlives it (a later caller always asks again).
import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/free_disk_space.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('iOS returns exact bytes and only falls back for a missing channel', () async {
    const native = MethodChannel('com.omi/disk_space');
    const plugin = MethodChannel('disk_space_2');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final path = Directory.systemTemp.path;
    var calls = 0;
    messenger.setMockMethodCallHandler(plugin, (call) async {
      calls++;
      return 1.5;
    });
    addTearDown(() {
      messenger.setMockMethodCallHandler(native, null);
      messenger.setMockMethodCallHandler(plugin, null);
    });
    messenger.setMockMethodCallHandler(native, (call) async {
      expect(call.method, 'getFreeDiskSpaceForPath');
      expect(call.arguments, {'path': path});
      return 5000000001;
    });
    expect(await freeDiskBytesForPath(path, isIOS: true), 5000000001);
    messenger.setMockMethodCallHandler(native, (_) async => null);
    expect(await freeDiskBytesForPath(path, isIOS: true), isNull);
    expect(calls, 0);
    messenger.setMockMethodCallHandler(native, null);
    expect(await freeDiskBytesForPath(path, isIOS: true), 1572864);
    expect(await freeDiskBytesForPath(path, isIOS: false), 1572864);
    expect(calls, 2);
  });

  test('concurrent probes share one query; each later probe queries again', () async {
    var queries = 0;
    var free = 900 << 20;
    var answer = Completer<int?>();
    final sync = LocalWalSyncImpl(_Listener(), freeDiskBytes: () {
      queries++;
      return answer.future;
    });

    final burst = [for (var i = 0; i < 10; i++) sync.freeDiskBytesForTesting()];
    answer.complete(free);
    expect(await Future.wait(burst), everyElement(900 << 20));
    expect(queries, 1);

    // Capacity falls between probes: the next caller never sees the earlier answer.
    free = 400 << 20;
    answer = Completer<int?>()..complete(free);
    expect(await sync.freeDiskBytesForTesting(), 400 << 20);
    answer = Completer<int?>()..complete(null);
    expect(await sync.freeDiskBytesForTesting(), isNull, reason: 'unknown space is reported as unknown');
    expect(queries, 3);
    expect(sync.freeDiskProbesForTesting, 3);
  });
}
