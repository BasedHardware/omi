import 'dart:async';

import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:geolocator/geolocator.dart';
import 'package:permission_handler/permission_handler.dart' show openAppSettings;

import 'package:omi/pages/onboarding/permissions/onboarding_permissions_source.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// One first-run permission on its own screen: a picture of what it is for, one promise, and the
/// system ask behind a single button. Shown only while the permission can still be asked; an
/// allowed one passes straight through, a blocked one offers Settings. Whatever the reader picks,
/// the flow moves on (docs/ux-contract.md §15).
class PermissionPrimingStep extends StatefulWidget {
  const PermissionPrimingStep(
      {super.key, required this.permission, required this.goNext, this.source, this.stay = false});

  final OnboardingPermission permission;
  final VoidCallback goNext;

  /// Defaults to the platform source over the ambient onboarding provider; tests pass a fake.
  final OnboardingPermissionsSource? source;

  /// The reader came back here: the page shows although the permission is allowed.
  final bool stay;

  @override
  State<PermissionPrimingStep> createState() => _PermissionPrimingStepState();
}

class _PermissionPrimingStepState extends State<PermissionPrimingStep> with WidgetsBindingObserver {
  late final OnboardingPermissionsSource _source = resolveOnboardingPermissionsSource(context, widget.source);
  OmiPermissionStatus? _status;
  bool _asking = false;
  bool _left = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    unawaited(_read());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Back from the phone's Location switch: read again.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && _status == OmiPermissionStatus.serviceOff) unawaited(_read());
  }

  Future<void> _read() async {
    OmiPermissionStatus status;
    try {
      status = await _source.status(widget.permission);
    } catch (_) {
      status = OmiPermissionStatus.askable;
    }
    if (!mounted) return;
    // Already allowed: nothing to ask, so the screen never shows.
    if (status == OmiPermissionStatus.granted && !widget.stay) return _next();
    setState(() => _status = status);
  }

  void _next() {
    if (_left || !mounted) return;
    _left = true;
    widget.goNext();
  }

  Future<void> _allow() async {
    if (_asking) return;
    if (_status == OmiPermissionStatus.granted) return _next();
    if (_status == OmiPermissionStatus.serviceOff) {
      // The phone's Location switch, not Omi's settings page. The reader stays to turn it on.
      try {
        await Geolocator.openLocationSettings();
      } catch (e) {
        // omi-ux-allow: silent-catch -- the button stays to retry, and Not now moves on
        Logger.debug('Opening location settings failed: $e');
      }
      return;
    }
    final askingPermission = _status == OmiPermissionStatus.askable;
    setState(() => _asking = true);
    final ask = askingPermission ? _source.request(widget.permission) : openAppSettings();
    // A failed ask never keeps the reader here: it moves on like a refusal.
    await Future<void>.value(ask).onError((e, _) {
      Logger.debug('Permission priming ask failed for ${widget.permission.name}: $e');
    });
    if (askingPermission && mounted) {
      try {
        if (await _source.status(widget.permission) == OmiPermissionStatus.granted) {
          unawaited(OmiHaptics.success());
        }
      } catch (_) {} // omi-ux-allow: silent-catch -- status check is only for confirmation haptic
    }
    _next();
  }

  @override
  Widget build(BuildContext context) {
    final status = _status;
    // Reading the status takes a frame or two; show nothing rather than flash a screen that may skip.
    if (status == null) return const SizedBox.shrink();
    final l10n = context.l10n;
    final copy = _copy(context);
    final granted = status == OmiPermissionStatus.granted;
    final canAsk = status == OmiPermissionStatus.askable || granted;
    final cta = granted ? l10n.continueButton : (canAsk ? copy.cta : l10n.openSettings);
    if (OmiFreshScope.of(context)) {
      return OmiFreshPage(
        aura: OmiAura.top,
        content: [
          OmiFreshHead(kicker: l10n.freshKickerImportant, title: copy.title, body: copy.body),
          if (!canAsk) ...[
            const SizedBox(height: OmiSpacing.md),
            Text(l10n.permissionPrimingBlocked, style: OmiFresh.rowDetail),
          ],
          const SizedBox(height: OmiSpacing.xl),
        ],
        footer: [
          OmiButton(
            key: Key('permission_priming_allow_${widget.permission.name}'),
            label: cta,
            expand: true,
            maxLines: null,
            haptic: OmiHaptic.medium,
            isLoading: _asking,
            onPressed: _allow,
          ),
          if (!granted) ...[
            const SizedBox(height: 6),
            OmiButton.tertiary(
              key: Key('permission_priming_not_now_${widget.permission.name}'),
              label: l10n.notNow,
              expand: true,
              maxLines: null,
              onPressed: _next,
            ),
          ],
        ],
      );
    }
    final actions = [
      const SizedBox(height: OmiSpacing.xl),
      // Labels stay at the reader's size and wrap; a word wider than the button breaks inside itself.
      OmiButton(
        key: Key('permission_priming_allow_${widget.permission.name}'),
        label: cta,
        expand: true,
        maxLines: null,
        haptic: OmiHaptic.medium,
        isLoading: _asking,
        onPressed: _allow,
      ),
      const SizedBox(height: OmiSpacing.xxs),
      OmiButton.tertiary(
        key: Key('permission_priming_not_now_${widget.permission.name}'),
        label: l10n.notNow,
        expand: true,
        maxLines: null,
        onPressed: _next,
      ),
    ];
    // At the accessibility text sizes the buttons scroll with the copy instead of pinning under it,
    // so the title and body keep room on a small phone and every line stays reachable.
    final scrollActions = MediaQuery.textScalerOf(context).scale(1) > 2;
    return OnboardingStep(
      card: OnboardingCard(
        crossAxisAlignment: CrossAxisAlignment.start,
        content: [
          _Hero(child: copy.illustration),
          const SizedBox(height: OmiSpacing.xl),
          Semantics(header: true, child: Text(copy.title, style: OmiType.title1)),
          const SizedBox(height: OmiSpacing.xs),
          Text(copy.body, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, height: 1.45)),
          if (!canAsk) ...[
            const SizedBox(height: OmiSpacing.sm),
            Text(l10n.permissionPrimingBlocked, style: OmiType.footnote.copyWith(color: OmiColors.warning)),
          ],
          if (scrollActions) ...actions,
        ],
        footer: scrollActions ? const [] : actions,
      ),
    );
  }

  _PrimingCopy _copy(BuildContext context) {
    final l10n = context.l10n;
    return switch (widget.permission) {
      OnboardingPermission.notifications => _PrimingCopy(
          title: l10n.permissionPrimingNotificationsTitle,
          body: l10n.permissionPrimingNotificationsBody,
          cta: l10n.permissionPrimingNotificationsCta,
          illustration: _NotificationPreview(sample: l10n.permissionPrimingNotificationsSample),
        ),
      OnboardingPermission.location => _PrimingCopy(
          title: l10n.permissionPrimingLocationTitle,
          body: l10n.permissionPrimingLocationBody,
          cta: l10n.permissionPrimingLocationCta,
          illustration: _PlacePreview(label: l10n.permissionPrimingLocationSample),
        ),
      OnboardingPermission.background => _PrimingCopy(
          title: l10n.permissionPrimingBackgroundTitle,
          body: l10n.backgroundActivityDesc,
          cta: l10n.allow,
          illustration: const _GlyphPreview(icon: FontAwesomeIcons.batteryFull),
        ),
      OnboardingPermission.bluetooth => _PrimingCopy(
          title: l10n.bluetooth,
          body: l10n.onboardingBluetoothRequired,
          cta: l10n.allow,
          illustration: const _GlyphPreview(icon: FontAwesomeIcons.bluetoothB),
        ),
    };
  }
}

