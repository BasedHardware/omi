import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

// Provider codes are useful for grouping. Never fall back to messages or details.
final _providerCode = RegExp(r'^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$');

String crashDiagnostic(Object? error) {
  final type = error.runtimeType.toString();
  final code = switch (error) {
    PlatformException() => error.code,
    FirebaseException() => error.code,
    _ => null,
  };
  return code != null && _providerCode.hasMatch(code) ? '$type: $code' : type;
}

/// Recoverable diagnostics must never escape into the global uncaught-error
/// handler, including when Crashlytics itself is unavailable.
Future<void> recordNonFatalFailure(
  Object error,
  StackTrace stack, {
  required Future<void> Function(Object, StackTrace, {required bool fatal}) record,
  required Future<void> Function(String, String) setAttribute,
  Map<String, String> attributes = const {},
}) async {
  // A caller cancelled its own request. Even setting Crashlytics keys here
  // would attach that request's metadata to an unrelated later report.
  if (error is http.RequestAbortedException) return;

  for (final entry in attributes.entries) {
    // These persist across reports and can contain private paths or content.
    if (const {'url', 'response', 'response_body'}.contains(entry.key.toLowerCase())) continue;
    try {
      await setAttribute(entry.key, entry.value);
    } catch (_) {
      // A failed attribute write must not suppress the event itself.
    }
  }
  try {
    // ClientException.toString() includes the full URI, and the transport
    // message can contain it again. Only send a fixed category and the stack.
    final diagnostic = switch (error) {
      http.ClientException() => http.ClientException('HTTP client failure'),
      // The source may be a response body or a URI. The message can quote it too.
      FormatException() => const FormatException('Invalid format'),
      // These two producers have tested, content-free diagnostic labels.
      PlatformException(code: 'INITIALIZATION_EXCEPTION', details: 'initialization.awesomeNotifications.core') =>
        'initialization.awesomeNotifications.core',
      String() when _captureFailure.hasMatch(error) => error,
      _ => crashDiagnostic(error),
    };
    await record(diagnostic, stack, fatal: false);
  } catch (_) {
    // A diagnostics transport failure cannot turn a handled fetch into a crash.
  }
}

// OptimisticProcessingPlaceholder emits a fixed operation and runtime type.
final _captureFailure = RegExp(
  r'^(?:capture_(?:people_refresh_segments|people_refresh_suggestion|process_now|conversation_close|resume_finish)|microphone disposal): [A-Za-z_][A-Za-z0-9_]{0,63}$',
);
