import 'dart:async';
import 'dart:isolate';

import 'package:flutter/foundation.dart';

/// What a long-lived worker's port receives once the isolate that spawned it
/// has exited. A plain string, as exit-listener responses must be.
const parentExitedMessage = 'omi.isolate.parentExited';

/// Sends [parentExitedMessage] to [port] when [parent] exits.
///
/// Destroying a FlutterEngine shuts down only its root isolate. A worker it
/// spawned stays alive and keeps the whole isolate group's heap, so each
/// engine teardown leaked the group, and the process-wide Dart heap filled
/// until a new engine aborted while loading its snapshot (Crashlytics
/// 85c581ed, pages.cc:1534 "Out of memory"). A worker that stops on this
/// message lets the group go.
///
/// A parent that exited before the listener was added never sends it, so the
/// parent is pinged too. Timers count time the OS kept the process frozen, so
/// a missed answer after [timeout] is checked with one more ping, and only no
/// answer within [confirm] counts as exited.
///
/// Returns the callback a worker that stops on its own calls: until then the
/// pending ping keeps the worker's isolate alive.
void Function() sendWhenParentExits(Isolate parent, SendPort port,
    {@visibleForTesting Duration timeout = const Duration(seconds: 25),
    @visibleForTesting Duration confirm = const Duration(seconds: 5)}) {
  parent.addOnExitListener(port, response: parentExitedMessage);
  final alive = RawReceivePort(null, 'parentExit.ping');
  late Timer deadline;
  void stopPinging() {
    deadline.cancel();
    alive.close();
  }

  alive.handler = (Object? _) => stopPinging();
  deadline = Timer(timeout, () {
    parent.ping(alive.sendPort, priority: Isolate.immediate);
    deadline = Timer(confirm, () {
      stopPinging();
      port.send(parentExitedMessage);
    });
  });
  parent.ping(alive.sendPort, priority: Isolate.immediate);
  return () {
    stopPinging();
    parent.removeOnExitListener(port);
  };
}

/// A worker isolate's request port that also ends once the isolate that
/// spawned the worker exits (see [sendWhenParentExits]).
class WorkerPort {
  WorkerPort(Isolate parent) {
    _stopWatching = sendWhenParentExits(parent, _port.sendPort);
  }

  final _port = ReceivePort();
  late final void Function() _stopWatching;

  SendPort get sendPort => _port.sendPort;

  /// Requests in order, ending at a null request or once the parent exits.
  Stream<Object?> get requests => _port.takeWhile((message) {
        if (message == parentExitedMessage) _parentExited = true;
        return message != null && message != parentExitedMessage;
      });

  /// Whether [requests] ended because the parent exited rather than at a null
  /// request: nothing in the parent can free what it shared with the worker.
  bool get parentExited => _parentExited;
  var _parentExited = false;

  /// Call when the worker is done, however it ended.
  void close() {
    _stopWatching();
    _port.close();
  }
}
