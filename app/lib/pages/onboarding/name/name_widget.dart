import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

class NameWidget extends StatefulWidget {
  final Function goNext;

  const NameWidget({super.key, required this.goNext});

  @override
  State<NameWidget> createState() => _NameWidgetState();
}

class _NameWidgetState extends State<NameWidget> {
  late TextEditingController nameController;
  var focusNode = FocusNode();

  @override
  void initState() {
    nameController = TextEditingController(text: _prefill());
    super.initState();

    // Auto-focus the name input field after the widget is built
    // WidgetsBinding.instance.addPostFrameCallback((_) {
    //   focusNode.requestFocus();
    // });
  }

  /// The saved given name, else the first word of the account's display name, so most readers only
  /// confirm it.
  static String _prefill() {
    final given = SharedPreferencesUtil().givenName.trim();
    if (given.isNotEmpty) return given;
    try {
      final display = FirebaseAuth.instance.currentUser?.displayName?.trim() ?? '';
      return display.isEmpty ? '' : display.split(RegExp(r'\s+')).first;
    } catch (_) {
      return ''; // Firebase not set up (tests): an empty field.
    }
  }

  @override
  void dispose() {
    nameController.dispose();
    focusNode.dispose();
    super.dispose();
  }

  bool get _canContinue => nameController.text.trim().isNotEmpty;

  void _submit({bool fromKeyboard = false}) {
    if (!_canContinue) return;
    if (fromKeyboard) OmiHaptics.medium();
    FocusManager.instance.primaryFocus?.unfocus();
    AuthService.instance.updateGivenName(nameController.text.trim());
    widget.goNext();
  }

  Widget _freshPage(BuildContext context) => OmiFreshPage(
        content: [
          OmiFreshHead(kicker: context.l10n.aboutYou, title: context.l10n.whatsYourName),
          const SizedBox(height: 28),
          OmiFreshCard(
            selected: true,
            child: TextField(
              controller: nameController,
              focusNode: focusNode,
              style: OmiFresh.speech,
              cursorColor: OmiFresh.blue,
              textCapitalization: TextCapitalization.words,
              textInputAction: TextInputAction.done,
              onSubmitted: (_) => _submit(fromKeyboard: true),
              decoration: InputDecoration(
                hintText: context.l10n.enterYourName,
                hintStyle: OmiFresh.speech.copyWith(color: OmiFresh.faint),
                filled: false,
                border: InputBorder.none,
                enabledBorder: InputBorder.none,
                focusedBorder: InputBorder.none,
                contentPadding: const EdgeInsets.symmetric(horizontal: 22, vertical: 20),
              ),
              onChanged: (_) => setState(() {}),
            ),
          ),
          const SizedBox(height: OmiSpacing.md),
        ],
        footer: [
          OmiButton(
            key: const Key('onboarding_name_continue'),
            label: context.l10n.continueButton,
            expand: true,
            maxLines: null,
            haptic: OmiHaptic.medium,
            onPressed: _canContinue ? _submit : null,
          ),
        ],
      );

  @override
  Widget build(BuildContext context) {
    if (OmiFreshScope.of(context)) return _freshPage(context);
    return OnboardingStep(
      card: OnboardingCard(
        content: [
          Semantics(
            header: true,
            child: Text(context.l10n.whatsYourName, style: OmiType.title1, textAlign: TextAlign.center),
          ),
          const SizedBox(height: OmiSpacing.xxl),
          Container(
            decoration: BoxDecoration(
              color: OmiColors.surface1,
              borderRadius: OmiRadius.lgAll,
              border: Border.all(color: OmiColors.border),
            ),
            child: TextField(
              controller: nameController,
              focusNode: focusNode,
              style: OmiType.body.copyWith(fontWeight: FontWeight.w500),
              textAlign: TextAlign.center,
              textCapitalization: TextCapitalization.words,
              textInputAction: TextInputAction.done,
              onSubmitted: (_) => _submit(fromKeyboard: true),
              decoration: InputDecoration(
                hintText: context.l10n.enterYourName,
                hintStyle: OmiType.body.copyWith(color: OmiColors.textTertiary),
                border: InputBorder.none,
                contentPadding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xl, vertical: OmiSpacing.lg),
              ),
              onChanged: (value) {
                setState(() {}); // Trigger rebuild to update button state
              },
            ),
          ),
        ],
        footer: [
          const SizedBox(height: OmiSpacing.xxl),
          OmiButton(
            key: const Key('onboarding_name_continue'),
            label: context.l10n.continueButton,
            expand: true,
            haptic: OmiHaptic.medium,
            onPressed: _canContinue ? _submit : null,
          ),
        ],
      ),
    );
  }
}