class _PrimingCopy {
  const _PrimingCopy({required this.title, required this.body, required this.cta, required this.illustration});

  final String title;
  final String body;
  final String cta;
  final Widget illustration;
}

/// The picture at the top of a priming screen. No panel of its own: on the light theme a white box
/// on the grey page read as an empty frame, so the picture sits on the page itself.
class _Hero extends StatelessWidget {
  const _Hero({required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 168,
      width: double.infinity,
      // Decorative and fixed-size: it keeps its size at every text size, so the larger text goes to the copy.
      child: Center(child: ExcludeSemantics(child: MediaQuery.withNoTextScaling(child: child))),
    );
  }
}

/// A card on the priming picture: white and lifted by a soft shadow on the light theme, a raised
/// surface on the dark one.
BoxDecoration _cardDecoration(BuildContext context, {BorderRadius? radius}) {
  final light = Theme.of(context).brightness == Brightness.light;
  return BoxDecoration(
    color: light ? OmiColors.surface1 : OmiColors.surface2,
    borderRadius: radius ?? OmiRadius.lgAll,
    boxShadow: light
        ? [BoxShadow(color: Colors.black.withValues(alpha: 0.08), blurRadius: 18, offset: const Offset(0, 6))]
        : null,
  );
}

/// The app name on the illustrated notification; a brand name, not translated.
const _appName = 'Omi';

/// Lock-screen style notifications, so the reader sees what they are allowing: the real one in front
/// and a second one peeking out behind it.
class _NotificationPreview extends StatelessWidget {
  const _NotificationPreview({required this.sample});

  final String sample;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: 300,
      height: 96,
      child: Stack(
        alignment: Alignment.topCenter,
        children: [
          Positioned(
            top: 22,
            left: 18,
            right: 18,
            child: Opacity(
              opacity: 0.55,
              child: Container(height: 64, decoration: _cardDecoration(context)),
            ),
          ),
          Container(
            padding: const EdgeInsets.all(OmiSpacing.sm),
            decoration: _cardDecoration(context),
            child: Row(
              children: [
                Container(
                  width: 36,
                  height: 36,
                  alignment: Alignment.center,
                  decoration: BoxDecoration(color: OmiColors.accent, borderRadius: OmiRadius.smAll),
                  child: Text(
                    _appName.toLowerCase(),
                    style: OmiType.caption.copyWith(color: OmiColors.onAccent, fontWeight: FontWeight.w700),
                  ),
                ),
                const SizedBox(width: OmiSpacing.sm),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        _appName,
                        style: OmiType.footnote.copyWith(fontWeight: FontWeight.w600),
                      ),
                      const SizedBox(height: 2),
                      Text(sample, style: OmiType.footnote, maxLines: 2, overflow: TextOverflow.ellipsis),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// A conversation chip with a place on it.
class _PlacePreview extends StatelessWidget {
  const _PlacePreview({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        FaIcon(FontAwesomeIcons.locationDot, size: 40, color: OmiColors.textPrimary),
        const SizedBox(height: OmiSpacing.sm),
        Container(
          padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: OmiSpacing.xs),
          decoration: _cardDecoration(context, radius: OmiRadius.pillAll),
          child: Text(label, style: OmiType.footnote),
        ),
      ],
    );
  }
}

class _GlyphPreview extends StatelessWidget {
  const _GlyphPreview({required this.icon});

  final FaIconData icon;

  @override
  Widget build(BuildContext context) => FaIcon(icon, size: 44, color: OmiColors.textPrimary);
}
