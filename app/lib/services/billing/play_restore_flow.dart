import 'dart:async';

import 'package:omi/backend/http/api/play_billing_api.dart';

/// A short, process-local recovery attempt. Never persist or correlate identities.
class PlayRestoreFlow {
  PlayRestoreFlow({this.record = countPlayRestore});
  static final instance = PlayRestoreFlow();
  final Future<void> Function(PlayRestoreEvent) record;
  DateTime? _expires;
  bool _signedIn = false;

  void beginSwitch() {
    _expires = DateTime.now().add(const Duration(minutes: 30));
    _signedIn = false;
  }

  void accountChanged(bool signedIn) {
    if (_expires == null) return;
    if (_signedIn || DateTime.now().isAfter(_expires!)) {
      _expires = null;
    } else if (signedIn) {
      _signedIn = true;
      unawaited(record(PlayRestoreEvent.signInCompleted));
    }
  }

  void restored() {
    if (!_signedIn || _expires == null || DateTime.now().isAfter(_expires!)) return;
    _expires = null;
    unawaited(record(PlayRestoreEvent.restoreSucceeded));
  }
}
