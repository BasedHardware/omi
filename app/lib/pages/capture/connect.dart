import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';

import 'package:omi/pages/capture/accessory_connect_panel.dart';
import 'package:omi/pages/home/home_navigation.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_page.dart';
import 'package:omi/pages/onboarding/find_device/page.dart';
import 'package:omi/pages/settings/device_settings.dart';
import 'package:omi/pages/shop/omi_shop.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/widgets/connection_guide_sheet.dart';
import 'package:omi/widgets/device_widget.dart';
import 'package:omi/widgets/scanning_ripple.dart';

final _omiStoreUrl = Uri.parse('https://www.omi.me/?_ref=omi_connect_device');

Future<void> openOmiStore({Future<bool> Function(Uri)? launcher}) async {
  PlatformManager.instance.analytics.getOmiDeviceClicked();
  await (launcher ?? (url) => launchUrl(url, mode: LaunchMode.externalApplication))(_omiStoreUrl);
}

/// Get Omi from Connect: a browser cannot be held to the device page, so a Google Play-billed Android
/// reader gets the in-app store limited to it ([openOmiShop]); everyone else keeps the browser.
Future<void> openOmiStoreFor(BuildContext context) =>
    omiShopRestrictedToHardware(context) ? openOmiShop(context, source: 'omi_connect_device') : openOmiStore();

class ConnectDevicePage extends StatefulWidget {
  const ConnectDevicePage({super.key, this.onConnected, this.onSkip, this.gate});

  /// Onboarding returns to its completion owner before Home can be entered.
  final VoidCallback? onConnected;

  /// Onboarding's "Not now". Home passes nothing, so Home shows no skip.
  final VoidCallback? onSkip;

  /// Connect-first onboarding: its account menu in place of Device Settings, which needs a device, and
  /// its way off in place of the store link.
  final DeviceGate? gate;

  @override
  State<ConnectDevicePage> createState() => _ConnectDevicePageState();
}

class _ConnectDevicePageState extends State<ConnectDevicePage> {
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
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: AppBar(
        leading: const OmiBackButton(),
        title: Text(context.l10n.connect),
        actions: [
          widget.gate?.menu ??
              OmiIconButton.filled(
                icon: const FaIcon(FontAwesomeIcons.gear, size: 16),
                label: context.l10n.deviceSettings,
                onPressed: () => routeToPage(context, const DeviceSettings()),
              ),
          const SizedBox(width: OmiSpacing.xxs),
        ],
      ),
      body: FutureBuilder<bool>(
        future: _accessorySetup,
        initialData: AccessorySetup.instance.isActiveSync,
        builder: (context, accessorySetup) {
          if (accessorySetup.data == null) return const SizedBox.shrink();
          if (accessorySetup.data == true) return _accessoryBody();
          return _scanBody();
        },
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
                  key: Key(widget.gate == null ? 'get_omi_device_button' : 'connect_exit'),
                  label: widget.gate?.exitLabel ?? context.l10n.getOmiDevice,
                  maxLines: null,
                  onPressed: widget.gate?.onExit ?? () => openOmiStoreFor(context),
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

  /// Android and iOS 17 and older: the scan, nearby device list and tap-to-connect.
  Widget _scanBody() {
    return Consumer<OnboardingProvider>(
      builder: (context, onboardingProvider, child) {
        return ListView(
          children: [
            const SizedBox(height: 16),
            Stack(
              alignment: Alignment.center,
              children: [
                if (!onboardingProvider.isConnected)
                  ScanningRippleWidget(
                    isScanning: !onboardingProvider.isConnected,
                    size: (MediaQuery.sizeOf(context).height <= 700 ? 280.0 : 360.0) *
                        (onboardingProvider.pairingFailureReason == null ? 1 : 0.5),
                  ),
                DeviceAnimationWidget(
                  sizeMultiplier: onboardingProvider.pairingFailureReason == null ? 1 : 0.5,
                  isConnected: onboardingProvider.isConnected,
                  deviceName: onboardingProvider.deviceName,
                  deviceType: onboardingProvider.deviceType,
                  animatedBackground: onboardingProvider.isConnected,
                ),
              ],
            ),
            FindDevicesPage(
              isFromOnboarding: widget.onConnected != null,
              goNext: _onConnected,
              includeSkip: widget.onSkip != null,
              onSkip: widget.onSkip,
            ),
          ],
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
