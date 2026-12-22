import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/home_deep_links.dart';
import 'package:omi/pages/home/home_navigation.dart';
import 'package:omi/providers/usage_provider.dart';

class _Usage extends UsageProvider {
  int refreshes = 0;
  @override
  Future<void> fetchSubscription({bool fresh = false}) async {
    if (fresh) refreshes++;
  }
}

void main() {
  test('claim accepts only supported links and preserves the token through routing', () {
    for (final scheme in ['https', 'omi']) {
      final route =
          HomeDeepLink.itemRouteFromAppLink(Uri.parse('$scheme://h.omi.me/claim-pro?token=a%2Bb%26c&other=x'));
      expect(route, '/claim-pro?token=a%2Bb%26c');
      expect(HomeDeepLink.parse(route)!.query['token'], 'a+b&c');
    }
    for (final url in [
      'https://h.omi.me/claim-pro',
      'omi://h.omi.me/claim-pro?token=',
      'https://h.omi.me/claim-pro?token=%20',
      'http://h.omi.me/claim-pro?token=x',
      'https://example.org/claim-pro?token=x'
    ]) {
      expect(HomeDeepLink.itemRouteFromAppLink(Uri.parse(url)), isNull);
    }
  });

  test('a claim received before sign-in is delivered once when Home mounts', () async {
    var signedIn = false;
    final routes = <String>[];
    Future<bool> open(String route, {bool Function()? canOpen}) async {
      routes.add(route);
      return true;
    }

    addTearDown(() => HomeNavigation.unregister(open));
    await HomeNavigation.openClaim('/claim-pro?token=x', canOpen: () => signedIn);
    expect(routes, isEmpty);
    signedIn = true;
    HomeNavigation.register(open);
    await Future<void>.delayed(Duration.zero);
    HomeNavigation.register(open);
    await Future<void>.delayed(Duration.zero);
    expect(routes, ['/claim-pro?token=x']);
  });

  for (final (code, message) in [
    (null, 'Omi Pro is active until'),
    ('already_claimed', 'already been claimed'),
    ('grant_revoked', 'no longer available'),
    ('has_plan', 'already have an active plan'),
    ('invalid_token', 'link is invalid'),
    ('private-token', 'Couldn’t claim Omi Pro'),
  ]) {
    testWidgets('claim feedback and fresh subscription for $code', (tester) async {
      final usage = _Usage();
      await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(
          value: usage,
          child: const MaterialApp(
            localizationsDelegates: AppLocalizations.localizationsDelegates,
            supportedLocales: AppLocalizations.supportedLocales,
            home: Scaffold(body: SizedBox.shrink()),
          )));
      final opened = await openHomeDeepLink(
          tester.element(find.byType(Scaffold)), HomeDeepLink.parse('/claim-pro?token=private-token')!,
          openSettings: () async {}, claimGrant: (token) async {
        expect(token, 'private-token');
        if (code != null) return ApiFailure(ApiProblem(ApiProblemKind.rejected, detail: code));
        return ApiSuccess(PrepaidCodeRedemption(plan: 'Pro', endsAt: DateTime(2030, 1, 1), months: 1));
      });
      await tester.pumpAndSettle();
      expect(opened, code == null);
      expect(usage.refreshes, code == null ? 1 : 0);
      expect(find.textContaining(message), findsOneWidget);
      expect(find.textContaining('private-token'), findsNothing);
    });
  }
}
