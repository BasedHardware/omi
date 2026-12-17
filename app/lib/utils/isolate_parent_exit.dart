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
/// parent is pinged too: no answer within [timeout] counts as exited.
void sendWhenParentExits(Isolate parent, SendPort port,
    {@visibleForTesting Duration timeout = const Duration(seconds: 30)}) {
  parent.addOnExitListener(port, response: parentExitedMessage);
  final alive = RawReceivePort(null, 'parentExit.ping');
  final deadline = Timer(timeout, () {
    alive.close();
    port.send(parentExitedMessage);
  });
  alive.handler = (Object? _) {
    deadline.cancel();
    alive.close();
  };
  parent.ping(alive.sendPort, priority: Isolate.immediate);
}
