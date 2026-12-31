import 'dart:async';
import 'dart:io';
import 'dart:math' as math;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';

class AuthComponent extends StatefulWidget {
  final VoidCallback onSignIn;

  /// Host tests cannot set [Platform.isIOS]; this renders the Apple button there.
  @visibleForTesting
  final bool? debugShowAppleSignIn;

  const AuthComponent({super.key, required this.onSignIn, this.debugShowAppleSignIn});

  @override
  State<AuthComponent> createState() => _AuthComponentState();
}

class _AuthComponentState extends State<AuthComponent> {
  final _buttonsTop = GlobalKey();
  late final VoidCallback _releaseFeedbackClearance;
  final _privacy = TapGestureRecognizer();
  final _terms = TapGestureRecognizer();

  @override
  void initState() {
    super.initState();
    // Sign-in errors are shown from the provider on the global navigator, so they float above the
    // buttons through the root clearance rather than a page OmiFeedbackClearance.
    final provider = context.read<AuthenticationProvider>();
    _privacy.onTap = provider.openPrivacyPolicy;
    _terms.onTap = provider.openTermsOfService;
    _releaseFeedbackClearance = OmiFeedback.claimBottomClearance(_clearSignInButtons);
  }

  @override
  void dispose() {
    _releaseFeedbackClearance();
    _privacy.dispose();
    _terms.dispose();
    super.dispose();
  }

  /// Lifts toasts above the sign-in buttons, measured when the toast is shown: text size and
  /// scrolling move them.
  double _clearSignInButtons(BuildContext context) {
    final marker = _buttonsTop.currentContext?.findRenderObject();
    if (marker is! RenderBox || !marker.attached) return 0;
    final media = MediaQuery.of(context);
    final bottom = media.size.height - media.viewPadding.bottom;
    return math.max(0, bottom - marker.localToGlobal(Offset.zero).dy);
  }

  @override
  Widget build(BuildContext context) {
    final height = MediaQuery.sizeOf(context).height;
    return Consumer<AuthenticationProvider>(
      builder: (context, provider, child) => AnnotatedRegion<SystemUiOverlayStyle>(
        value: SystemUiOverlayStyle.light,
        child: Scaffold(
          backgroundColor: OmiFresh.night,
          body: Stack(
            children: [
              // The face stays above the words: the photograph hangs from the top edge at its own shape.
              Positioned(
                top: 0,
                left: 0,
                right: 0,
                height: height * 0.78,
                child: ExcludeSemantics(
                  child: Image.asset(
                    Assets.onboarding.signin.path,
                    fit: BoxFit.cover,
                    alignment: Alignment.topCenter,
                    gaplessPlayback: true,
                  ),
                ),
              ),
              Positioned.fill(
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: LinearGradient(
                      begin: Alignment.topCenter,
                      end: Alignment.bottomCenter,
                      colors: [
                        OmiFresh.night.withValues(alpha: 0.45),
                        OmiFresh.night.withValues(alpha: 0),
                        OmiFresh.night.withValues(alpha: 0),
                        OmiFresh.night,
                      ],
                      stops: const [0, 0.14, 0.42, 0.72],
                    ),
                  ),
                ),
              ),
              SafeArea(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(OmiFreshPage.gutter, 0, OmiFreshPage.gutter, OmiSpacing.md),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      // The buttons stay pinned under the scrolling title at every text size.
                      Expanded(
                        child: Align(
                          alignment: Alignment.bottomLeft,
                          child: SingleChildScrollView(
                            reverse: true,
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                if (provider.loading)
                                  const Padding(
                                    padding: EdgeInsets.only(bottom: OmiSpacing.md),
                                    child: Align(
                                      alignment: AlignmentDirectional.centerStart,
                                      child: OmiSpinner(size: OmiSpinnerSize.small, color: OmiFresh.onNight),
                                    ),
                                  ),
                                _SignInTitle(
                                  style: TextStyle(
                                    color: OmiFresh.onNight,
                                    fontSize: 31,
                                    height: 1.2,
                                    fontFamily: OmiFresh.displayFamily(context),
                                    fontFamilyFallback: const [OmiFresh.text],
                                  ),
                                ),
                                const SizedBox(height: 22),
                              ],
                            ),
                          ),
                        ),
                      ),
                      // Labels stop growing at 2x so the buttons and the legal line fit on a small phone.
                      MediaQuery.withClampedTextScaling(maxScaleFactor: 2, child: _buttons(context, provider)),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buttons(BuildContext context, AuthenticationProvider provider) {
    final legal = OmiFresh.small.copyWith(fontSize: 11.5, color: OmiFresh.onNight.withValues(alpha: 0.6));
    const link = TextStyle(decoration: TextDecoration.underline);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // Where the sign-in buttons start; toasts float above it.
        SizedBox(key: _buttonsTop, width: double.infinity),
        if (!provider.isLocalDevProfile && (widget.debugShowAppleSignIn ?? (Platform.isIOS || Platform.isAndroid))) ...[
          _SignInButton(
            icon: const FaIcon(FontAwesomeIcons.apple, size: 22, color: OmiFresh.ink),
            label: context.l10n.signInWithApple,
            onPressed: () => provider.onAppleSignIn(widget.onSignIn),
          ),
          const SizedBox(height: 10),
        ],
        if (!provider.isLocalDevProfile)
          _SignInButton(
            icon: Image.asset(Assets.images.googleLogo.path, width: 20, height: 20),
            label: context.l10n.signInWithGoogle,
            glass: true,
            onPressed: () => provider.onGoogleSignIn(widget.onSignIn),
          ),
        // Local development sign-in. Only rendered for a local_dev build: community builds cannot
        // complete a real OAuth flow, because provider OAuth clients are bound to the official bundle
        // id and a community build is signed with a suffixed one. Never shown in a production build.
        if (provider.isLocalDevProfile)
          _SignInButton(
            label: 'Sign in (local dev)',
            glass: true,
            onPressed: () => provider.onLocalDevSignIn(widget.onSignIn),
          ),
        TextButton(
          key: const Key('sign_in_get_omi'),
          style: TextButton.styleFrom(
            foregroundColor: OmiFresh.onNight,
            minimumSize: const Size.fromHeight(kMinInteractiveDimension),
          ),
          onPressed: () {
            OmiHaptics.selection();
            unawaited(openOmiStoreFor(context, source: GetOmiDeviceClickedSource.authScreen));
          },
          child: Text(
            context.l10n.freshNoOmiGetOne,
            textAlign: TextAlign.center,
            style: OmiFresh.label.copyWith(fontSize: 14.5, height: 1.3, color: OmiFresh.onNight),
          ),
        ),
        Text.rich(
          TextSpan(
            style: legal,
            children: [
              TextSpan(text: context.l10n.byContinuingAgree),
              TextSpan(text: context.l10n.privacyPolicy, style: link, recognizer: _privacy),
              const TextSpan(text: ' & '),
              TextSpan(text: context.l10n.termsOfUse, style: link, recognizer: _terms),
              const TextSpan(text: '.'),
            ],
          ),
          textAlign: TextAlign.center,
        ),
      ],
    );
  }
}

/// White, or glass over the photograph. Both keep space above and below a wrapped label.
class _SignInButton extends StatelessWidget {
  const _SignInButton({this.icon, required this.label, required this.onPressed, this.glass = false});

