import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_groups.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/pages/settings/widgets/plans/plan_display_name.dart';
import 'package:omi/pages/settings/widgets/yearly_switch.dart';
import 'package:omi/pages/settings/settings_search_index.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/app_update/app_update_notice.dart';
import 'package:omi/pages/settings/settings_attention.dart';
import 'package:omi/pages/capture/widgets/widgets.dart' show isOmiGlassDevice, openFirmwareUpdate;
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/analytics/intercom.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_service.dart';
import 'package:omi/widgets/header_circle_button.dart';

/// The Settings sheet: Account, then eight groups (Device, Recording & Transcription, Voice,
/// Notifications & Display, Integrations, Privacy & Data, Help & About, Developer Settings), plus
/// search over every row in Settings and its pages ([settingsSearchEntries]).
///
/// Every setting is at most one tap below the sheet: a group row opens its group page
/// (settings_groups.dart), whose rows open the same pages the sheet used to open directly.
/// Developer Settings keeps only developer tools.
class SettingsDrawer extends StatefulWidget {
  const SettingsDrawer({super.key});

  @override
  State<SettingsDrawer> createState() => _SettingsDrawerState();

  /// Opens Settings; resolves when the sheet closes (callers compare settings after that).
  static Future<void> show(BuildContext context) async {
    // With two panes Settings is a step like any other: it stands beside Home, and its pages open
    // beside it. Beside iPhone Duo's strip it is a page too, since a sheet has no side rail.
    if (OmiPanes.twoPane(context) || OmiPanes.hasSideStrip(context)) {
      return await routeToPage(context, const _SettingsPage());
    }
    // Settings is a grouped list: surface1 rows on the page colour, so the sheet itself is surface0
    // (showOmiSheet paints surface1). Same shell otherwise: framework drag handle, own header with
    // a trailing close X. The surface is read on every rebuild, so switching Light/Dark from a page
    // opened here repaints the sheet too.
    return showOmiSurfaceSheet<void>(
      context: context,
      surface: () => OmiColors.surface0,
      builder: (context) => const FractionallySizedBox(heightFactor: 0.92, child: SettingsDrawer()),
    );
  }
}

class _SettingsPage extends StatelessWidget {
  const _SettingsPage();

  @override
  Widget build(BuildContext context) => Scaffold(
        backgroundColor: OmiColors.surface0,
        body: const SafeArea(bottom: false, child: SettingsDrawer()),
      );
}

class _SettingsDrawerState extends State<SettingsDrawer> {
  bool _isSearching = false;
  String _searchQuery = '';
  final _searchController = TextEditingController();
  final _searchFocusNode = FocusNode();
  late final _yearlySwitch = YearlySwitchSettingsOffer(
    onChanged: () {
      if (mounted) setState(() {});
    },
  );

  @override
  void dispose() {
    _yearlySwitch.dispose();
    _searchController.dispose();
    _searchFocusNode.dispose();
    super.dispose();
  }

  Future<void> _open(SettingsDestination destination) async {
    await openSettingsDestination(context, destination);
    // The Account row shows the name, which may have changed on the page just closed.
    if (mounted) setState(() {});
  }

  void _startSearch() {
    setState(() => _isSearching = true);
    Future.microtask(() => _searchFocusNode.requestFocus());
  }

  void _stopSearch() {
    setState(() {
      _isSearching = false;
      _searchQuery = '';
      _searchController.clear();
    });
    _searchFocusNode.unfocus();
  }

  SettingsSearchScope _searchScope(BuildContext context) => SettingsSearchScope(
        deviceConnected: context.read<DeviceProvider>().isConnected,
        supportLinks: PlatformService.isIntercomSupported,
        android: PlatformService.isAndroid,
        rememberedDevice: context.read<DeviceProvider>().hasRememberedDevice,
        supportChat: IntercomManager.instance.isIntercomEnabled,
      );

  // ---------------------------------------------------------------------------------------------
  // Rows

