import 'dart:async';
import 'dart:isolate';

import 'package:flutter/foundation.dart';

import 'package:omi/utils/isolate_parent_exit.dart';

/// Answers one request message on the worker isolate. Must be a top-level or
/// static function: it crosses to the worker once, at spawn.
typedef PersistentIsolateHandler = Object? Function(Object? message);

/// One long-lived background isolate that answers plain-data request
/// messages in FIFO order with a fixed [handler].
///
/// `Isolate.run` spawns and tears down a whole isolate per call, and sending
/// a closure deep-copies everything its context chain reaches. For small,
/// frequent jobs (a one-row SQLite commit) both cost far more than the work:
/// on a phone with ~7,000 WALs, first the spawn and then the closure copy
/// each took a third of all locked-screen CPU, while SQLite took 0.08%. So
/// callers send only data (primitives, lists, maps), never a closure, and the
/// worker keeps its own state (an open database) between requests.
///
/// The worker answers one request at a time, in the order they were sent. A
/// request must not wait on another request of the same worker. An error
/// thrown by [handler] is rethrown to the caller and never retried. If the
/// isolate dies, pending calls fail and the next call spawns a new one. The
/// worker stops, as [dispose] would, once the isolate that spawned it exits.
class PersistentIsolate {
  PersistentIsolate(this.debugName, this.handler);

  /// Sent to [handler] when [dispose] stops the worker, after every earlier
  /// request, so it can release what it holds.
  static const stop = #persistentIsolateStop;

  final String debugName;
  final PersistentIsolateHandler handler;

  Future<_Worker>? _worker;
  int _spawns = 0;

  /// Isolates spawned so far, for tests.
  @visibleForTesting
  int get spawnCountForTesting => _spawns;

  /// Sees every request just before it is sent, for tests.
  @visibleForTesting
  void Function(Object? message)? onRequestForTesting;

  /// The caller can revoke work while a worker is starting or being replaced.
  /// Evaluate the guard locally, after the final await. Only data crosses isolates.
  Future<R> request<R>(Object? message, {({bool Function() allowed, R otherwise})? guard}) async {
    if (kIsWeb) {
      if (guard != null && !guard.allowed()) return guard.otherwise;
      return handler(message) as R;
    }
    final worker = await (_worker ??= _spawn());
    if (worker.dead) {
      if (identical(_worker, worker.future)) _worker = null;
      return request(message, guard: guard);
    }
    onRequestForTesting?.call(message);
    if (guard != null && !guard.allowed()) return guard.otherwise;
    final reply = RawReceivePort(null, '$debugName.reply');
    final completer = Completer<R>();
    worker.pending.add(reply);
    reply.handler = (Object? answer) {
      reply.close();
      worker.pending.remove(reply);
      if (completer.isCompleted) return;
      switch (answer) {
        case (true, final Object? value):
          completer.complete(value as R);
        case (false, final Object error, final StackTrace? stack):
          completer.completeError(error, stack ?? StackTrace.empty);
        default:
          completer.completeError(RemoteError('$debugName: worker exited', ''), StackTrace.current);
      }
    };
    try {
      worker.port.send((message, reply.sendPort));
    } catch (_) {
      reply.close();
      worker.pending.remove(reply);
      rethrow;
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
        dead.exited.complete();
        if (identical(_worker, future)) _worker = null;
        for (final reply in dead.pending.toList()) {
          reply.sendPort.send(null);
        }
      };
      final Isolate isolate;
      try {
        isolate = await Isolate.spawn(
          _workerMain,
          (control.sendPort, handler, Isolate.current),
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

  /// Stops the worker once it has answered every earlier request; [handler]
  /// sees [stop] last. Completes when the worker has exited. A later [request]
  /// spawns a new worker.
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
    if (worker.dead) return;
    worker.port.send(stop);
    await worker.exited.future; // [handler] released what it holds: callers may delete its files.
  }
}

class _Worker {
  _Worker(this.isolate, this.port, this.control, this.future);

  final Isolate isolate;
  final SendPort port;
  final RawReceivePort control;
  final Future<_Worker> future;
  final pending = <RawReceivePort>{};
  final exited = Completer<void>();
  bool dead = false;
}

void _workerMain((SendPort, PersistentIsolateHandler, Isolate) start) {
  final (control, handler, parent) = start;
  final requests = RawReceivePort(null, 'PersistentIsolate.requests');
  final stopWatching = sendWhenParentExits(parent, requests.sendPort);
  requests.handler = (Object? message) {
    if (message == PersistentIsolate.stop || message == parentExitedMessage) {
      try {
        handler(PersistentIsolate.stop);
      } finally {
        stopWatching();
        Isolate.exit();
      }
    }
    final (request, reply) = message as (Object?, SendPort);
    Object? result;
    try {
      result = handler(request);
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
