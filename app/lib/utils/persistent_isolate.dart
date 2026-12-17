import 'dart:async';
import 'dart:isolate';

import 'package:flutter/foundation.dart';

import 'package:omi/utils/isolate_parent_exit.dart';

/// One long-lived background isolate that runs synchronous [work] closures in
/// FIFO order.
///
/// `Isolate.run` spawns and tears down a whole isolate per call. For small,
/// frequent jobs (a one-row SQLite commit) the spawn is the cost: on a phone
/// with a few thousand WALs it took a third of all locked-screen CPU, while
/// the SQLite work itself took 0.08%. This worker is spawned lazily on the
/// first call and kept until [dispose].
///
/// The worker runs one job at a time, in the order the jobs were sent. A job
/// must not wait on another job of the same worker. Closures cross to the
/// worker the same way `Isolate.run` sends them (same isolate group), so the
/// same captures are allowed. A closure whose captures cannot be sent runs
/// inline instead, counted in [fallbacksForTesting] (tests keep it at zero). An
/// error thrown by [work] is rethrown to the caller and never retried. If the
/// isolate dies, pending calls fail and the next call spawns a new one. The
/// worker exits once the isolate that spawned it exits.
class PersistentIsolate {
  PersistentIsolate(this.debugName);

  final String debugName;

  Future<_Worker>? _worker;
  int _spawns = 0;
  int _fallbacks = 0;

  /// Jobs that ran inline because a capture could not be sent, for tests.
  @visibleForTesting
  int get fallbacksForTesting => _fallbacks;

  /// Isolates spawned so far, for tests.
  @visibleForTesting
  int get spawnCountForTesting => _spawns;

  Future<R> run<R>(R Function() work) async {
    if (kIsWeb) return work();
    final worker = await (_worker ??= _spawn());
    if (worker.dead) {
      if (identical(_worker, worker.future)) _worker = null;
      return run(work);
    }
    final reply = RawReceivePort(null, '$debugName.reply');
    final completer = Completer<R>();
    worker.pending.add(reply);
    reply.handler = (Object? message) {
      reply.close();
      worker.pending.remove(reply);
      if (completer.isCompleted) return;
      switch (message) {
        case (true, final Object? value):
          completer.complete(value as R);
        case (false, final Object error, final StackTrace? stack):
          completer.completeError(error, stack ?? StackTrace.empty);
        default:
          completer.completeError(RemoteError('$debugName: worker exited', ''), StackTrace.current);
      }
    };
    try {
      worker.port.send((work, reply.sendPort));
    } on ArgumentError {
      reply.close();
      worker.pending.remove(reply);
      _fallbacks++;
      return work();
    }
    return completer.future;
  }

  Future<_Worker> _spawn() {
    late final Future<_Worker> future;
    future = () async {
      final ready = Completer<SendPort>();
      final control = RawReceivePort(null, '$debugName.control');
      // Only an outstanding reply keeps the caller's isolate alive, never the idle worker.
      control.keepIsolateAlive = false;
      _Worker? worker;
      control.handler = (Object? message) {
        if (message is SendPort) {
          ready.complete(message);
          return;
        }
        // onExit: fail every outstanding call, and let the next call respawn.
        control.close();
        final dead = worker;
        if (dead == null) {
          if (!ready.isCompleted) ready.completeError(RemoteError('$debugName: worker failed to start', ''));
          return;
        }
        dead.dead = true;
        if (identical(_worker, future)) _worker = null;
        for (final reply in dead.pending.toList()) {
          reply.sendPort.send(null);
        }
      };
      final Isolate isolate;
      try {
        isolate = await Isolate.spawn(
          _workerMain,
          (control.sendPort, Isolate.current),
          onExit: control.sendPort,
          errorsAreFatal: false,
          debugName: debugName,
        );
      } catch (_) {
        control.close();
        if (identical(_worker, future)) _worker = null;
        rethrow;
      }
      _spawns++;
      final port = await ready.future;
      return worker = _Worker(isolate, port, control, future);
    }();
    return future;
  }

  /// Stops the worker. Calls still in flight fail; a later [run] spawns again.
  Future<void> dispose() async {
    final pending = _worker;
    _worker = null;
    if (pending == null) return;
    final _Worker worker;
    try {
      worker = await pending;
    } catch (_) {
      return;
    }
    worker.dead = true;
    worker.control.close();
    worker.isolate.kill(priority: Isolate.immediate);
    for (final reply in worker.pending.toList()) {
      reply.sendPort.send(null);
    }
  }
}

class _Worker {
  _Worker(this.isolate, this.port, this.control, this.future);

  final Isolate isolate;
  final SendPort port;
  final RawReceivePort control;
  final Future<_Worker> future;
  final pending = <RawReceivePort>{};
  bool dead = false;
}

void _workerMain((SendPort, Isolate) start) {
  final (control, parent) = start;
  final requests = RawReceivePort(null, 'PersistentIsolate.requests');
  final stopWatching = sendWhenParentExits(parent, requests.sendPort);
  requests.handler = (Object? message) {
    if (message == parentExitedMessage) {
      stopWatching();
      Isolate.exit();
    }
    final (work, reply) = message as (Object? Function(), SendPort);
    Object? result;
    try {
      result = work();
    } catch (error, stack) {
      _sendError(reply, error, stack);
      return;
    }
    try {
      reply.send((true, result));
    } catch (error, stack) {
      // The result could not cross back.
      _sendError(reply, error, stack);
    }
  };
  control.send(requests.sendPort);
}

void _sendError(SendPort reply, Object error, StackTrace stack) {
  try {
    reply.send((false, error, stack));
  } catch (_) {
    reply.send((false, RemoteError(error.toString(), stack.toString()), null));
  }
}
