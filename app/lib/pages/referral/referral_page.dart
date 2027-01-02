import 'package:flutter/material.dart';

import 'package:omi/pages/apps/widgets/omi_external_browser_page.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Referral Program: hands off to the affiliate program in the system browser.
class ReferralPage extends StatefulWidget {
  const ReferralPage({super.key});

  static final affiliateUrl = Uri.parse('https://affiliate.omi.me/');

  @override
  State<ReferralPage> createState() => _ReferralPageState();
}

class _ReferralPageState extends State<ReferralPage> {
  @override
  void initState() {
    super.initState();
    PlatformManager.instance.analytics.pageOpened('Referral Program');
  }

  @override
  Widget build(BuildContext context) => OmiExternalBrowserPage(
        title: context.l10n.referralProgram,
        url: ReferralPage.affiliateUrl,
        message: context.l10n.completeAuthInBrowser,
        openKey: const Key('referral-open-browser'),
      );
}
