import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/settings/transcription/stt_language.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/primary_language.dart';

/// Asks for the primary language (the one language setting; docs/ux-contract.md §12).
///
/// A searchable list in the shared sheet. It always closes (X, swipe, scrim tap): a user with no
/// saved language keeps the default and is asked again next session, never held on a sheet whose
/// save may not succeed (a backend fence, no network).
class LanguageSelectionDialog {
  static Future<void> show(
    BuildContext context, {
    bool forceShow = false,
    bool showSingleLanguageWarning = false,
  }) async {
    final homeProvider = Provider.of<HomeProvider>(context, listen: false);

    // A language is already set; only an explicit request reopens the picker.
    if (homeProvider.hasSetPrimaryLanguage && !forceShow) {
      return;
    }

    await showOmiSheet<void>(
      context: context,
      title: context.l10n.tellUsPrimaryLanguage,
      builder: (sheetContext) => _PrimaryLanguagePicker(
        homeProvider: homeProvider,
        showSingleLanguageWarning: showSingleLanguageWarning,
      ),
    );
  }
}

class _PrimaryLanguagePicker extends StatefulWidget {
  const _PrimaryLanguagePicker({
    required this.homeProvider,
    required this.showSingleLanguageWarning,
  });

  final HomeProvider homeProvider;
  final bool showSingleLanguageWarning;

  @override
  State<_PrimaryLanguagePicker> createState() => _PrimaryLanguagePickerState();
}

class _PrimaryLanguagePickerState extends State<_PrimaryLanguagePicker> {
  // Already ordered by popularity.
  late final List<MapEntry<String, String>> _languages = widget.homeProvider.availableLanguages.entries.toList();
  late List<MapEntry<String, String>> _filtered = _languages;
  final ScrollController _scrollController = ScrollController();

  // Preset the selected language if the user has one
  late String? _selected =
      widget.homeProvider.userPrimaryLanguage.isNotEmpty ? widget.homeProvider.userPrimaryLanguage : null;
  String? get _selectedCode =>
      primaryLanguageOption(widget.homeProvider.availableLanguages, _selected ?? '')?.value ?? _selected;
  late String? _selectedName = _selected != null ? widget.homeProvider.getLanguageName(_selected!) : null;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _scrollToSelected());
  }

  @override
  void dispose() {
    _scrollController.dispose();
    super.dispose();
  }

  void _scrollToSelected() {
    final code = _selectedCode;
    final index = _filtered.indexWhere((lang) => lang.value == code);
    if (index == -1 || !_scrollController.hasClients) return;
    _scrollController.animateTo(
      (index * 56.0).clamp(0, _scrollController.position.maxScrollExtent), // Approximate row height
      duration: OmiMotion.of(context).standard,
      curve: Curves.easeInOut,
    );
  }

  void _filter(String query) {
    setState(() {
      _filtered = _languages.where((lang) => matchesPrimaryLanguage(lang, query)).toList();
    });
  }

  Future<void> _save() async {
    final code = _selected;
    if (code == null) return;
    final successMsg = context.l10n.languageSetTo(_selectedName ?? code);
    final failMsg = context.l10n.failedToSetLanguage;
    final userProvider = Provider.of<UserProvider>(context, listen: false);
    final previous = widget.homeProvider.userPrimaryLanguage;
    final success = await widget.homeProvider.updateUserPrimaryLanguage(code, userProvider: userProvider);
    if (!mounted) return;
    if (success) {
      // Custom STT providers that follow the primary language pick up the new one.
      await SttLanguage.syncToPrimary(code, previous: previous);
      if (!mounted) return;
      Provider.of<CaptureProvider>(context, listen: false).onRecordProfileSettingChanged();
      Navigator.of(context).pop();
      AppSnackbar.showSnackbarSuccess(successMsg);
    } else {
      AppSnackbar.showSnackbarError(failMsg);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final selectedCode = _selectedCode;
    final form = Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(l10n.languageForTranscription, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
        if (widget.showSingleLanguageWarning) ...[
          const SizedBox(height: OmiSpacing.xs),
          Container(
            padding: const EdgeInsets.all(OmiSpacing.sm),
            decoration: BoxDecoration(
              color: OmiColors.surface2,
              borderRadius: OmiRadius.smAll,
              border: Border.all(color: OmiColors.border),
            ),
            child: Row(
              children: [
                Icon(Icons.info_outline, color: OmiColors.textTertiary, size: 18),
                const SizedBox(width: OmiSpacing.xs),
                Expanded(
                  child: Text(
                    l10n.singleLanguageModeInfo,
                    style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                  ),
                ),
              ],
            ),
          ),
        ],
        const SizedBox(height: OmiSpacing.sm),
        OmiSearchField(placeholder: l10n.searchLanguageHint, onChanged: _filter, onCleared: () => _filter('')),
        const SizedBox(height: OmiSpacing.xs),
        SizedBox(
          height: MediaQuery.sizeOf(context).height * 0.4,
          child: _filtered.isEmpty
              ? Center(
                  child: Text(l10n.noLanguagesFound, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
                )
              : ListView.builder(
                  controller: _scrollController,
                  itemCount: _filtered.length,
                  itemBuilder: (context, index) {
                    final language = _filtered[index];
                    final isSelected = selectedCode == language.value;
                    return ListTile(
                      title: Text(language.key, style: OmiType.body),
                      trailing: isSelected ? Icon(Icons.check_circle, color: OmiColors.textPrimary) : null,
                      selected: isSelected,
                      selectedTileColor: OmiColors.surface2,
                      shape: const RoundedRectangleBorder(borderRadius: OmiRadius.smAll),
                      onTap: () => setState(() {
                        // Tapping the selected language clears the choice.
                        if (isSelected) {
                          _selected = null;
                          _selectedName = null;
                        } else {
                          _selected = language.value;
                          _selectedName = language.key;
                        }
                      }),
                    );
                  },
                ),
        ),
        const SizedBox(height: OmiSpacing.sm),
        OmiButton(label: l10n.save, expand: true, onPressed: _selected == null ? null : _save),
        const SizedBox(height: OmiSpacing.xs),
      ],
    );
    return SingleChildScrollView(primary: false, child: form);
  }
}
