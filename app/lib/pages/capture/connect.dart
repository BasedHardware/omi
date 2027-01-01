import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/pages/capture/accessory_connect_panel.dart';
import 'package:omi/pages/home/home_navigation.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate.dart';
import 'package:omi/pages/onboarding/find_device/page.dart';
import 'package:omi/pages/settings/device_settings.dart';
import 'package:omi/pages/shop/omi_shop.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/widgets/connection_guide_sheet.dart';
import 'package:omi/widgets/device_widget.dart';
import 'package:omi/widgets/scanning_ripple.dart';

Future<void> openOmiStore({required GetOmiDeviceClickedSource source, Future<bool> Function(Uri)? launcher}) async {
  PlatformManager.instance.analytics.getOmiDeviceClicked(source: source);
  await (launcher ?? (url) => launchUrl(url, mode: LaunchMode.externalApplication))(omiShopUrl(source.storeRef));
}

/// Get Omi from Connect: a browser cannot be held to the device page, so a Google Play-billed Android
/// reader gets the in-app store limited to it ([openOmiShop]); everyone else keeps the browser.
Future<void> openOmiStoreFor(BuildContext context, {required GetOmiDeviceClickedSource source}) =>
    omiShopRestrictedToHardware(context) ? openOmiShop(context, source: source) : openOmiStore(source: source);

class ConnectDevicePage extends StatefulWidget {
  const ConnectDevicePage({super.key, this.onConnected, this.onSkip, this.gate});

  /// Onboarding returns to its completion owner before Home can be entered.
  final VoidCallback? onConnected;

  /// Onboarding's "Not now". Home passes nothing, so Home shows no skip.
  final VoidCallback? onSkip;

  /// Connect-first onboarding: its page, and its way off in place of the store link.
  final DeviceGate? gate;

  @override
  State<ConnectDevicePage> createState() => _ConnectDevicePageState();
}

class _ConnectDevicePageState extends State<ConnectDevicePage> {
  Widget _scanRecovery(PairingRecovery recovery) {
    return Padding(
      padding: const EdgeInsets.all(OmiSpacing.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Semantics(
            liveRegion: true,
            child: Column(children: [
              Semantics(
                header: true,
                child: Text(recovery.title,
                    textAlign: TextAlign.center, style: OmiType.title3.copyWith(color: OmiColors.textPrimary)),
              ),
              const SizedBox(height: OmiSpacing.xs),
              Text(recovery.body,
                  textAlign: TextAlign.center, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
            ]),
          ),
          const SizedBox(height: OmiSpacing.lg),
          recovery.actions,
        ],
      ),
    );
  }

  /// iOS 18+ with AccessorySetupKit: "Add Device" (Apple's picker) instead of the scan list.
  late final Future<bool> _accessorySetup = AccessorySetup.instance.isActive();

  @override
  void initState() {
    super.initState();
    PlatformManager.instance.analytics.connectDevicePageOpened();
  }

  void _onConnected() {
    Logger.debug('onConnected from ConnectDevicePage');
    if (widget.onConnected != null) {
      widget.onConnected!();
      return;
    }
    // Back to the Home already underneath, not a second Home on top of it.
    HomeNavigation.returnHome(context);
  }

  void _showConnectionGuide() {
    PlatformManager.instance.analytics.connectionGuideOpened();
    ConnectionGuideSheet.show(context);
  }

