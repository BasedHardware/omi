// Home's one prompt slot (SCA-5226): at most one card above the list, chosen by a pure order
// (payment, then connect a device, then firmware, then voice profile, then Review), so prompts never
// stack on Home. When
// none of those wants the slot, the quiet-payer row may take it; it decides for itself.

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/capture/widgets/widgets.dart';
import 'package:omi/pages/home/widgets/payment_issue_row.dart';
import 'package:omi/pages/home/widgets/quiet_payer_row.dart';
import 'package:omi/pages/review/widgets/review_entry_card.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/review_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// What can ask for the reader's attention above Home's list, most important first.
enum HomePrompt { payment, connectDevice, firmware, voiceProfile, review }

/// The one prompt Home shows, or null. Pure, so the order is tested without widgets.
HomePrompt? homePrompt({
  required bool paymentIssue,
  bool deviceMissing = false,
  required bool firmwareUpdate,
  required bool voiceProfileMissing,
  required bool reviewWaiting,
}) {
  if (paymentIssue) return HomePrompt.payment;
  // Conversations are captured only by a wearable (SCA-4440), so with none paired Home records nothing.
  if (deviceMissing) return HomePrompt.connectDevice;
  if (firmwareUpdate) return HomePrompt.firmware;
  if (voiceProfileMissing) return HomePrompt.voiceProfile;
  if (reviewWaiting) return HomePrompt.review;
  return null;
}

/// One slot above Home's list holding at most one prompt, chosen by [homePrompt]. The others wait
/// their turn instead of stacking. With none of them, the slot holds [QuietPayerRow], which shows
/// only for a paying monthly reader whose Omi is offline and has recorded nothing for 5 days (it
/// reads the plan asynchronously, so it cannot be one of the pure answers; firmware and voice
/// profile need a connected Omi, so they never compete with it). Review questions are still fetched while another prompt shows,
/// so they appear as soon as the slot frees up.
class HomePromptSlot extends StatefulWidget {
  const HomePromptSlot({super.key});

  @override
  State<HomePromptSlot> createState() => _HomePromptSlotState();
}

class _HomePromptSlotState extends State<HomePromptSlot> with WidgetsBindingObserver {
  /// The Review prompt hides when nothing is waiting, so it cannot be the only way new questions
  /// arrive: coming back to the app looks again, at most this often.
  static const _resumeRefreshInterval = Duration(minutes: 5);
  DateTime _lastLoad = DateTime.now();

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final review = context.read<ReviewProvider?>();
      review?.reportReleaseChannel();
      if (review != null && review.availability == ReviewAvailability.unknown) review.load();
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed || !mounted) return;
    if (DateTime.now().difference(_lastLoad) < _resumeRefreshInterval) return;
    final review = context.read<ReviewProvider?>();
    if (review == null || review.availability == ReviewAvailability.off) return;
    _lastLoad = DateTime.now();
    review.load();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final payment = context
        .select<UsageProvider?, bool>((u) => u?.showSubscriptionUI == true && u?.subscription?.paymentIssue != null);
    final (deviceMissing, firmware, deviceReady) = context.select<DeviceProvider?, (bool, bool, bool)>((d) => (
          // Before the pairing hydrates, the remembered device still counts: a pendant that is off is paired.
          d != null && d.connectedDevice == null && !d.hasRememberedDevice,
          d?.havingNewFirmware == true,
          d != null && d.pairedDevice != null && d.isConnected && d.pairedDevice?.firmwareRevision != '1.0.2',
        ));
    final voiceMissing =
        deviceReady && context.select<HomeProvider?, bool>((h) => h != null && !h.isLoading && !h.hasSpeakerProfile);
    final review = context.select<ReviewProvider?, bool>((r) => r != null && r.isOn && r.items.isNotEmpty);
    final prompt = homePrompt(
      paymentIssue: payment,
      deviceMissing: deviceMissing,
      firmwareUpdate: firmware,
      voiceProfileMissing: voiceMissing,
      reviewWaiting: review,
    );
    return switch (prompt) {
      HomePrompt.payment => const PaymentIssueRow(),
      HomePrompt.connectDevice => const ConnectDevicePromptRow(),
      HomePrompt.firmware => const UpdateFirmwareCardWidget(),
      HomePrompt.voiceProfile => const SpeechProfileCardWidget(),
      HomePrompt.review => const ReviewEntryCard(),
      null => const QuietPayerRow(),
    };
  }
}

/// Home's prompt for a reader with no wearable paired: conversations are captured only by a
/// wearable, so one line says what pairing gives and Connect Device opens pairing.
class ConnectDevicePromptRow extends StatelessWidget {
  const ConnectDevicePromptRow({super.key});

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
      child: Row(
        children: [
          Expanded(child: Text(l10n.firstCaptureConnectDescription, style: OmiType.footnote)),
          const SizedBox(width: OmiSpacing.sm),
          OmiButton.secondary(
            key: const ValueKey('home_connect_device'),
            label: l10n.connectDevice,
            onPressed: () => routeToPage(context, const ConnectDevicePage()),
          ),
        ],
      ),
    );
  }
}
