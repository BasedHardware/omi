import 'dart:io' show Platform;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:omi/utils/logger.dart';

class SyncTransferLeaseUnavailable implements Exception {
  const SyncTransferLeaseUnavailable({this.cancelled = false});

  final bool cancelled;

  @override
  String toString() => 'Android recording sync keep-alive is unavailable';
}

enum _AndroidStart { accepted, refused, cancelled }

/// Mobile refcount around bounded native recording-transfer execution.
///
/// Acquiring the first ref starts [SyncTransferForegroundService] (dataSync FGS
/// + PARTIAL_WAKE_LOCK) on Android so BLE/cloud WAL drains survive screen-off
/// (#5221). On iOS it owns a finite UIApplication background task. The last
/// release, [releaseAll], or engine teardown stops the native lease.
class SyncTransferKeepAlive {
  SyncTransferKeepAlive({
    bool Function()? isAndroid,
    bool Function()? isIOS,
    Future<void> Function()? start,
    Future<void> Function()? stop,
    void Function(Future<dynamic> Function(MethodCall)? handler)? installNativeHandler,
  })  : _isAndroid = isAndroid ?? _defaultIsAndroid,
        _isIOS = isIOS ?? _defaultIsIOS,
        _start = start,
        _stop = stop {
    // Production uses the channel for both directions. Tests that replace the
    // native start/stop calls need no binary messenger unless they explicitly
    // inject a handler installer.
    if ((_isAndroid() || _isIOS()) && (installNativeHandler != null || (start == null && stop == null))) {
      (installNativeHandler ?? channel.setMethodCallHandler)(_handleNativeCall);
    }
  }

  static final SyncTransferKeepAlive instance = SyncTransferKeepAlive();

  static const MethodChannel channel = MethodChannel('com.friend.ios/sync_transfer');

  static bool _defaultIsAndroid() => !kIsWeb && Platform.isAndroid;
  static bool _defaultIsIOS() => !kIsWeb && Platform.isIOS;

  final bool Function() _isAndroid;
  final bool Function() _isIOS;
  final Future<void> Function()? _start;
  final Future<void> Function()? _stop;

  int _refs = 0;
  final _leaseVersion = ValueNotifier(0);
  int get _leaseGeneration => _leaseVersion.value;
  Future<_AndroidStart>? _androidStart;

  /// Visible to tests and diagnostics.
  int get refCount => _refs;

  bool get isHeld => _refs > 0 && _androidStart == null;

  Future<dynamic> _handleNativeCall(MethodCall call) async {
    if (call.method != 'expired') return null;
    final arguments = call.arguments;
    final generation = arguments is Map ? arguments['generation'] : null;
    if (generation != null && generation != _leaseGeneration) return null;
    _retireLease();
    final reason = arguments is Map ? arguments['reason'] : null;
    Logger.debug('SyncTransferKeepAlive: native lease ended (${reason ?? 'expired'})');
    return null;
  }

  /// Acquires one lease and returns its idempotent release. Resetting the
  /// native service retires every earlier lease, including in-flight owners.
  Future<Future<void> Function()> acquireScoped() async {
    final generation = _leaseGeneration;
    _refs++;
    if (_isAndroid()) {
      if (_refs == 1) _androidStart = _startAndroid(generation);
      final start = _androidStart;
      if (start != null) {
        final accepted = await start;
        if (accepted == _AndroidStart.refused) throw const SyncTransferLeaseUnavailable();
        if (accepted == _AndroidStart.cancelled || generation != _leaseGeneration) {
          throw const SyncTransferLeaseUnavailable(cancelled: true);
        }
      }
    } else if (_refs == 1) {
      await _invokeStart(generation);
    }

    var released = false;
    return () async {
      if (released || generation != _leaseGeneration) return;
      released = true;
      _refs--;
      if (_refs == 0) {
        _retireLease();
        await _invokeStop();
      }
    };
  }

  Future<_AndroidStart> _startAndroid(int generation) async {
    final accepted = await _invokeStart(generation);
    if (generation != _leaseGeneration) return _AndroidStart.cancelled;
    _androidStart = null;
    if (accepted) return _AndroidStart.accepted;
    _retireLease();
    return _AndroidStart.refused;
  }

  /// Android work may continue in the foreground after a refusal or expiry.
  /// The owner cancels its work if the app is backgrounded without this lease.
  Future<Future<void> Function()> acquireForTransfer({
    required ValueListenable<bool> foreground,
    required VoidCallback onBackgroundLeaseLost,
  }) async {
    if (!_isAndroid()) return acquireScoped();
    final generation = _leaseGeneration;
    Future<void> Function()? release;
    try {
      release = await acquireScoped();
    } on SyncTransferLeaseUnavailable catch (error) {
      if (error.cancelled || !foreground.value) rethrow;
    }

    bool unprotected() => !foreground.value && (release == null || generation != _leaseGeneration);
    if (unprotected()) {
      await release?.call();
      throw const SyncTransferLeaseUnavailable();
    }

    late final VoidCallback checkLease;
    void unwatch() {
      foreground.removeListener(checkLease);
      _leaseVersion.removeListener(checkLease);
    }

    checkLease = () {
      if (!unprotected()) return;
      unwatch();
      onBackgroundLeaseLost();
    };

    foreground.addListener(checkLease);
    _leaseVersion.addListener(checkLease);
    return () async {
      unwatch();
      await release?.call();
    };
  }

  /// Drop every ref and stop the native service. Used by cancel and dispose so
  /// the notification cannot outlive the transfer the user just stopped.
  Future<void> releaseAll() async {
    final hadRefs = _refs > 0;
    _retireLease();
    if (hadRefs) await _invokeStop();
  }

  void _retireLease() {
    _refs = 0;
    _androidStart = null;
    _leaseVersion.value++;
  }

  Future<bool> _invokeStart(int generation) async {
    if (!_isAndroid() && !_isIOS()) return true;
    try {
      final start = _start;
      if (start != null) {
        await start();
        return true;
      }
      if (_isAndroid()) {
        final accepted = await channel.invokeMethod<bool>('start', {'generation': generation});
        if (accepted != true) Logger.debug('SyncTransferKeepAlive: Android refused the native lease');
        return accepted == true;
      }
      await channel.invokeMethod<void>('start');
      return true;
    } catch (error) {
      Logger.debug('SyncTransferKeepAlive: start failed: $error');
      return false;
    }
  }

  Future<void> _invokeStop() async {
    if (!_isAndroid() && !_isIOS()) return;
    try {
      final stop = _stop;
      if (stop != null) {
        await stop();
        return;
      }
      await channel.invokeMethod<void>('stop');
    } catch (error) {
      Logger.debug('SyncTransferKeepAlive: stop failed: $error');
    }
  }
}
