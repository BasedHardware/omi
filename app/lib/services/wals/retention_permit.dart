// Let Always cancel a retention batch even after it reached the SQLite worker.
// The worker cannot read the UI isolate's preferences while verifying files.
import 'dart:isolate';
import 'dart:ui' show IsolateNameServer;

abstract final class RetentionPermit {
  static const _name = 'omi.automatic_audio_retention';

  static void cancel() => IsolateNameServer.removePortNameMapping(_name);

  static bool active(SendPort token) => IsolateNameServer.lookupPortByName(_name) == token;

  static Future<T?> run<T>(Future<T?> Function(SendPort) submit) async {
    final port = RawReceivePort();
    try {
      if (!IsolateNameServer.registerPortWithName(port.sendPort, _name)) return null;
      return await submit(port.sendPort);
    } finally {
      if (active(port.sendPort)) cancel();
      port.close();
    }
  }
}
