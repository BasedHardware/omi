import 'dart:async';

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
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
    final linkStyle = OmiType.footnote.copyWith(color: OmiColors.textPrimary, decoration: TextDecoration.underline);
    return OnboardingStep(
      card: OnboardingCard(
        crossAxisAlignment: CrossAxisAlignment.start,
        content: [
          Semantics(header: true, child: Text(context.l10n.consentPromisesTitle, style: OmiType.title1)),
          const SizedBox(height: OmiSpacing.lg),
          // Plain promises first; each one is true today (confirmed by product before shipping copy).
          _Promise(icon: FontAwesomeIcons.lock, text: context.l10n.consentPromiseEncrypted),
          _Promise(icon: FontAwesomeIcons.code, text: context.l10n.consentPromiseOpenSource),
          _Promise(icon: FontAwesomeIcons.trashCan, text: context.l10n.consentPromiseDeleteAnytime),
          _Promise(icon: FontAwesomeIcons.ban, text: context.l10n.consentPromiseNoTraining),
          const SizedBox(height: OmiSpacing.sm),
          // Which partners process data, and how, lives in the privacy policy (kept current there).
          RichText(
            text: TextSpan(
              style: OmiType.footnote.copyWith(color: OmiColors.textSecondary, height: 1.4),
              children: [
                TextSpan(text: context.l10n.yourDataIsProtected),
                TextSpan(text: context.l10n.privacyPolicy, style: linkStyle, recognizer: _privacyRecognizer),
                TextSpan(text: context.l10n.and),
                TextSpan(text: context.l10n.termsOfService, style: linkStyle, recognizer: _termsRecognizer),
                const TextSpan(text: '.'),
              ],
            ),
          ),
        ],
        footer: [
          const SizedBox(height: OmiSpacing.xl),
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
          // Rarely needed (signed in with the wrong account), so it stays small and quiet.
          OmiButton(
            variant: OmiButtonVariant.tertiary,
            key: const Key('ai_consent_use_different_account'),
            label: context.l10n.useDifferentAccount,
            size: OmiButtonSize.compact,
            labelStyle: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
            maxLines: null, // wraps at the largest text sizes instead of cutting off
            onPressed: _useDifferentAccount,
          ),
        ],
      ),
    );
  }
}

/// One plain-language promise on the consent step: an icon and one sentence.
class _Promise extends StatelessWidget {
  const _Promise({required this.icon, required this.text});

  final FaIconData icon;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.sm),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: 32,
            height: 32,
            alignment: Alignment.center,
            decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.mdAll),
            child: FaIcon(icon, size: 14, color: OmiColors.textPrimary),
          ),
          const SizedBox(width: OmiSpacing.sm),
          Expanded(
            child: Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(text, style: OmiType.subhead.copyWith(height: 1.35)),
            ),
          ),
        ],
      ),
    );
  }
}
