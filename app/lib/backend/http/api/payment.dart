import 'dart:convert';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/backend/schema/gen/subscription_usage_wire.g.dart' as subscription_wire;
import 'package:omi/env/env.dart';
import 'package:omi/services/billing/checkout_failure.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/storefront_region.dart';
import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/models/paywall_decline_offer.dart';
import 'package:omi/services/auth_service.dart';

/// The body of `POST /v1/payments/checkout-session`. `superwall_paywall` says whether a Superwall
/// paywall started this checkout; every build that knows the field sends it, true or false, so the
/// server can tell "not Superwall" from a build that cannot say.
@visibleForTesting
Map<String, dynamic> checkoutSessionBody({
  required String priceId,
  String? promotionCode,
  int? trialDays,
  String? currency,
  bool superwallPaywall = false,
}) {
  final body = <String, dynamic>{'price_id': priceId, 'superwall_paywall': superwallPaywall};
  if (promotionCode != null && promotionCode.trim().isNotEmpty) {
    body['promotion_code'] = promotionCode.trim();
  }
  if (trialDays != null && trialDays > 0) body['trial_days'] = trialDays;
  // The currency the reader was shown; the server refuses a checkout in any other.
  if (currency != null && currency.isNotEmpty) body['currency'] = currency.toLowerCase();
  return body;
}

Future<Map<String, dynamic>?> createCheckoutSession({
  required String priceId,
  String? promotionCode,
  int? trialDays,
  String? currency,
  bool superwallPaywall = false,
  ApiExecutionSeams? execution,
  void Function(CheckoutFailure)? onFailure,
}) async {
  void fail(CheckoutFailureCode code, [int? status]) {
    final failure = CheckoutFailure(code, superwall: superwallPaywall, status: status);
    if (onFailure != null) {
      onFailure(failure);
    } else {
      failure.report();
    }
  }

  final body = checkoutSessionBody(
    priceId: priceId,
    promotionCode: promotionCode,
    trialDays: trialDays,
    currency: currency,
    superwallPaywall: superwallPaywall,
  );
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/payments/checkout-session',
    headers: {},
    method: 'POST',
    body: jsonEncode(body),
    execution: execution,
    onNoResponse: (cause) => fail(switch (cause) {
      ApiNoResponse.authUnavailable => CheckoutFailureCode.authUnavailable,
      ApiNoResponse.connection => CheckoutFailureCode.connection,
      ApiNoResponse.timeout => CheckoutFailureCode.timeout,
      ApiNoResponse.unexpected => CheckoutFailureCode.requestFailed,
    }),
  );
  if (response == null) return null;
  final status = response.statusCode;
  if (status != 200) {
    final refusal = _paymentError(response);
    fail(CheckoutFailureCode.refusal(refusal['code']), status);
    return status == 409 || status == 400 || status == 403 || refusal['code'] != null ? refusal : null;
  }
  final wire.GeneratedPaymentCheckoutSessionResponse generated;
  try {
    generated =
        wire.GeneratedPaymentCheckoutSessionResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  } catch (_) {
    fail(CheckoutFailureCode.invalidBody, status);
    return null;
  }
  if (generated.status == 'reactivated') {
    if (generated.message == null || generated.nextBillingDate == null) {
      fail(CheckoutFailureCode.missingReactivation, status);
      return null;
    }
    return {'status': generated.status, 'message': generated.message, 'next_billing_date': generated.nextBillingDate};
  }
  if (generated.url == null || generated.sessionId == null) {
    fail(CheckoutFailureCode.missingSession, status);
    return null;
  }
  return {'url': generated.url, 'session_id': generated.sessionId};
}

/// Any other status that still carries a coded refusal (e.g. a retryable Google Play check); else null.
Map<String, dynamic>? _codedRefusal(dynamic response) {
  final refusal = _paymentError(response);
  return refusal['code'] == null ? null : refusal;
}

Map<String, dynamic> _paymentError(dynamic response) =>
    paymentErrorFromBody(response.statusCode as int, response.body as String);

final _bareCode = RegExp(r'^[a-z0-9_]{1,64}$');