  final Widget? icon;
  final String label;
  final VoidCallback onPressed;
  final bool glass;

  @override
  Widget build(BuildContext context) => ElevatedButton(
        onPressed: () {
          OmiHaptics.selection();
          onPressed();
        },
        style: ElevatedButton.styleFrom(
          elevation: 0,
          minimumSize: const Size.fromHeight(54),
          backgroundColor: glass ? OmiFresh.nightGlass : OmiFresh.onNight,
          foregroundColor: glass ? OmiFresh.onNight : OmiFresh.ink,
          shape: const StadiumBorder(),
          side: glass ? const BorderSide(color: OmiFresh.nightEdge) : null,
        ),
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: OmiSpacing.sm),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              if (icon != null) ...[ExcludeSemantics(child: icon), const SizedBox(width: 10)],
              Flexible(
                child: Text(
                  label,
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    fontFamily: OmiFresh.text,
                    fontSize: 16.5,
                    fontWeight: FontWeight.w600,
                    letterSpacing: -0.15,
                  ),
                ),
              ),
            ],
          ),
        ),
      );
}

class _SignInTitle extends StatelessWidget {
  const _SignInTitle({required this.style});

  final TextStyle style;

  @override
  Widget build(BuildContext context) {
    final title = context.l10n.speakTranscribeSummarize;
    return LayoutBuilder(
      builder: (context, constraints) {
        // A fixed 1.5x cap still splits long translations on narrow phones.
        final painter = TextPainter(
          text: TextSpan(text: title, style: DefaultTextStyle.of(context).style.merge(style)),
          textDirection: Directionality.of(context),
          locale: Localizations.localeOf(context),
        )..layout();
        final wordWidth = painter.minIntrinsicWidth;
        painter.dispose();
        // Leave one logical pixel for rounding when Flutter shapes the scaled text.
        final maxScale =
            wordWidth > 0 && constraints.maxWidth > 1 ? math.min(1.5, (constraints.maxWidth - 1) / wordWidth) : 1.5;
        return Text(
          title,
          style: style,
          textScaler: MediaQuery.textScalerOf(context).clamp(maxScaleFactor: maxScale),
        );
      },
    );
  }
}
