// Let changes to the retention policy cancel a retention batch even after it reached the SQLite worker.
// The worker cannot read the UI isolate's preferences while verifying files.
import 'dart:isolate';
import 'dart:ui' show IsolateNameServer;

abstract final class RetentionPermit {
  static const _name = 'omi.automatic_audio_retention';

  // Also invalidate a pass still waiting for flags or a file check, before
  // there is a worker token. Switching back must not revive that pass.
  static int _revision = 0;
  static int get revision => _revision;

  static void cancel() {
    _revision++;
    IsolateNameServer.removePortNameMapping(_name);
  }

  static bool active(SendPort token) => IsolateNameServer.lookupPortByName(_name) == token;

  static Future<T?> run<T>(Future<T?> Function(SendPort) submit) async {
    final port = RawReceivePort();
    try {
      if (!IsolateNameServer.registerPortWithName(port.sendPort, _name)) return null;
      return await submit(port.sendPort);
    } finally {
      if (active(port.sendPort)) IsolateNameServer.removePortNameMapping(_name);
      port.close();
    }
  }
}