  /// A top-level row; [key] is the widget key a UI harness taps (`settings_account`,
  /// `settings_group_<group>`).
  Widget _row(
    SettingsDestination destination, {
    required String key,
    required FaIconData icon,
    required String title,
    String? subtitle,
    String? value,
    Widget? tag,
  }) {
    return OmiSettingsRow(
      key: ValueKey(key),
      leading: FaIcon(icon),
      title: title,
      subtitle: subtitle,
      value: value,
      trailing: tag,
      showChevron: true,
      onTap: () => _open(destination),
    );
  }

  /// Show the subscriber's actual tier on the Plan & Usage row.
  String? _planValue(UsageProvider usage) {
    final plan = usage.subscription?.subscription.plan;
    if (plan == null || !plan.isPaid) return null;
    return currentPlanDisplayName(context, usage.subscription);
  }

  /// Free readers who can still start a trial get Pocket's Upgrade row above Plan & Usage.
  bool _showUpgradeRow(UsageProvider usage) {
    final subscription = usage.subscription;
    if (subscription == null || subscription.subscription.plan.isPaid) return false;
    if (subscription.trialEligible != true) return false;
    return usage.showSubscriptionUI;
  }

  Widget _buildSettings(BuildContext context) {
    final l10n = context.l10n;
    final usage = context.watch<UsageProvider>();
    final planValue = _planValue(usage);
    final showUpgrade = _showUpgradeRow(usage);
    final yearlySwitchRow = _yearlySwitch.row(context, usage);
    final prefs = SharedPreferencesUtil();
    final name = prefs.givenName;
    final email = prefs.email;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const _UpdateRow(),
        const _FirmwareRow(),
        OmiSettingsGroup(
          children: [
            _row(
              SettingsDestination.profile,
              key: 'settings_account',
              icon: FontAwesomeIcons.solidUser,
              title: name.isEmpty ? l10n.account : name,
              subtitle: email.isEmpty ? null : email,
            ),
          ],
        ),
        const SizedBox(height: OmiSpacing.xl),
        // Plan, referrals and feedback stay one tap from the sheet (David, 2026-09-24).
        OmiSettingsGroup(
          children: [
            if (showUpgrade)
              _row(
                SettingsDestination.upgrade,
                key: 'settings_row_upgrade',
                icon: FontAwesomeIcons.crown,
                title: l10n.upgrade,
                subtitle: l10n.settingsUpgradeTrialSubtitle(7),
              ),
            // A monthly payer's way to yearly sits where a free reader's Upgrade does.
            if (yearlySwitchRow != null) yearlySwitchRow,
            _row(
              SettingsDestination.planAndUsage,
              key: 'settings_row_planAndUsage',
              icon: FontAwesomeIcons.chartLine,
              title: l10n.planAndUsage,
              value: planValue,
            ),
            _row(
              SettingsDestination.referral,
              key: 'settings_row_referral',
              icon: FontAwesomeIcons.gift,
              title: l10n.referralProgram,
              tag: SettingsTag(l10n.newTag, OmiColors.success),
            ),
          ],
        ),
        const SizedBox(height: OmiSpacing.xl),
        OmiSettingsGroup(
          children: [
            _row(
              SettingsDestination.deviceGroup,
              key: 'settings_group_device',
              icon: FontAwesomeIcons.bluetooth,
              title: l10n.device,
            ),
            _row(
              SettingsDestination.recordingGroup,
              key: 'settings_group_recording',
              icon: FontAwesomeIcons.microphone,
              title: l10n.recordingAndTranscription,
            ),
            _row(
              SettingsDestination.voice,
              key: 'settings_group_voice',
              icon: FontAwesomeIcons.volumeHigh,
              title: l10n.assistantVoiceSettingsTitle,
            ),
            _row(
              SettingsDestination.notificationsGroup,
              key: 'settings_group_notifications',
              icon: FontAwesomeIcons.solidBell,
              title: l10n.notificationsAndDisplay,
            ),
            _row(
              SettingsDestination.integrations,
              key: 'settings_group_integrations',
              icon: FontAwesomeIcons.networkWired,
              title: l10n.integrations,
              tag: SettingsTag(l10n.beta, OmiColors.textSecondary),
            ),
            _row(
              SettingsDestination.getOmiForMac,
              key: 'settings_row_get_omi_for_mac',
              icon: FontAwesomeIcons.laptop,
              title: l10n.getOmiForMac,
            ),
            _row(
              SettingsDestination.privacyGroup,
              key: 'settings_group_privacy',
              icon: FontAwesomeIcons.shield,
              title: l10n.dataAndPrivacy,
            ),
          ],
        ),
        const SizedBox(height: OmiSpacing.xl),
        // Memories and Goals left the Home tabs (David, 2026-09-29): one tap from the sheet.
        OmiSettingsGroup(
          children: [
            _row(
              SettingsDestination.memories,
              key: 'settings_row_memories',
              icon: FontAwesomeIcons.brain,
              title: l10n.memories,
            ),
            _row(
              SettingsDestination.goals,
              key: 'settings_row_goals',
              icon: FontAwesomeIcons.bullseye,
              title: l10n.goals,
            ),
            // Identifying people is a first-class job (David, 2026-12-01): one tap, not two groups deep.
            _row(
              SettingsDestination.people,
              key: 'settings_row_people',
              icon: FontAwesomeIcons.users,
              title: l10n.people,
            ),
            // The Activity page left Home (David, 2026-12-05): its log is one row here. Its orange dot is
            // what lights Home's gear for a failed summary or recording, or one kept only on this phone.
            SettingsAttentionBuilder(
              builder: (context, _, activity) => _row(
                SettingsDestination.activityLog,
                key: 'settings_row_activityLog',
                icon: FontAwesomeIcons.clockRotateLeft,
                title: l10n.activityLogTitle,
                tag: activity.failedUnseen || activity.onlyOnPhone
                    ? HeaderDot(key: const ValueKey('activity_log_attention_dot'), color: OmiColors.warning)
                    : null,
              ),
            ),
          ],
        ),
        const SizedBox(height: OmiSpacing.xl),
        OmiSettingsGroup(
          children: [
            _row(
              SettingsDestination.helpGroup,
              key: 'settings_group_help',
              icon: FontAwesomeIcons.circleQuestion,
              title: l10n.helpAndAbout,
            ),
            // Starts an Intercom support conversation as the signed-in user.
            if (IntercomManager.instance.isIntercomEnabled)
              _row(
                SettingsDestination.contactSupport,
                key: 'settings_row_contact_support',
                icon: FontAwesomeIcons.solidComments,
                title: l10n.contactSupportAction,
              ),
            if (PlatformService.isIntercomSupported)
              _row(
                SettingsDestination.feedback,
                key: 'settings_row_feedback',
                icon: FontAwesomeIcons.solidLightbulb,
                title: l10n.suggestFeature,
              ),
          ],
        ),
        const SizedBox(height: OmiSpacing.xl),
        OmiSettingsGroup(
          children: [
            _row(
              SettingsDestination.developer,
              key: 'settings_group_developer',
              icon: FontAwesomeIcons.code,
              title: l10n.developerSettings,
            ),
          ],
        ),
        const SizedBox(height: OmiSpacing.xl),
      ],
    );
  }

  Widget _buildSearchResults(BuildContext context) {
    final results = searchSettings(context.l10n, _searchQuery, _searchScope(context));
    if (results.isEmpty) {
      return OmiEmptyState(icon: Icons.search, title: context.l10n.noResultsFound);
    }
    return OmiSettingsGroup(
      children: [
        for (final entry in results)
          OmiSettingsRow(
            title: entry.title(context.l10n),
            isDestructive: entry.destination == SettingsDestination.signOut,
            onTap: () => _open(entry.destination),
          ),
      ],
    );
  }

  // ---------------------------------------------------------------------------------------------
  // Header

  Widget _buildHeader(BuildContext context) {
    final l10n = context.l10n;
    if (_isSearching) {
      // One header height (48 pt) and 20 pt left padding (OmiSpacing.lg) so opening search
      // never shifts the settings rows below it and the field aligns with the cards (#19241).
      return SizedBox(
        key: const ValueKey('search-header'),
        height: 48,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, 0, OmiSpacing.xs, 0),
          child: Row(
            children: [
              Expanded(
                child: OmiSearchField(
                  placeholder: l10n.searchSettings,
                  controller: _searchController,
                  focusNode: _searchFocusNode,
                  autofocus: true,
                  onChanged: (value) => setState(() => _searchQuery = value),
                ),
              ),
              MediaQuery.withClampedTextScaling(
                maxScaleFactor: 1.8,
                child: OmiButton.tertiary(label: l10n.cancel, size: OmiButtonSize.compact, onPressed: _stopSearch),
              ),
            ],
          ),
        ),
      );
    }
    if (OmiSideRail.shownIn(context)) {
      return OmiPageBar(
        leading: const OmiBackButton(),
        title: Text(l10n.settings),
        actions: [OmiIconButton(icon: const Icon(Icons.search), label: l10n.search, onPressed: _startSearch)],
      );
    }
    return SizedBox(
      key: const ValueKey('normal-header'),
      height: 48,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxs),
        child: Row(
          children: [
            OmiIconButton(icon: const Icon(Icons.search), label: l10n.search, onPressed: _startSearch),
            Expanded(
              child: Semantics(
                header: true,
                child: Text(
                  l10n.settings,
                  textAlign: TextAlign.center,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: OmiType.headline,
// The 48pt bar holds the title up to this scale.
                  textScaler: MediaQuery.textScalerOf(context).clamp(maxScaleFactor: 1.8),
                ),
              ),
            ),
            const OmiCloseButton(),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final motion = OmiMotion.of(context);
    return Column(
      children: [
        AnimatedSwitcher(duration: motion.quick, child: _buildHeader(context)),
        const SizedBox(height: OmiSpacing.xs),
        Expanded(
          child: SingleChildScrollView(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.lg),
            keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
            child:
                _isSearching && _searchQuery.trim().isNotEmpty ? _buildSearchResults(context) : _buildSettings(context),
          ),
        ),
      ],
    );
  }
}

