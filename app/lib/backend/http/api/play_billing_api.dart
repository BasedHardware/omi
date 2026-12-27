// Google Play Billing purchase verification: the app hands the Play purchase token to the server,
// which validates it with Google, binds it to this account, acknowledges it and grants Omi Pro.
import 'dart:convert';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/subscription_usage_wire.g.dart' as wire;
import 'package:omi/env/env.dart';

/// Server answer for one Google Play purchase token.
class PlayVerifyResult {
  const PlayVerifyResult(this.status, {this.code, this.entitledElsewhere = false, this.retryable = false});

  /// active | pending | inactive | error
  final String status;

  /// Server refusal code, e.g. purchase_owned_elsewhere, stripe_subscription_active, legacy_product.
  final String? code;
  final bool entitledElsewhere;

  /// True when the token must be kept and sent again (network loss, server or Google outage).
  final bool retryable;
}

/// POST /v1/payments/play/purchases: the server verifies the token with Google, binds and acknowledges it.
Future<PlayVerifyResult> verifyPlayPurchase({
  required String purchaseToken,
  required String productId,
  Map<String, Object>? trialOffer,
  ApiSend? send,
}) async {
  var entitled = false;
  final result = await executeApi<String>(
    onResponseHeaders: (headers) => entitled =
        headers.entries.any((entry) => entry.key.toLowerCase() == 'x-omi-play-restore' && entry.value == 'entitled'),
    request: ApiRequest(
      url: '${Env.apiBaseUrl}v1/payments/play/purchases',
      method: 'POST',
      body: jsonEncode({
        'purchase_token': purchaseToken,
        'product_id': productId,
        if (trialOffer != null) 'trial_offer': trialOffer,
      }),
    ),
    send: send,
    decode: (body) {
      final decoded = jsonDecode(body);
      if (decoded is! Map<String, dynamic>) throw const FormatException('play purchase response');
      return wire.GeneratedPlayPurchaseResponse.fromJson(decoded).status;
    },
  );
  return switch (result) {
    ApiSuccess(:final data) => PlayVerifyResult(data),
    ApiFailure(:final problem) => PlayVerifyResult(
        'error',
        code: problem.detail,
        entitledElsewhere: entitled && problem.statusCode == 409 && problem.detail == 'purchase_owned_elsewhere',
        // A paid purchase is never dropped on an outage or an unreadable answer: keep it and resend.
        retryable:
            problem.retryable || problem.kind == ApiProblemKind.decode || problem.kind == ApiProblemKind.authTerminal,
      ),
  };
}

Future<bool> playRestoreHintEnabled() async {
  try {
    final result = await executeApi<bool>(
      request: ApiRequest(url: '${Env.apiBaseUrl}v1/payments/play/restore-hint', method: 'GET'),
      decode: (body) => jsonDecode(body)['enabled'] == true,
    ).timeout(const Duration(seconds: 2));
    return result is ApiSuccess<bool> && result.data;
  } catch (_) {
    return false;
  }
}

enum PlayRestoreEvent { hintShown, signInCompleted, restoreSucceeded }

Future<void> countPlayRestore(PlayRestoreEvent event) async {
  final name = switch (event) {
    PlayRestoreEvent.hintShown => 'hint_shown',
    PlayRestoreEvent.signInCompleted => 'sign_in_completed',
    PlayRestoreEvent.restoreSucceeded => 'restore_succeeded',
  };
  try {
    await executeApi<bool>(
      request: ApiRequest(
          url: '${Env.apiBaseUrl}v1/payments/play/restore-hint', method: 'POST', body: jsonEncode({'event': name})),
      decode: (_) => true,
    );
  } catch (_) {
    // A missing counter must never block sign-in or purchase recovery.
  }
}
