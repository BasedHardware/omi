import 'dart:async';

import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart' show openAppSettings;
import 'package:provider/provider.dart';

import 'package:omi/pages/onboarding/permissions/onboarding_permissions_source.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Connect-first onboarding: notifications and location on one screen, each with what it is for.
/// Continue brings up the system's own question for each one that can still be asked, one after the
/// other. If one is off after that, the screen says so once, with the way to Settings and the way on:
/// a refusal never holds the reader (docs/ux-contract.md §15). Nothing to ask: the screen never shows.
class FreshPermissionsStep extends StatefulWidget {
  const FreshPermissionsStep({
    super.key,
    required this.goNext,
    this.stay = false,
    this.source,
    this.openSettings = openAppSettings,
  });

  final VoidCallback goNext;

  /// The reader came back here: the screen shows although both are allowed.
  final bool stay;

  /// Tests replace the platform.
  final OnboardingPermissionsSource? source;
  final Future<bool> Function() openSettings;

  @override
  State<FreshPermissionsStep> createState() => _FreshPermissionsStepState();
}

class _FreshPermissionsStepState extends State<FreshPermissionsStep> with WidgetsBindingObserver {
  static const _asked = [OnboardingPermission.notifications, OnboardingPermission.location];

  late final OnboardingPermissionsSource _source = resolveOnboardingPermissionsSource(context, widget.source);
  Map<OnboardingPermission, OmiPermissionStatus>? _status;
  bool _asking = false;

  /// The system's questions were answered; what is still off is shown.
  bool _answered = false;
  bool _left = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    unawaited(_open());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Back from Settings.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && _answered && !_asking) {
      unawaited(_read(leaveWhenAllowed: true, celebrateOnGrant: true));
    }
  }

  Future<void> _open() async {
    await _read(leaveWhenAllowed: !widget.stay);
    if (!mounted || _left || widget.stay) return;
    // Both were refused for good before: nothing left to ask, so it opens on the way to Settings.
    if (!_status!.values.contains(OmiPermissionStatus.askable)) setState(() => _answered = true);
  }

  Future<void> _read({required bool leaveWhenAllowed, bool celebrateOnGrant = false}) async {
    final status = <OnboardingPermission, OmiPermissionStatus>{};
    for (final permission in _asked) {
      try {
        status[permission] = await _source.status(permission);
      } catch (_) {
        status[permission] = OmiPermissionStatus.askable;
      }
    }
    if (!mounted) return;
    if (leaveWhenAllowed && status.values.every((status) => status == OmiPermissionStatus.granted)) {
      if (celebrateOnGrant) unawaited(OmiHaptics.success());
      return _next();
    }
    setState(() => _status = status);
  }

  void _next() {
    if (_left || !mounted) return;
    _left = true;
    widget.goNext();
  }

  Future<void> _continue() async {
    if (_asking) return;
    setState(() => _asking = true);
    for (final permission in _asked) {
      if (_status?[permission] != OmiPermissionStatus.askable) continue;
      try {
        await _source.request(permission);
      } catch (_) {} // omi-ux-allow: silent-catch -- the status read below shows it as off
    }
    if (!mounted) return;
    await _read(leaveWhenAllowed: true, celebrateOnGrant: true);
    if (!mounted || _left) return;
    setState(() {
      _asking = false;
      _answered = true;
    });
  }

  bool _on(OnboardingPermission permission) => _status?[permission] == OmiPermissionStatus.granted;

  @override
  Widget build(BuildContext context) {
    // Reading takes a frame or two; an empty page, not a flash of one that may be skipped.
    if (_status == null) return const OmiFreshPage(aura: OmiAura.top, content: []);
    return _answered && !_asking ? _off(context) : _ask(context);
  }

  Widget _ask(BuildContext context) {
    final l10n = context.l10n;
    final iPhone = Theme.of(context).platform == TargetPlatform.iOS;
    // The reminder is a notification, so it is promised where notifications are asked for.
    final trialReminder = context.watch<UsageProvider?>()?.subscription?.subscription.trialReminderComes() ?? false;
    return OmiFreshPage(
      aura: OmiAura.top,
      content: [
        OmiFreshHead(
          kicker: l10n.freshKickerImportant,
          title: l10n.freshPermissionsTitle,
          body: trialReminder ? l10n.freshTrialReminder : null,
        ),
        const SizedBox(height: OmiSpacing.xl),
        _PermissionCard(
          icon: 'bell',
          title: l10n.notifications,
          example: _Example(
            leading: const _AppIcon(),
            title: _appName,
            detail: l10n.freshSampleNotification,
          ),
        ),
        const SizedBox(height: 14),
        _PermissionCard(
          icon: 'map-pin',
          title: l10n.location,
          example: _Example(
            leading: const OmiFreshIcon('calendar', size: 22, color: OmiFresh.muted),
            title: l10n.freshSamplePlace,
            detail: l10n.freshSamplePlaceDetail,
          ),
        ),
        const SizedBox(height: OmiSpacing.md),
      ],
      footer: [
        Text(
          iPhone ? l10n.freshPermissionsNoteIphone : l10n.freshPermissionsNotePhone,
          style: OmiFresh.rowDetail,
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: OmiSpacing.md),
        OmiButton(
          key: const Key('onboarding_permissions_continue'),
          label: l10n.continueButton,
          expand: true,
          maxLines: null,
          haptic: OmiHaptic.medium,
          isLoading: _asking,
          onPressed: _continue,
        ),
      ],
    );
  }

  Widget _off(BuildContext context) {
    final l10n = context.l10n;
    final notificationsOff = !_on(OnboardingPermission.notifications);
    return OmiFreshPage(
      aura: OmiAura.top,
      content: [
        OmiFreshHead(
          kicker: l10n.freshKickerImportant,
          titleKey: const Key('onboarding_permissions_off'),
          title: notificationsOff ? l10n.freshNotificationsOffTitle : l10n.freshLocationOffTitle,
          body: notificationsOff ? l10n.freshNotificationsOffBody : l10n.freshLocationOffBody,
        ),
        const SizedBox(height: 28),
        OmiFreshRows(children: [
          _StatusRow(icon: 'bell', title: l10n.notifications, on: _on(OnboardingPermission.notifications)),
          _StatusRow(icon: 'map-pin', title: l10n.location, on: _on(OnboardingPermission.location)),
        ]),
        const SizedBox(height: OmiSpacing.md),
      ],
      footer: [
        OmiButton(
          key: const Key('onboarding_permissions_settings'),
          label: l10n.openSettings,
          expand: true,
          maxLines: null,
          onPressed: () => unawaited(widget.openSettings()),
        ),
        const SizedBox(height: 6),
        OmiButton.tertiary(
          key: const Key('onboarding_permissions_without'),
          label: l10n.freshContinueWithout,
          expand: true,
          maxLines: null,
          onPressed: _next,
        ),
      ],
    );
  }
}