/// The paired device's firmware update, beside Update Omi while one is out. It left Home's prompt slot
/// (David, 2026-12-06); the gear's accent dot points here. Nothing at all when there is no update.
class _FirmwareRow extends StatelessWidget {
  const _FirmwareRow();

  @override
  Widget build(BuildContext context) {
    final ready = context.select<DeviceProvider?, bool>((d) => d?.havingNewFirmware == true);
    if (!ready) return const SizedBox.shrink();
    final device = context.read<DeviceProvider>();
    final l10n = context.l10n;
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.xl),
      child: OmiSettingsGroup(
        children: [
          OmiSettingsRow(
            key: const ValueKey('settings_row_firmware'),
            leading: const Icon(Icons.system_update_alt_rounded),
            title: isOmiGlassDevice(device.pairedDevice) ? l10n.updateOmiGlassFirmware : l10n.updateOmiFirmware,
            trailing: const HeaderDot(),
            showChevron: true,
            onTap: () => openFirmwareUpdate(context, device),
          ),
        ],
      ),
    );
  }
}

/// Update Omi, first in Settings while a newer store version is out ([AppUpdateNotice]); opens the
/// store listing. Nothing at all when there is no update.
class _UpdateRow extends StatelessWidget {
  const _UpdateRow();

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: AppUpdateNotice.instance,
      builder: (context, _) {
        final version = AppUpdateNotice.instance.version;
        if (version == null) return const SizedBox.shrink();
        return Padding(
          padding: const EdgeInsets.only(bottom: OmiSpacing.xl),
          child: OmiSettingsGroup(
            children: [
              OmiSettingsRow(
                key: const ValueKey('settings_row_update'),
                leading: const Icon(Icons.system_update_rounded),
                title: context.l10n.updateOmi,
                subtitle: context.l10n.updateVersionReady(version),
                trailing: const HeaderDot(),
                showChevron: true,
                onTap: AppUpdateNotice.instance.openStore,
              ),
            ],
          ),
        );
      },
    );
  }
}
