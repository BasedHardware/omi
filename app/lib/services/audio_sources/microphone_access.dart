// Serializes platform microphone access across dictation and conversation capture.
// Reports admission and final-write failures to their respective callers.
class MicrophonePermissionDenied implements Exception {
  const MicrophonePermissionDenied();
}

/// The input stopped, but its last accepted audio could not be verified on disk.
class MicrophoneCustodyUnconfirmed implements Exception {
  const MicrophoneCustodyUnconfirmed(this.cause);
  final Object cause;

  @override
  String toString() => 'MicrophoneCustodyUnconfirmed: $cause';
}

/// Exclusive main-isolate admission before either Flutter recorder opens the
/// platform microphone, including the proxy that starts dictation in another engine.
class MicrophoneAccess {
  static Object? _owner;
  static bool get available => _owner == null;

  static Object acquire() {
    if (!available) throw StateError('Microphone is in use');
    return _owner = Object();
  }

  static void release(Object? lease) {
    if (identical(_owner, lease)) _owner = null;
  }
}
