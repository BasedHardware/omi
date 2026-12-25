import 'dart:async';

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/providers/auth_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// "Use a Different Account" also resets this phone's settings, so it asks first (ux-contract §4, D5).
Future<bool> confirmUseDifferentAccount(BuildContext context) => showOmiConfirm(
      context,
      title: context.l10n.signOutQuestion,
      message: context.l10n.useDifferentAccountMessage,
      confirmLabel: context.l10n.signOut,
      destructive: true,
    );

/// The data-and-AI consent step. Agree continues; "Use a Different Account" signs out and goes
/// back to sign-in, so someone on the wrong account (or who does not consent) is never stuck here.
class AiConsentWidget extends StatefulWidget {
  final VoidCallback onAgree;
  final FutureOr<void> Function() onUseDifferentAccount;

  const AiConsentWidget({super.key, required this.onAgree, required this.onUseDifferentAccount});

  @override
  State<AiConsentWidget> createState() => _AiConsentWidgetState();
}

class _AiConsentWidgetState extends State<AiConsentWidget> {
  Future<void> _useDifferentAccount() async {
    if (await confirmUseDifferentAccount(context) && mounted) await widget.onUseDifferentAccount();
  }

  final TapGestureRecognizer _privacyRecognizer = TapGestureRecognizer();
  final TapGestureRecognizer _termsRecognizer = TapGestureRecognizer();

  @override
  void initState() {
    super.initState();
    final provider = context.read<AuthenticationProvider>();
    _privacyRecognizer.onTap = provider.openPrivacyPolicy;
    _termsRecognizer.onTap = provider.openTermsOfService;
  }

  @override
  void dispose() {
    _privacyRecognizer.dispose();
    _termsRecognizer.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    const link = TextStyle(decoration: TextDecoration.underline);
    return OmiFreshPage(
      aura: OmiAura.top,
      content: [
        OmiFreshHead(kicker: context.l10n.freshKickerPrivacy, title: context.l10n.consentPromisesTitle),
        const SizedBox(height: 26),
        // Plain promises; each one is true today (confirmed by product before shipping copy).
        OmiFreshRows(
          children: [
            _promise('lock', context.l10n.freshDataEncrypted, context.l10n.freshDataEncryptedDetail),
            _promise('code', context.l10n.freshDataOpenSource, context.l10n.freshDataOpenSourceDetail),
            _promise('trash-2', context.l10n.freshDataDelete, context.l10n.freshDataDeleteDetail),
            _promise('shield-check', context.l10n.freshDataTraining, context.l10n.freshDataTrainingDetail),
          ],
        ),
        const SizedBox(height: OmiSpacing.lg),
      ],
      footer: [
        // Which partners process data, and how, lives in the privacy policy (kept current there).
        Text.rich(
          TextSpan(
            children: [
              TextSpan(text: context.l10n.yourDataIsProtected),
              TextSpan(text: context.l10n.privacyPolicy, style: link, recognizer: _privacyRecognizer),
              TextSpan(text: context.l10n.and),
              TextSpan(text: context.l10n.termsOfService, style: link, recognizer: _termsRecognizer),
              const TextSpan(text: '.'),
            ],
          ),
          style: OmiFresh.small,
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: OmiSpacing.md),
        OmiButton(
          key: const Key('ai_consent_agree'),
          label: context.l10n.agreeAndContinue,
          expand: true,
          maxLines: null,
          onPressed: () {
            OmiHaptics.selection();
            widget.onAgree();
          },
        ),
        const SizedBox(height: OmiSpacing.xxs),
        OmiButton(
          variant: OmiButtonVariant.tertiary,
          key: const Key('ai_consent_use_different_account'),
          label: context.l10n.useDifferentAccount,
          size: OmiButtonSize.compact,
          maxLines: null, // wraps at the largest text sizes instead of cutting off
          onPressed: _useDifferentAccount,
        ),
      ],
    );
  }

  Widget _promise(String icon, String title, String detail) =>
      OmiFreshRow(leading: OmiFreshTile(icon: icon), title: title, detail: detail);
}