/// A refused payment call: `error`, `status_code`, `detail` (only readable text, never JSON or a bare
/// code) and `code`. A coded refusal such as `{"detail": "Subscribe with Google Play in the app.", "code":
/// "use_google_play"}` (or `{"detail": {"code", "message"}}`) gives its sentence as `detail` and its code.
Map<String, dynamic> paymentErrorFromBody(int statusCode, String body) {
  String? code;
  String? message;
  try {
    final decoded = jsonDecode(body);
    if (decoded is Map) {
      final detail = decoded['detail'];
      if (decoded['code'] is String) code = decoded['code'] as String;
      if (detail is String) {
        message = detail;
      } else {
        final source = detail is Map ? detail : decoded;
        if (source['code'] is String) code = source['code'] as String;
        if (source['message'] is String) message = source['message'] as String;
      }
    }
  } catch (_) {
    // Not JSON: the caller shows its own text.
  }
  message = message?.trim();
  if (message == monthlyProCodeDetail) {
    code = 'monthly_only';
    message = null;
  }
  if (message != null && _bareCode.hasMatch(message)) {
    code ??= message;
    message = null;
  }
  return {
    'error': true,
    'status_code': statusCode,
    if (message != null && message.isNotEmpty) 'detail': message,
    if (code != null) 'code': code,
  };
}

/// The server's own sentence for a coded refusal (Google Play readers, a Play subscription on hold), shown
/// as is in place of the surface's generic refusal text. Null for any other result.
/// The server's refusal for a client that must buy through Google Play; the subscription read then carries Play.
const useGooglePlayCode = 'use_google_play';

String? paymentRefusalMessage(Map<String, dynamic>? result) =>
    result != null && result['error'] == true && result['code'] is String ? result['detail'] as String? : null;

/// The body of `POST /v1/payments/superwall-transaction`.
@visibleForTesting
Map<String, dynamic> superwallTransactionBody(String customTransactionId, {String? sessionId}) => {
      'custom_transaction_id': customTransactionId,
      if (sessionId != null && sessionId.isNotEmpty) 'session_id': sessionId,
    };

/// Tells the backend which Superwall transaction a finished checkout was, so the revenue events
/// it sends Superwall can name it; [sessionId] is that checkout's Stripe Checkout session when the
/// app still holds it. Fire and forget: every answer and every failure (the route missing
/// included) is ignored, nothing waits on it and the reader is never shown it.
Future<void> reportSuperwallTransaction(String customTransactionId, {String? sessionId}) async {
  try {
    await makeApiCall(
      url: '${Env.apiBaseUrl}v1/payments/superwall-transaction',
      headers: {},
      method: 'POST',
      body: jsonEncode(superwallTransactionBody(customTransactionId, sessionId: sessionId)),
    );
  } catch (_) {} // omi-ux-allow: silent-catch -- attribution only; the purchase is already complete
}

Future<bool> cancelSubscription({String? reason, String? reasonDetails, int? expectedTrialEnd}) async {
  final body = <String, dynamic>{
    if (reason != null) 'reason': reason,
    if (reasonDetails != null) 'reason_details': reasonDetails,
    if (expectedTrialEnd != null) 'expected_trial_end': expectedTrialEnd,
  };
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/payments/subscription',
    headers: {},
    method: 'DELETE',
    body: body.isNotEmpty ? jsonEncode(body) : '',
  );
  if (response != null && response.statusCode == 200) {
    final generated = wire.GeneratedPaymentStatusMessageResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    );
    return generated.status == 'ok';
  }
  return false;
}

/// Reads the current annual and monthly terms for the exact trial end carried by the reminder.
/// This authenticated GET never changes a subscription; a stale trial is reported by the server.
Future<wire.GeneratedTrialEndingReminderPreviewResponse?> getTrialEndingReminderPreview({
  required int expectedTrialEnd,
}) async {
  final query = Uri(queryParameters: {'expected_trial_end': '$expectedTrialEnd'}).query;
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/payments/trial-ending-reminder/preview?$query',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null || response.statusCode != 200) return null;
  try {
    return wire.GeneratedTrialEndingReminderPreviewResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    );
  } catch (_) {
    return null;
  }
}

