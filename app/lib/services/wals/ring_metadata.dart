import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';

import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/utils/logger.dart';

/// Called only by the owning store. Inventory stays read-only. An I/O error
/// (including iOS file protection) is never evidence of corrupt contents.
Future<Object?> readRingMetadata(File file, Map<String, Object?> Function() empty) async {
  final bytes = await file.readAsBytes();
  try {
    return jsonDecode(utf8.decode(bytes));
  } on FormatException {
    // Preserve the exact bytes outside the live reference directory. Never
    // recover a frontier, receipt or ADVANCE authority from a partial record.
    final quarantine = await Directory('${file.parent.path}.quarantine').create(recursive: true);
    await File('${quarantine.path}/${sha256.convert(bytes)}.bad').writeAsBytes(bytes, flush: true);
    final replacement = empty();
    final tmp = File('${file.path}.tmp');
    await tmp.writeAsString(jsonEncode(replacement), flush: true);
    await tmp.rename(file.path);
    Logger.debug('Ring metadata: quarantined malformed JSON and reset local proof');
    try {
      recordFallback(const ApiFallbackEvent(reason: ApiFallbackReason.partialDecode, outcome: ApiFallbackOutcome.degraded));
    } catch (_) {
      // Analytics may be unavailable during startup.
    }
    return replacement;
  }
}
