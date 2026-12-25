import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/app_localizations_helper.dart';

/// The app store's filter sheet: authorship, rating, category, sort and capability filters, with
/// Reset and Apply at the bottom.
///
/// Present it with [FilterBottomSheet.show]; the sheet shell owns the handle, title and close X.
class FilterBottomSheet extends StatefulWidget {
  const FilterBottomSheet({super.key});

  static Future<void> show(BuildContext context) {
    return showOmiSheet<void>(
      context: context,
      title: AppLocalizations.of(context).filters,
      padding: EdgeInsets.zero,
      builder: (context) => const FilterBottomSheet(),
    );
  }

  @override
  State<FilterBottomSheet> createState() => _FilterBottomSheetState();
}

class _FilterBottomSheetState extends State<FilterBottomSheet> {
  late final _draft = Map<String, dynamic>.of(context.read<AppProvider>().filters);

  void _toggle(String group, Object value) {
    setState(() {
      if (_draft[group] == value) {
        _draft.remove(group);
      } else {
        _draft[group] = value;
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: MediaQuery.sizeOf(context).height * 0.75,
      child: Consumer<AppProvider>(
        builder: (context, provider, child) {
          return Column(
            children: [
              // Content
              Expanded(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, OmiSpacing.xs, OmiSpacing.lg, OmiSpacing.xl),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      // Apps
                      _buildSectionTitle(AppLocalizations.of(context).apps),
                      const SizedBox(height: OmiSpacing.xs),
                      _buildAuthorshipChip(context),

                      const SizedBox(height: OmiSpacing.xl),

                      // Rating
                      _buildSectionTitle(AppLocalizations.of(context).rating),
                      const SizedBox(height: OmiSpacing.sm),
                      _buildRatingSelector(),

                      const SizedBox(height: OmiSpacing.xl),

                      // Categories (hidden while the catalog offers none)
                      if (provider.categories.isNotEmpty) ...[
                        _buildSectionTitle(AppLocalizations.of(context).categories),
                        const SizedBox(height: OmiSpacing.xs),
                        _buildCategoryChips(context, provider),
                        const SizedBox(height: OmiSpacing.xl),
                      ],

                      // Sort Options
                      _buildSectionTitle(AppLocalizations.of(context).sortBy),
                      const SizedBox(height: OmiSpacing.sm),
                      _buildSortOptions(context),

                      // Capabilities (hidden while the catalog offers none)
                      if (provider.capabilities.isNotEmpty) ...[
                        const SizedBox(height: OmiSpacing.xl),
                        _buildSectionTitle(AppLocalizations.of(context).capabilities),
                        const SizedBox(height: OmiSpacing.xs),
                        _buildCapabilities(context, provider),
                      ],
                    ],
                  ),
                ),
              ),

              // Bottom buttons
              Container(
                padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, OmiSpacing.md, OmiSpacing.lg, OmiSpacing.xs),
                decoration: BoxDecoration(
                  border: Border(top: BorderSide(color: OmiColors.border, width: 1)),
                ),
                child: Row(
                  children: [
                    Expanded(
                      child: OmiButton.secondary(
                        key: const ValueKey('filter_sheet_reset_button'),
                        label: AppLocalizations.of(context).resetFilters,
                        expand: true,
                        maxLines: 2,
                        onPressed: () {
                          provider.filters = {};
                          PlatformManager.instance.analytics.appsClearFilters();
                          Navigator.of(context).pop();
                          Future.microtask(() => provider.applyFilters());
                        },
                      ),
                    ),
                    const SizedBox(width: OmiSpacing.md),
                    Expanded(
                      child: OmiButton(
                        key: const ValueKey('filter_sheet_apply_button'),
                        label: AppLocalizations.of(context).applyFilters,
                        expand: true,
                        maxLines: 2,
                        onPressed: () {
                          provider.filters = Map.of(_draft);
                          Navigator.of(context).pop();
                          Future.microtask(() => provider.applyFilters());
                        },
                      ),
                    ),
                  ],
                ),
              ),
            ],
          );
        },
      ),
    );
  }

  Widget _buildSectionTitle(String title) {
    return Text(title, style: OmiType.headline);
  }

  Widget _buildRatingSelector() {
    final ratings = ['1', '2', '3', '4', '5'];

    return Row(
      children: ratings.map((rating) {
        final filterKey = '$rating+ Stars';
        final isSelected = _draft['Rating'] == filterKey;

        return Expanded(
          child: GestureDetector(
            onTap: () {
              _toggle('Rating', filterKey);
              PlatformManager.instance.analytics.appsRatingFilter(
                filterKey,
                _draft['Rating'] == filterKey,
              );
            },
            child: Container(
              margin: const EdgeInsets.only(right: OmiSpacing.xs),
              padding: const EdgeInsets.symmetric(vertical: OmiSpacing.sm),
              decoration: BoxDecoration(
                color: isSelected ? OmiColors.textPrimary.withValues(alpha: 0.22) : OmiColors.surface2,
                borderRadius: OmiRadius.smAll,
              ),
              child: Center(
                child: Text(
                  '$rating+',
                  style: OmiType.callout.copyWith(
                    fontWeight: FontWeight.w600,
                    color: isSelected ? OmiColors.textPrimary : OmiColors.textSecondary,
                  ),
                ),
              ),
            ),
          ),
        );
      }).toList(),
    );
  }

  Widget _buildAuthorshipChip(BuildContext context) {
    final isSelected = _draft['Apps'] == 'My Apps';

    return Wrap(
      spacing: 8,
      runSpacing: 8,
      children: [
        GestureDetector(
          onTap: () {
            _toggle('Apps', 'My Apps');
            PlatformManager.instance.analytics.appsTypeFilter('My Apps', !isSelected);
          },
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: OmiSpacing.xxs),
            decoration: BoxDecoration(
              color: isSelected ? OmiColors.textPrimary.withValues(alpha: 0.22) : OmiColors.surface2,
              borderRadius: OmiRadius.pillAll,
            ),
            child: Text(
              AppLocalizations.of(context).myApps,
              style: OmiType.footnote.copyWith(
                fontWeight: FontWeight.w500,
                color: isSelected ? OmiColors.textPrimary : OmiColors.textSecondary,
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildCategoryChips(BuildContext context, AppProvider provider) {
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      children: provider.categories.map((category) {
        final isSelected = _draft['Category'] == category;

        return GestureDetector(
          onTap: () {
            _toggle('Category', category);
            PlatformManager.instance.analytics.appsCategoryFilter(
              category.title,
              _draft['Category'] == category,
            );
          },
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: OmiSpacing.xxs),
            decoration: BoxDecoration(
              color: isSelected ? OmiColors.textPrimary.withValues(alpha: 0.22) : OmiColors.surface2,
              borderRadius: OmiRadius.pillAll,
            ),
            child: Text(
              category.getLocalizedTitle(context),
              style: OmiType.footnote.copyWith(
                fontWeight: FontWeight.w500,
                color: isSelected ? OmiColors.textPrimary : OmiColors.textSecondary,
              ),
            ),
          ),
        );
      }).toList(),
    );
  }

  Widget _buildSortOptions(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final sortOptions = [
      {'label': 'A-Z', 'key': 'A-Z'},
      {'label': 'Z-A', 'key': 'Z-A'},
      {'label': l10n.highestRating, 'key': 'Highest Rating'},
      {'label': l10n.lowestRating, 'key': 'Lowest Rating'},
      {'label': l10n.mostInstalls, 'key': 'Most Installs'},
    ];

    return Column(
      children: sortOptions.map((option) {
        final isSelected = _draft['Sort'] == option['key']!;

        return Container(
          margin: const EdgeInsets.only(bottom: OmiSpacing.xs),
          child: GestureDetector(
            onTap: () {
              _toggle('Sort', option['key']!);
              PlatformManager.instance.analytics.appsSortFilter(
                option['key']!,
                _draft['Sort'] == option['key']!,
              );
            },
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
              decoration: BoxDecoration(
                color: OmiColors.surface1.withValues(alpha: 0.5),
                borderRadius: OmiRadius.mdAll,
                border: isSelected ? Border.all(color: OmiColors.textPrimary, width: 2) : null,
              ),
              child: Row(
                children: [
                  Container(
                    width: 20,
                    height: 20,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: isSelected ? OmiColors.textPrimary : Colors.transparent,
                      border: Border.all(color: isSelected ? OmiColors.textPrimary : OmiColors.textTertiary, width: 2),
                    ),
                    child: isSelected ? Icon(Icons.check, size: 12, color: OmiColors.onAccent) : null,
                  ),
                  const SizedBox(width: OmiSpacing.sm),
                  Expanded(
                    child: Text(
                      option['label']!,
                      style: OmiType.callout.copyWith(
                        color: isSelected ? OmiColors.textPrimary : OmiColors.textSecondary,
                        fontWeight: isSelected ? FontWeight.w500 : FontWeight.normal,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      }).toList(),
    );
  }

  Widget _buildCapabilities(BuildContext context, AppProvider provider) {
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      children: provider.capabilities.map((capability) {
        final isSelected = _draft['Capabilities'] == capability;

        return GestureDetector(
          onTap: () {
            _toggle('Capabilities', capability);
            PlatformManager.instance.analytics.appsCapabilityFilter(
              capability.title,
              _draft['Capabilities'] == capability,
            );
          },
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: OmiSpacing.xxs),
            decoration: BoxDecoration(
              color: isSelected ? OmiColors.textPrimary.withValues(alpha: 0.22) : OmiColors.surface2,
              borderRadius: OmiRadius.pillAll,
            ),
            child: Text(
              capability.getLocalizedTitle(context),
              style: OmiType.footnote.copyWith(
                fontWeight: FontWeight.w500,
                color: isSelected ? OmiColors.textPrimary : OmiColors.textSecondary,
              ),
            ),
          ),
        );
      }).toList(),
    );
  }
}