/// The stay offer on the last cancel step; null when it cannot be read.
Future<wire.GeneratedRetentionOfferResponse?> getRetentionOffer() async {
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/payments/retention-offer',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response == null || response.statusCode != 200) return null;
  try {
    return wire.GeneratedRetentionOfferResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  } catch (_) {
    return null;
  }
}

/// The one-time new-owner price as this reader sees it now; null when it cannot be read. Never
/// starts the offer's window.
Future<NewOwnerOffer?> getNewOwnerOffer() => _newOwnerOffer('GET', 'v1/payments/new-owner-offer');

/// Opens the new-owner window as the offer is shown (idempotent: the same date every time); null
/// when it cannot be read, and then the offer is not shown.
Future<NewOwnerOffer?> startNewOwnerOffer() => _newOwnerOffer('POST', 'v1/payments/new-owner-offer/start');

/// This reader's onboarding paywall test arms (`backend/utils/onboarding_paywall_tests.py`). [assign]
/// enrolls an eligible reader when an active rule says so (onboarding only); false reads a stored arm.
/// An older backend without this route has no experiments. Null means the read failed.
/// `paywall_plan=true` says this build places and locks the onboarding paywall as the answer tells
/// it. Only builds that also send `paywall_after_connect` can show it after pairing.
Future<OnboardingPaywallTestsAnswer?> getOnboardingPaywallTests(
    {required bool assign, required bool paywallPlan}) async {
  try {
    final response = await makeApiCall(
      url: '${Env.apiBaseUrl}v1/payments/onboarding-paywall-tests?assign=$assign&paywall_plan=$paywallPlan'
          '&paywall_after_connect=true',
      headers: {},
      method: 'POST',
      body: '',
    );
    if (response == null) return null;
    return onboardingPaywallTestsFromResponse(response.statusCode, response.body);
  } catch (_) {
    return null;
  }
}

/// One answer of the onboarding paywall tests endpoint. The last three are the hard/soft, start/end
/// fields. They are read from the body here, not from [arms]: a Dart patch runs on store builds
/// whose generated response model predates them.
typedef OnboardingPaywallTestsAnswer = ({
  wire.GeneratedOnboardingPaywallTestsResponse arms,
  String? hardPosition,
  String? paywallPosition,
  bool? paywallDismissible,
});

OnboardingPaywallTestsAnswer? onboardingPaywallTestsFromResponse(int status, String body) {
  if (status != 200 && status != 404) return null;
  final decoded = jsonDecode(body);
  if (decoded is! Map<String, dynamic>) return null;
  if (status != 200 && decoded['detail'] != 'Not Found') return null;
  final arms = wire.GeneratedOnboardingPaywallTestsResponse.fromJson(status == 200 ? decoded : const {});
  T? field<T>(String name) {
    final value = status == 200 ? decoded[name] : null;
    return value is T ? value : null;
  }

  return (
    arms: arms,
    hardPosition: field<String>('hard_position'),
    paywallPosition: field<String>('paywall_position'),
    paywallDismissible: field<bool>('paywall_dismissible'),
  );
}

/// The decline-moment arm for this reader, asked once they are back from the yearly checkout without
/// buying. This request never opens a window.
Future<PaywallDeclineOffer?> getPaywallDeclineOffer() => _paywallDeclineOffer();

/// Confirms that the first-year sheet was shown and opens its window idempotently.
Future<NewOwnerOffer?> confirmPaywallDeclineOfferShown() async =>
    (await _paywallDeclineOffer(shown: true))?.newOwnerOffer;

Future<PaywallDeclineOffer?> _paywallDeclineOffer({bool shown = false}) async {
  try {
    final url = shown
        ? '${Env.apiBaseUrl}v2/payments/paywall-decline-offer?shown=true'
        : '${Env.apiBaseUrl}v2/payments/paywall-decline-offer';
    final response = await makeApiCall(
      url: url,
      headers: {},
      method: 'POST',
      body: '',
    );
    if (response == null || response.statusCode != 200) return null;
    final generated = wire.GeneratedPaywallDeclineOfferResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    );
    return PaywallDeclineOffer.fromWire(generated);
  } catch (_) {
    return null;
  }
}