  @override
  Widget build(BuildContext context) {
    if (widget.gate case final gate?) return _gatePage(gate);
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: OmiPageBar(
        isStep: true,
        leading: const OmiBackButton(),
        title: Text(context.l10n.connect),
        actions: [
          OmiIconButton.filled(
            icon: const FaIcon(FontAwesomeIcons.gear, size: 16),
            label: context.l10n.deviceSettings,
            onPressed: () => routeToPage(context, const DeviceSettings()),
          ),
          const SizedBox(width: OmiSpacing.xxs),
        ],
      ),
      body: OmiReadableWidth(
        child: FutureBuilder<bool>(
          future: _accessorySetup,
          initialData: AccessorySetup.instance.isActiveSync,
          builder: (context, accessorySetup) {
            if (accessorySetup.data == null) return const SizedBox.shrink();
            if (accessorySetup.data == true) return _accessoryBody();
            return _scanBody();
          },
        ),
      ),
      bottomNavigationBar: Consumer<OnboardingProvider>(
        builder: (context, onboardingProvider, child) {
          if (onboardingProvider.isConnected) return const SizedBox.shrink();
          return Padding(
            padding: EdgeInsets.only(bottom: MediaQuery.of(context).padding.bottom + OmiSpacing.md, top: OmiSpacing.sm),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                OmiButton(
                  variant: OmiButtonVariant.tertiary,
                  labelStyle: OmiType.callout.copyWith(
                      fontWeight: FontWeight.w600, fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily),
                  key: const Key('get_omi_device_button'),
                  label: context.l10n.setupGetOmiDevice,
                  maxLines: null,
                  onPressed: () => openOmiStoreFor(context, source: GetOmiDeviceClickedSource.connectDevice),
                ),
                OmiButton(
                  variant: OmiButtonVariant.tertiary,
                  labelStyle: OmiType.callout.copyWith(
                      fontWeight: FontWeight.w600, fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily),
                  key: const Key('connection_guide_button'),
                  label: context.l10n.connectionGuide,
                  icon: Icons.info_outline,
                  size: OmiButtonSize.compact,
                  onPressed: _showConnectionGuide,
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  /// The same scan, device list and tap-to-connect in connect-first onboarding. The list stays mounted
  /// when the Omi connected: it settles the connection and calls [ConnectDevicePage.onConnected].
  Widget _gatePage(DeviceGate gate) {
    return FindDevicesPage(
      isFromOnboarding: true,
      goNext: _onConnected,
      includeSkip: false,
      builder: (context, pairing, devices, recovery) {
        final l10n = context.l10n;
        final connected = pairing.isConnected;
        final inlineFailure = recovery == null && pairing.pairingFailureReason != null;
        final none = pairing.foundNothing;
        final around = OmiFreshChrome.of(context);
        final page = OmiFreshPage(
          aura: connected ? OmiAura.bottom : OmiAura.none,
          header: recovery != null
              ? const []
              : [
                  OmiFreshHead(
                    kicker: l10n.connect,
                    title: connected
                        ? l10n.pairingReadyTitle
                        : none
                            ? l10n.findDeviceNoneTitle
                            : l10n.pairingHoldCloseTitle,
                  ),
                ],
          hero: inlineFailure
              ? null
              : OmiFreshPendant(
                  light: connected ? OmiLight.blue : OmiLight.red,
                  // Gives its room to the list once there is one.
                  size: connected
                      ? 276
                      : pairing.visibleDeviceList.isEmpty || recovery != null
                          ? 200
                          : 128,
                  listening: !connected && !none && (recovery == null || pairing.pairingPermissionPrompt != null),
                ),
          content: [
            if (recovery != null)
              Semantics(
                liveRegion: true,
                child: OmiFreshHead(kicker: l10n.connect, title: recovery.title, body: recovery.body),
              ),
            devices,
            SizedBox(height: recovery == null ? OmiSpacing.md : OmiSpacing.xl),
          ],
          footer: [
            if (recovery != null) ...[
              recovery.actions,
              const SizedBox(height: OmiSpacing.xxs),
            ],
            if (!connected)
              OmiButton.tertiary(
                key: const Key('connect_exit'),
                label: gate.exitLabel,
                expand: true,
                maxLines: null,
                onPressed: gate.onExit,
              ),
          ],
        );
        // Always here, or the list would be built anew as the Omi connects.
        return OmiFreshChrome(
          progress: connected ? 0.6 : around?.progress,
          onBack: connected ? null : around?.onBack,
          trailing: connected ? null : around?.trailing,
          notice: connected ? null : around?.notice,
          child: page,
        );
      },
    );
  }

  /// Android and iOS 17 and older: the scan, nearby device list and tap-to-connect.
  Widget _scanBody() {
    return FindDevicesPage(
      isFromOnboarding: widget.onConnected != null,
      goNext: _onConnected,
      includeSkip: widget.onSkip != null,
      onSkip: widget.onSkip,
      builder: (context, pairing, devices, recovery) {
        final compact = pairing.pairingFailureReason != null && recovery == null;
        final hero = Stack(
          alignment: Alignment.center,
          children: [
            if (!pairing.isConnected && recovery == null)
              ScanningRippleWidget(
                isScanning: true,
                size: (MediaQuery.sizeOf(context).height <= 700 ? 280.0 : 360.0) * (compact ? 0.5 : 1),
              ),
            DeviceAnimationWidget(
              sizeMultiplier: recovery != null
                  ? 0.8
                  : compact
                      ? 0.5
                      : 1,
              isConnected: pairing.isConnected,
              deviceName: pairing.deviceName,
              deviceType: pairing.deviceType,
              animatedBackground: pairing.isConnected,
            ),
          ],
        );
        // Keep the discovery listener mounted even when large text pushes the footer off screen.
        return LayoutBuilder(
          builder: (context, box) => SingleChildScrollView(
            child: ConstrainedBox(
              constraints: BoxConstraints(minHeight: box.maxHeight),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                mainAxisAlignment: recovery == null ? MainAxisAlignment.start : MainAxisAlignment.spaceBetween,
                children: [
                  const SizedBox(height: OmiSpacing.md),
                  hero,
                  Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                    if (recovery != null) _scanRecovery(recovery),
                    devices,
                  ]),
                ],
              ),
            ),
          ),
        );
      },
    );
  }

  /// iOS 18+ (AccessorySetupKit): the devices set up for this app, and Apple's picker for a new one.
  Widget _accessoryBody() {
    return Consumer<OnboardingProvider>(
      builder: (context, onboardingProvider, child) {
        return ListView(
          children: [
            const SizedBox(height: 16),
            AccessoryConnectPanel(
              onConnected: _onConnected,
              onSkip: widget.onSkip,
              // Small while "Your devices" shows: it keeps the page's look (as the Bluetooth scan page
              // had) without pushing the list and Pair a New Device out of view.
              header: (compact) => DeviceAnimationWidget(
                sizeMultiplier: compact ? 0.35 : 1,
                isConnected: onboardingProvider.isConnected,
                deviceName: onboardingProvider.deviceName,
                deviceType: onboardingProvider.deviceType,
                animatedBackground: onboardingProvider.isConnected,
              ),
            ),
          ],
        );
      },
    );
  }
}
