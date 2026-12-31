import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/services/onboarding_sync_runtime.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

class _SourceOption {
  final String label;
  final FaIconData icon;

  /// In the omi.me look: the brand's own colour, or a line icon for what is not a brand.
  final Color brand;
  final String? line;

  const _SourceOption(this.label, this.icon, {this.brand = OmiFresh.ink, this.line});
}

class FoundOmiWidget extends StatefulWidget {
  final Function goNext;
  @visibleForTesting
  final Future<bool> Function(String source)? saveSource;

  const FoundOmiWidget({super.key, required this.goNext, this.saveSource});

  @override
  State<FoundOmiWidget> createState() => _FoundOmiWidgetState();
}

class _FoundOmiWidgetState extends State<FoundOmiWidget> {
  String? _selectedSource;
  bool _saving = false;
  final TextEditingController _otherController = TextEditingController();

  List<_SourceOption> _getSources(BuildContext context) {
    return [
      _SourceOption(context.l10n.tiktok, FontAwesomeIcons.tiktok),
      _SourceOption(context.l10n.youtube, FontAwesomeIcons.youtube, brand: OmiFresh.youtube),
      _SourceOption(context.l10n.instagram, FontAwesomeIcons.instagram, brand: OmiFresh.instagram),
      _SourceOption(context.l10n.xTwitter, FontAwesomeIcons.xTwitter),
      _SourceOption(context.l10n.reddit, FontAwesomeIcons.reddit, brand: OmiFresh.reddit),
      _SourceOption(context.l10n.linkedIn, FontAwesomeIcons.linkedin, brand: OmiFresh.linkedIn),
      _SourceOption(context.l10n.friendWordOfMouth, FontAwesomeIcons.userGroup, line: 'users'),
      _SourceOption(context.l10n.coworker, FontAwesomeIcons.briefcase, line: 'briefcase'),
      _SourceOption(context.l10n.event, FontAwesomeIcons.calendarDay, line: 'calendar'),
      _SourceOption(context.l10n.appStore, FontAwesomeIcons.appStore, brand: OmiFresh.appStore),
      _SourceOption(context.l10n.googleSearch, FontAwesomeIcons.google, brand: OmiFresh.google),
      _SourceOption(context.l10n.otherSource, FontAwesomeIcons.ellipsis, line: 'plus'),
    ];
  }

  bool get _canContinue {
    if (_selectedSource == null) return false;
    if (_selectedSource == context.l10n.otherSource) {
      return _otherController.text.trim().isNotEmpty;
    }
    return true;
  }