Future<NewOwnerOffer?> _newOwnerOffer(String method, String path) async {
  try {
    final response = await makeApiCall(url: '${Env.apiBaseUrl}$path', headers: {}, method: method, body: '');
    if (response == null || response.statusCode != 200) return null;
    return NewOwnerOffer.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  } catch (_) {
    return null;
  }
}

/// Applies the stay offer and keeps the subscription renewing.
Future<bool> acceptRetentionOffer() async {
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/payments/retention-offer',
    headers: {},
    method: 'POST',
    body: '',
  );
  return response != null && response.statusCode == 200;
}

/// The cancel-flow test for this reader and the reason they chose (`backend/utils/cancel_flow_offer.py`). The
/// server assigns the arm; null when it cannot be read, and then the last step is unchanged.
Future<wire.GeneratedCancelFlowOfferResponse?> getCancelFlowOffer(String? reason) async {
  try {
    final url = reason == null
        ? '${Env.apiBaseUrl}v1/payments/cancel-flow-offer'
        : '${Env.apiBaseUrl}v1/payments/cancel-flow-offer?reason=${Uri.encodeQueryComponent(reason)}';
    final response = await makeApiCall(
      url: url,
      headers: {},
      method: 'GET',
      body: '',
    );
    if (response == null || response.statusCode != 200) return null;
    return wire.GeneratedCancelFlowOfferResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  } catch (_) {
    return null;
  }
}

/// Takes the offer the GET showed; the server re-decides and applies it. True when it applied.
Future<bool> acceptCancelFlowOffer(String? reason) async {
  try {
    final response = await makeApiCall(
      url: '${Env.apiBaseUrl}v1/payments/cancel-flow-offer',
      headers: {},
      method: 'POST',
      body: jsonEncode({'reason': reason}),
    );
    return response != null && response.statusCode == 200;
  } catch (_) {
    return false;
  }
}

/// Only clients with the paid renewal step call this endpoint. No price is sent back.
Future<wire.GeneratedPaidRenewalOfferResponse?> getPaidRenewalOffer() => _paidRenewal();

Future<bool> acceptPaidRenewalOffer(String quoteId) async {
  if (quoteId.trim().isEmpty) return false;
  final applied = await _paidRenewal(quoteId: quoteId);
  return applied != null &&
      applied.experiment == 'cancel-paid-renewal' &&
      applied.arm == 'offer' &&
      applied.quoteId == quoteId;
}

Future<wire.GeneratedPaidRenewalOfferResponse?> _paidRenewal({String? quoteId}) async {
  final request = quoteId == null ? null : wire.GeneratedPaidRenewalOfferRequest(quoteId: quoteId);
  try {
    final response = await makeApiCall(
      url: '${Env.apiBaseUrl}v1/payments/paid-renewal-offer',
      headers: {},
      method: request == null ? 'GET' : 'POST',
      body: request == null ? '' : jsonEncode(request.toJson()),
      shareGet: false,
      retries: 0,
      timeout: Duration(seconds: request == null ? 8 : 30),
    );
    if (response == null || response.statusCode != 200) return null;
    return wire.GeneratedPaidRenewalOfferResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  } catch (_) {
    return null;
  }
}

/// The monthly-to-yearly switch for this reader; with [preview], Stripe's charge today and renewal
/// date. Null when it cannot be read: the offer is optional and never throws into its host screen.
/// This build can show the switch price test's first-year price, so it always says so.
Future<wire.GeneratedYearlySwitchResponse?> getYearlySwitch({bool preview = false}) async {
  try {
    final response = await makeApiCall(
      url: '${Env.apiBaseUrl}v1/payments/yearly-switch?first_year_offer=true${preview ? '&preview=true' : ''}',
      headers: {},
      method: 'GET',
      body: '',
    );
    if (response == null || response.statusCode != 200) return null;
    return wire.GeneratedYearlySwitchResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  } catch (_) {
    return null;
  }
}