/// A brand name, not translated.
const _appName = 'Omi';

/// One permission: its name and an example of what it gives.
class _PermissionCard extends StatelessWidget {
  const _PermissionCard({required this.icon, required this.title, required this.example});

  final String icon;
  final String title;
  final Widget example;

  @override
  Widget build(BuildContext context) => OmiFreshCard(
        padding: const EdgeInsets.all(OmiSpacing.md),
        child: Column(
          children: [
            Row(
              children: [
                OmiFreshTile(icon: icon, selected: true),
                const SizedBox(width: 14),
                Expanded(child: Text(title, style: OmiFresh.rowTitle)),
                const ExcludeSemantics(child: _On()),
              ],
            ),
            const SizedBox(height: 14),
            ExcludeSemantics(child: example),
          ],
        ),
      );
}

/// A picture of a switch that is on, not a control: the system asks.
class _On extends StatelessWidget {
  const _On();

  @override
  Widget build(BuildContext context) => Container(
        width: 52,
        height: 32,
        padding: const EdgeInsets.all(3),
        alignment: AlignmentDirectional.centerEnd,
        decoration: const BoxDecoration(color: OmiFresh.blue, borderRadius: OmiRadius.pillAll),
        child: const DecoratedBox(
          decoration: BoxDecoration(shape: BoxShape.circle, color: Colors.white),
          child: SizedBox.square(dimension: 26),
        ),
      );
}

class _Example extends StatelessWidget {
  const _Example({required this.leading, required this.title, required this.detail});

  final Widget leading;
  final String title;
  final String detail;

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.all(OmiSpacing.sm),
        decoration: const BoxDecoration(color: OmiFresh.tile, borderRadius: OmiRadius.lgAll),
        child: Row(
          children: [
            SizedBox(width: 36, child: Center(child: leading)),
            const SizedBox(width: OmiSpacing.sm),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: OmiFresh.label),
                  const SizedBox(height: 1),
                  Text(detail, style: OmiFresh.rowDetail),
                ],
              ),
            ),
          ],
        ),
      );
}

class _AppIcon extends StatelessWidget {
  const _AppIcon();

  @override
  Widget build(BuildContext context) => SizedBox.square(
        dimension: 36,
        child: DecoratedBox(
          decoration: const BoxDecoration(color: OmiFresh.ink, borderRadius: OmiRadius.mdAll),
          child: Center(
            child: MediaQuery.withNoTextScaling(
              child: Text(
                _appName.toLowerCase(),
                style: OmiFresh.label.copyWith(color: Colors.white),
              ),
            ),
          ),
        ),
      );
}

class _StatusRow extends StatelessWidget {
  const _StatusRow({required this.icon, required this.title, required this.on});

  final String icon;
  final String title;
  final bool on;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return OmiFreshRow(
      leading: OmiFreshTile(icon: icon, selected: on),
      title: title,
      detail: on ? l10n.on : l10n.freshTurnOnInSettings,
      trailing:
          on ? const OmiFreshCheck(on: true) : Text(l10n.off, style: OmiFresh.label.copyWith(color: OmiFresh.danger)),
    );
  }
}
