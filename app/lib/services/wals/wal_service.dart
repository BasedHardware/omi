import 'dart:async';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/telemetry/sync_backlog_fleet.dart';
import 'package:omi/services/telemetry/chunk_diagnostics.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';

import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_syncs.dart';

class WalService implements IWalService, IWalSyncListener {
  final Map<Object, IWalServiceListener> _subscriptions = {};
  WalServiceStatus _status = WalServiceStatus.init;
  WalServiceStatus get status => _status;

  late WalSyncs _syncs;
  WalSyncs get syncs => _syncs;
  SyncBacklogFleet? _fleet;

  WalService({
    DeviceConnection? Function(String)? fleetConnection,
    SyncUploadGate? phoneUploadGate,
    DateTime Function()? phoneNow,
    Timer Function(Duration, void Function(Timer))? phonePeriodic,
    Timer Function(Duration, void Function())? phoneOnce,
    Future<SyncJobFetch> Function(String jobId)? phoneJobStatusFetcher,
    WalCoverageTelemetryEmitter? phoneCoverageTelemetry,
    Future<int?> Function()? phoneFreeDiskBytes,
    Future<void> Function(List<Wal>)? phonePersistWals,
  }) {
    _syncs = WalSyncs(
      this,
      phoneUploadGate: phoneUploadGate,
      phoneNow: phoneNow,
      phonePeriodic: phonePeriodic,
      phoneOnce: phoneOnce,
      phoneJobStatusFetcher: phoneJobStatusFetcher,
      phoneCoverageTelemetry: phoneCoverageTelemetry,
      phoneFreeDiskBytes: phoneFreeDiskBytes,
      phonePersistWals: phonePersistWals,
    );
    if (fleetConnection != null) _fleet = SyncBacklogFleet(_syncs, fleetConnection);
  }

  @override
  void subscribe(IWalServiceListener subscription, Object context) {
    _subscriptions.remove(context.hashCode);
    _subscriptions.putIfAbsent(context.hashCode, () => subscription);

    subscription.onStatusChanged(_status);
  }

  @override
  void unsubscribe(Object context) {
    _subscriptions.remove(context.hashCode);
  }

  @override
  void start() {
    _syncs.start();
    _fleet?.start();
    if (_fleet != null) ChunkDiagnostics.instance.start(_syncs.phone);
    _status = WalServiceStatus.ready;
  }

  @override
  Future stop() async {
    if (_fleet != null) ChunkDiagnostics.instance.stop();
    _fleet?.stop();
    await _syncs.stop();

    _status = WalServiceStatus.stop;
    _onStatusChanged(_status);
    _subscriptions.clear();
  }

  void _onStatusChanged(WalServiceStatus status) {
    for (var s in _subscriptions.values) {
      s.onStatusChanged(status);
    }
  }

  @override
  WalSyncs getSyncs() {
    return _syncs;
  }

  @override
  void onWalUpdated() {
    _fleet?.onWalUpdated();
    for (var s in _subscriptions.values) {
      s.onWalUpdated();
    }
  }

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {
    for (var s in _subscriptions.values) {
      s.onWalSynced(wal, conversation: conversation);
    }
  }
}