/// [switchNow] charges a monthly-to-yearly change today (prorated) instead of scheduling it: only
/// [expectedAmountDue], the amount the yearly-switch preview showed at its [prorationDate].
/// [firstYearOffer] asks for the first-year price that preview carried (the server checks the reader's arm).
Future<Map<String, dynamic>?> upgradeSubscription({
  required String priceId,
  String? promotionCode,
  bool switchNow = false,
  int? prorationDate,
  int? expectedAmountDue,
  bool firstYearOffer = false,
  int? expectedTrialEnd,
}) async {
  final body = <String, dynamic>{'price_id': priceId};
  if (expectedTrialEnd != null) body['expected_trial_end'] = expectedTrialEnd;
  if (promotionCode != null && promotionCode.trim().isNotEmpty) {
    body['promotion_code'] = promotionCode.trim();
  }
  if (switchNow) {
    body['switch_now'] = true;
    body['proration_date'] = prorationDate;
    body['expected_amount_due'] = expectedAmountDue;
    if (firstYearOffer) body['first_year_offer'] = true;
  }
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/payments/upgrade-subscription',
    headers: {},
    method: 'POST',
    body: jsonEncode(body),
  );
  if (response == null) return null;
  if (response.statusCode == 200) {
    final generated = wire.GeneratedPaymentUpgradeSubscriptionResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    );
    Logger.debug('upgradeSubscription response: ${response.body}');
    return generated.toJson();
  }
  if (response.statusCode == 400 ||
      response.statusCode == 402 ||
      response.statusCode == 403 ||
      response.statusCode == 409) {
    return _paymentError(response);
  }
  return _codedRefusal(response);
}

/// Moves a declined yearly renewal to the same plan's monthly price, charged now (backend
/// `utils/monthly_switch.py`). The server charges only [expectedAmount]. Returns the response map on
/// success, `error`/`status_code` on 402 (declined, nothing changed) or 409 (not available), else null.
Future<Map<String, dynamic>?> switchPaymentIssueToMonthly(
    {required String priceId, required int expectedAmount}) async {
  final response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/payments/payment-issue/monthly-switch',
    headers: {},
    method: 'POST',
    body: jsonEncode({'price_id': priceId, 'expected_amount': expectedAmount}),
  );
  if (response == null) return null;
  if (response.statusCode == 200) {
    return wire.GeneratedPaymentStatusMessageResponse.fromJson(jsonDecode(response.body) as Map<String, dynamic>)
        .toJson();
  }
  if (response.statusCode == 402 || response.statusCode == 403 || response.statusCode == 409) {
    return _paymentError(response);
  }
  return _codedRefusal(response);
}

Future<Map<String, dynamic>?> getAppSubscription(String appId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/apps/$appId/subscription',
    headers: {},
    method: 'GET',
    body: '',
  );
  if (response != null && response.statusCode == 200) {
    var jsonResponse = wire.GeneratedAppSubscriptionResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    ).toJson();
    return jsonResponse;
  }
  return null;
}

Future<Map<String, dynamic>?> getAvailablePlans() async {
  await loadPlayStorefrontRegion();
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/payments/available-plans',
    headers: {'X-Omi-Billing-Currency': '1'},
    method: 'GET',
    body: '',
  );
  if (response != null && response.statusCode == 200) {
    var jsonResponse = wire.GeneratedAvailablePlansResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    ).toJson();
    Logger.debug('getAvailablePlans response: ${response.body}');
    return jsonResponse;
  }
  return null;
}

Future<Map<String, String>?> createCustomerPortalSession() async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/payments/customer-portal',
    headers: {},
    method: 'POST',
    body: '',
  );
  if (response != null && response.statusCode == 200) {
    final generated = wire.GeneratedCustomerPortalSessionResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    );
    return {'url': generated.url};
  }
  return null;
}

Future<Map<String, dynamic>?> cancelAppSubscription(String appId) async {
  var response = await makeApiCall(
    url: '${Env.apiBaseUrl}v1/apps/$appId/subscription',
    headers: {},
    method: 'DELETE',
    body: '',
  );
  if (response != null && response.statusCode == 200) {
    var jsonResponse = wire.GeneratedAppSubscriptionCancelResponse.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    ).toJson();
    return jsonResponse;
  }
  return null;
}

