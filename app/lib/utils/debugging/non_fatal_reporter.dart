import 'package:http/http.dart' as http;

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
      _ => error,
    };
    await record(diagnostic, stack, fatal: false);
  } catch (_) {
    // A diagnostics transport failure cannot turn a handled fetch into a crash.
  }
}