  @override
  void dispose() {
    _otherController.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_saving) return;
    setState(() => _saving = true);
    FocusManager.instance.primaryFocus?.unfocus();
    final source = _selectedSource == context.l10n.otherSource ? _otherController.text.trim() : _selectedSource!;
    final saved = await (widget.saveSource?.call(source) ?? OnboardingSyncRuntime.enqueue(acquisitionSource: source));
    if (!mounted) return;
    setState(() => _saving = false);
    if (!saved) {
      OmiHaptics.error();
      OmiFeedback.error(context, context.l10n.somethingWentWrong);
      return;
    }
    SharedPreferencesUtil().foundOmiSource = source;
    PlatformManager.instance.analytics.onboardingUserAcquisitionSource(source);
    widget.goNext();
  }

  /// The survey is optional: Skip moves on without recording a source.
  void _skip() {
    if (_saving) return;
    FocusManager.instance.primaryFocus?.unfocus();
    widget.goNext();
  }

  void _pick(_SourceOption source) {
    OmiHaptics.rigid();
    setState(() {
      _selectedSource = _selectedSource == source.label ? null : source.label;
      if (_selectedSource != context.l10n.otherSource) _otherController.clear();
    });
  }

  Widget _freshPage(BuildContext context) {
    final l10n = context.l10n;
    return OmiFreshPage(
      content: [
        OmiFreshHead(kicker: l10n.freshKickerOneQuestion, title: l10n.whereDidYouHearAboutOmi),
        const SizedBox(height: OmiSpacing.xl),
        OmiFreshChipGrid(children: [
          for (final source in _getSources(context))
            OmiFreshChip(
              leading: source.line == null
                  ? FaIcon(source.icon, size: 19, color: source.brand)
                  : OmiFreshIcon(source.line!, size: 20, color: OmiFresh.muted),
              label: source.label,
              selected: _selectedSource == source.label,
              onTap: () => _pick(source),
            ),
        ]),
        if (_selectedSource == l10n.otherSource) ...[
          const SizedBox(height: 10),
          OmiFreshCard(
            selected: true,
            radius: 18,
            child: TextField(
              controller: _otherController,
              style: OmiFresh.rowTitle.copyWith(fontWeight: FontWeight.w500),
              cursorColor: OmiFresh.blue,
              decoration: InputDecoration(
                hintText: l10n.pleaseSpecify,
                hintStyle: OmiFresh.rowTitle.copyWith(fontWeight: FontWeight.w400, color: OmiFresh.faint),
                filled: false,
                border: InputBorder.none,
                enabledBorder: InputBorder.none,
                focusedBorder: InputBorder.none,
                contentPadding: const EdgeInsets.symmetric(horizontal: 18, vertical: 16),
              ),
              onChanged: (_) => setState(() {}),
            ),
          ),
        ],
        const SizedBox(height: OmiSpacing.md),
      ],
      footer: [
        OmiButton(
          key: const Key('found_omi_continue'),
          label: l10n.continueButton,
          expand: true,
          maxLines: null,
          haptic: OmiHaptic.medium,
          onPressed: _canContinue && !_saving ? _submit : null,
          isLoading: _saving,
        ),
        const SizedBox(height: 6),
        OmiButton.tertiary(
          key: const Key('found_omi_skip'),
          label: l10n.skip,
          expand: true,
          maxLines: null,
          onPressed: _saving ? null : _skip,
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    if (OmiFreshScope.of(context)) return _freshPage(context);
    final sources = _getSources(context);
    return OnboardingStep(
      card: OnboardingCard(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.xxl, OmiSpacing.xl, OmiSpacing.xxl, 0),
        content: [
          Semantics(
            header: true,
            child: Text(context.l10n.whereDidYouHearAboutOmi, style: OmiType.title1, textAlign: TextAlign.center),
          ),
          const SizedBox(height: OmiSpacing.xl),
          LayoutBuilder(builder: (context, constraints) {
            final columns = MediaQuery.textScalerOf(context).scale(1) > 1.3 || constraints.maxWidth < 280 ? 1 : 2;
            return Wrap(spacing: OmiSpacing.sm, runSpacing: OmiSpacing.sm, children: [
              for (final source in sources)
                SizedBox(
                    width: (constraints.maxWidth - OmiSpacing.sm * (columns - 1)) / columns,
                    child: _SourceTile(
                        option: source, selected: _selectedSource == source.label, onTap: () => _pick(source))),
            ]);
          }),
          if (_selectedSource == context.l10n.otherSource) ...[
            const SizedBox(height: OmiSpacing.xxs),
            Container(
              decoration: BoxDecoration(
                color: OmiColors.surface1,
                borderRadius: OmiRadius.lgAll,
                border: Border.all(color: OmiColors.border),
              ),
              child: TextField(
                controller: _otherController,
                style: OmiType.callout,
                textAlign: TextAlign.center,
                decoration: InputDecoration(
                  hintText: context.l10n.pleaseSpecify,
                  hintStyle: OmiType.callout.copyWith(color: OmiColors.textTertiary),
                  border: InputBorder.none,
                  contentPadding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xl, vertical: OmiSpacing.md),
                ),
                onChanged: (_) => setState(() {}),
              ),
            ),
          ],
        ],
        footer: [
          const SizedBox(height: OmiSpacing.sm),
          OmiButton(
            key: const Key('found_omi_continue'),
            labelStyle: OmiType.callout
                .copyWith(fontWeight: FontWeight.w600, fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily),
            label: context.l10n.continueButton,
            expand: true,
            haptic: OmiHaptic.medium,
            onPressed: _canContinue && !_saving ? _submit : null,
            isLoading: _saving,
          ),
          OmiButton(
            variant: OmiButtonVariant.tertiary,
            labelStyle: OmiType.callout
                .copyWith(fontWeight: FontWeight.w600, fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily),
            key: const Key('found_omi_skip'),
            label: context.l10n.skip,
            expand: true,
            onPressed: _saving ? null : _skip,
          ),
        ],
      ),
    );
  }
}

class _SourceTile extends StatelessWidget {
  const _SourceTile({required this.option, required this.selected, required this.onTap});

  final _SourceOption option;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final foreground = selected ? OmiColors.onAccent : OmiColors.textPrimary;
    return Semantics(
      button: true,
      selected: selected,
      child: Material(
        color: selected ? OmiColors.accent : OmiColors.surface1,
        shape: RoundedRectangleBorder(
          borderRadius: OmiRadius.pillAll,
          side: BorderSide(color: selected ? OmiColors.accent : OmiColors.border),
        ),
        child: InkWell(
          customBorder: const StadiumBorder(),
          onTap: onTap,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 48),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: OmiSpacing.sm),
              child: Row(
                children: [
                  ExcludeSemantics(child: FaIcon(option.icon, size: 18, color: foreground)),
                  const SizedBox(width: OmiSpacing.sm),
                  Expanded(
                    child: Text(
                      option.label,
                      style: OmiType.subhead.copyWith(color: foreground, fontWeight: FontWeight.w500),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