/// Applies only to the existing subscription. No price, interval or checkout input.
/// Never retain the code or display/log free-form server responses.
Future<ApiResult<bool>> redeemSubscriptionCode(String code, {ApiSend? send, bool Function()? canSend}) async {
  final trimmed = code.trim();
  if (trimmed.isEmpty || trimmed.length > 64) {
    return const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400));
  }
  return executeApi<bool>(
    request: ApiRequest(
      url: '${Env.apiBaseUrl}v1/payments/redeem-code',
      method: 'POST',
      body: jsonEncode({'code': trimmed}),
    ),
    send: send,
    canSend: canSend,
    decode: (body) {
      final decoded = jsonDecode(body);
      if (decoded is! Map || decoded['status'] != 'applied') {
        throw const FormatException('Expected applied redemption');
      }
      return true;
    },
  );
}

/// A fully prepaid Omi Pro code redeemed with no card. [endsAt] is when the prepaid term ends.
class PrepaidCodeRedemption {
  const PrepaidCodeRedemption({required this.plan, required this.endsAt, required this.months});
  final String plan;
  final DateTime endsAt;
  final int months;
}

/// A code is for the account that typed it: once another one signs the requests, nothing is sent, repeated or taken as
/// an answer. The signing account changes before the app clears the state of the last one.
bool Function() _sameSigner() {
  final uid = AuthService.instance.signingUid;
  return () => AuthService.instance.signingUid == uid;
}

/// Redeems a prepaid code for the signed-in user. Failures carry the server's reason code in
/// `problem.detail` (invalid_code, code_used, code_expired, has_plan, not_prepaid, not_eligible, try_again).
Future<ApiResult<PrepaidCodeRedemption>> redeemPrepaidCode(String code, {ApiSend? send}) async {
  final trimmed = code.trim();
  if (trimmed.isEmpty || trimmed.length > 64) {
    return const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_code'));
  }
  return executeApi<PrepaidCodeRedemption>(
    request: ApiRequest(
      url: '${Env.apiBaseUrl}v1/payments/prepaid-code/redeem',
      method: 'POST',
      body: jsonEncode({'code': trimmed}),
    ),
    send: send,
    canSend: _sameSigner(),
    decode: (body) {
      final decoded = jsonDecode(body);
      if (decoded is! Map<String, dynamic>) throw const FormatException('prepaid code response');
      final response = subscription_wire.GeneratedRedeemPrepaidCodeResponse.fromJson(decoded);
      if (response.status != 'redeemed') throw const FormatException('Expected redeemed prepaid code');
      return PrepaidCodeRedemption(
        plan: response.plan,
        endsAt: DateTime.fromMillisecondsSinceEpoch(response.endsAt * 1000),
        months: response.months,
      );
    },
  );
}

/// Claims the signed-in buyer's grant. Keep the token in the POST body only.
Future<ApiResult<PrepaidCodeRedemption>> claimShopifyGrant(String token, {ApiSend? send}) async {
  final trimmed = token.trim();
  if (trimmed.isEmpty) {
    return const ApiFailure(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_token'));
  }
  return executeApi<PrepaidCodeRedemption>(
    request: ApiRequest(
      url: '${Env.apiBaseUrl}v1/payments/shopify-grant/claim',
      method: 'POST',
      body: jsonEncode({'token': trimmed}),
    ),
    send: send,
    canSend: _sameSigner(),
    decode: (body) {
      final decoded = jsonDecode(body);
      if (decoded is! Map<String, dynamic>) throw const FormatException('shopify grant claim response');
      final response = subscription_wire.GeneratedShopifyGrantClaimResponse.fromJson(decoded);
      if (response.status != 'claimed') throw const FormatException('Expected claimed grant');
      return PrepaidCodeRedemption(
        plan: response.plan,
        endsAt: DateTime.fromMillisecondsSinceEpoch(response.endsAt * 1000),
        months: response.months,
      );
    },
  );
}
