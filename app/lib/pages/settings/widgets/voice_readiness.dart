import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/speaker_tag_prompts_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/error_message.dart';
import 'package:omi/utils/l10n_extensions.dart';

// What Omi needs before it can learn the voice of someone the user names, and why a voice was not
// learned. The server reports one `disabled` state for several causes (the Remember voices switch,
// cloud audio for the account, no saved audio for that conversation), so the app names the cause
// from what it knows instead of always blaming the switch.

/// One thing voice learning needs, in the order the People card lists them.
enum VoiceSetupStep { ownVoice, cloudAudio, rememberVoices }

/// Why a voice was not learned, as something the user can read and, mostly, fix.
enum VoiceBlocker {
  /// "Remember voices of people you name" is off.
  rememberVoicesOff,

  /// Recordings are not kept in the cloud, so there is no audio to learn from.
  cloudAudioOff,

  /// Settings are fine now, but the label did not produce a voice sample (a setting was off then,
  /// or that conversation had no saved audio). Turning a setting on later does not retry it; labeling
  /// the person again does.
  labelAgain,
}

/// What the app knows of the three voice-learning prerequisites.
class VoiceReadiness {
  const VoiceReadiness({
    required this.ownVoice,
    required this.cloudAudio,
    required this.rememberVoices,
    required this.known,
  });

  /// Before anything is read: nothing is claimed missing.
  static const unknown = VoiceReadiness(ownVoice: true, cloudAudio: true, rememberVoices: true, known: false);

  final bool ownVoice;
  final bool cloudAudio;
  final bool rememberVoices;

  /// False until the cloud audio and Remember voices settings, and the owner's voice profile, have
  /// been read from the server.
  final bool known;

  /// Watches the providers that own each setting. Missing providers (an isolated widget test) read
  /// as [unknown], so a host without them never shows a guessed cause.
  static VoiceReadiness of(BuildContext context) {
    final home = _maybeWatch<HomeProvider>(context);
    final user = _maybeWatch<UserProvider>(context);
    final tags = _maybeWatch<SpeakerTagPromptsProvider>(context);
    if (user == null || tags == null) return unknown;
    return VoiceReadiness(
      ownVoice: home?.hasSpeakerProfile ?? true,
      cloudAudio: user.privateCloudSyncEnabled,
      rememberVoices: tags.saveOtherVoiceProfiles,
      known: user.privateCloudSyncKnown && tags.settingsLoaded && (home?.speakerProfileKnown ?? true),
    );
  }

  bool isDone(VoiceSetupStep step) => switch (step) {
        VoiceSetupStep.ownVoice => ownVoice,
        VoiceSetupStep.cloudAudio => cloudAudio,
        VoiceSetupStep.rememberVoices => rememberVoices,
      };

  int get doneCount => VoiceSetupStep.values.where(isDone).length;

  bool get ready => known && doneCount == VoiceSetupStep.values.length;

  /// Why a voice in server [state] (`learned`, `pending`, `needs_more_speech`, `disabled`,
  /// `unknown`) was not learned. Null when the voice is learned or learning, when everything is in
  /// place and the person only needs more clear speech, or when the settings that would explain a
  /// `disabled` voice are still unread.
  ///
  /// [ownVoice] never explains a person's voice: the app reads it from the profile recording, and an
  /// owner taught by labeling their own speech has a voiceprint without one, so its absence is not
  /// evidence that Omi cannot tell the user apart. It stays a setup step the user can take.
  VoiceBlocker? blockerFor(String state) {
    if (state == 'learned' || state == 'pending') return null;
    if (known && !rememberVoices) return VoiceBlocker.rememberVoicesOff;
    if (known && !cloudAudio) return VoiceBlocker.cloudAudioOff;
    if (state == 'disabled' && known) return VoiceBlocker.labelAgain;
    return null;
  }
}

T? _maybeRead<T>(BuildContext context) {
  try {
    return context.read<T>();
  } on ProviderNotFoundException {
    return null;
  }
}

T? _maybeWatch<T>(BuildContext context) {
  try {
    return Provider.of<T>(context);
  } on ProviderNotFoundException {
    return null;
  }
}

/// Reads whatever [VoiceReadiness] still lacks. Cheap to call on every page open. True when both
/// settings are known afterwards; false when a read failed (offer a retry) or the host has no
/// settings providers.
Future<bool> loadVoiceReadiness(BuildContext context) async {
  try {
    final tags = context.read<SpeakerTagPromptsProvider>();
    final user = context.read<UserProvider>();
    final home = _maybeRead<HomeProvider>(context);
    await Future.wait([
      if (!tags.settingsLoaded) tags.loadSettings(),
      if (!user.privateCloudSyncKnown) user.loadPrivateCloudSyncStatus(),
      if (home != null && !home.speakerProfileKnown) home.refreshSpeakerProfile(),
    ]);
    return tags.settingsLoaded && user.privateCloudSyncKnown && (home?.speakerProfileKnown ?? true);
  } on ProviderNotFoundException {
    // An isolated host; readiness stays unknown.
    return false;
  }
}

/// The line for a voice the server did not save while the settings that say why are unread: a plain
/// statement, never a guessed cause and never a spinner that may not end. [failed] adds Try Again.
Widget unreadVoiceLine(
  BuildContext context, {
  required Key key,
  required bool failed,
  required VoidCallback onRetry,
  bool dense = false,
}) {
  final l10n = context.l10n;
  return VoiceStatusLine(
    key: key,
    leading: Icon(Icons.info_outline, size: 18, color: OmiColors.textSecondary),
    title: l10n.voiceNotSaved,
    dense: dense,
    action: failed
        ? OmiButton.secondary(
            key: const Key('voice_readiness_retry'),
            label: l10n.tryAgain,
            size: OmiButtonSize.compact,
            pill: true,
            onPressed: onRetry,
          )
        : null,
  );
}

/// The setup step a blocker is fixed by, or null when there is nothing to switch on.
VoiceSetupStep? stepFor(VoiceBlocker blocker) => switch (blocker) {
      VoiceBlocker.rememberVoicesOff => VoiceSetupStep.rememberVoices,
      VoiceBlocker.cloudAudioOff => VoiceSetupStep.cloudAudio,
      VoiceBlocker.labelAgain => null,
    };

/// The button label that completes [step].
String setupActionLabel(BuildContext context, VoiceSetupStep step) =>
    step == VoiceSetupStep.ownVoice ? context.l10n.voiceSetupTeach : context.l10n.voiceSetupTurnOn;

/// Completes one setup step: switches a setting on (cloud audio asks first, as its own page does) or
/// opens the voice profile flow. [busy] is told when the write starts and ends, so a button spins
/// for the write and never behind the question. True when the step is done afterwards.
Future<bool> completeVoiceSetupStep(BuildContext context, VoiceSetupStep step, {ValueChanged<bool>? busy}) async {
  final l10n = context.l10n;
  // The page's navigator outlives the button: an optimistic write can replace the line that started
  // it before the write fails, and the failure must still be reported.
  final host = Navigator.maybeOf(context, rootNavigator: true)?.context ?? context;
  switch (step) {
    case VoiceSetupStep.rememberVoices:
      final tags = context.read<SpeakerTagPromptsProvider>();
      busy?.call(true);
      final ok = await tags.setSaveOtherVoiceProfiles(true, fromFirstPrompt: false);
      busy?.call(false);
      if (!ok && host.mounted) {
        // The switch reads from the provider, so a retry that succeeds updates every surface showing it.
        OmiFeedback.error(
          host,
          l10n.somethingWentWrongTryAgain,
          actionLabel: l10n.tryAgain,
          onAction: () {
            if (host.mounted) completeVoiceSetupStep(host, step);
          },
        );
      }
      return ok;
    case VoiceSetupStep.cloudAudio:
      final user = context.read<UserProvider>();
      final ownerIsCurrent = user.capturePrivateCloudSyncOwner();
      if (user.privateCloudSyncSaving || !ownerIsCurrent()) return false;
      final confirmed = await showOmiConfirm(
        context,
        title: l10n.enableCloudStorage,
        message: l10n.cloudStorageDialogMessage,
        confirmLabel: l10n.enable,
      );
      if (!confirmed || !context.mounted || !ownerIsCurrent()) return false;
      busy?.call(true);
      try {
        return await user.setPrivateCloudSync(true, ownerIsCurrent: ownerIsCurrent);
      } catch (e) {
        if (host.mounted && ownerIsCurrent()) {
          OmiFeedback.error(host, l10n.failedToUpdateSettings(readableError(e)));
        }
        return false;
      } finally {
        busy?.call(false);
      }
    case VoiceSetupStep.ownVoice:
      final home = context.read<HomeProvider>();
      await openVoiceProfile(context);
      // The voice flow records the profile in preferences; pick it up.
      if (SharedPreferencesUtil().hasSpeakerProfile) home.speakerProfileKnown = true;
      home.setSpeakerProfile(null);
      return home.hasSpeakerProfile;
  }
}

/// Title and one sentence for a blocker; [name] is the person whose voice was not learned.
(String, String) blockerCopy(BuildContext context, VoiceBlocker blocker, String name) {
  final l10n = context.l10n;
  return switch (blocker) {
    VoiceBlocker.rememberVoicesOff => (l10n.speakerLabelVoiceStatus('disabled'), l10n.voiceBlockerRememberDetail(name)),
    VoiceBlocker.cloudAudioOff => (l10n.voiceBlockerCloudTitle, l10n.voiceBlockerCloudDetail(name)),
    VoiceBlocker.labelAgain => (l10n.speakerLabelVoiceStatus('other'), l10n.personVoiceNoSampleDetail(name)),
  };
}

/// A status line about one voice: a small leading mark, a title, an optional sentence and an
/// optional trailing action. The tag outcome card and the person page draw voice state with it.
class VoiceStatusLine extends StatelessWidget {
  const VoiceStatusLine({
    super.key,
    required this.leading,
    required this.title,
    this.detail,
    this.action,
    this.dense = false,
  });

  final Widget leading;
  final String title;
  final String? detail;
  final Widget? action;

  /// Footnote-sized, for a card whose other lines are footnotes (the tag outcome card).
  final bool dense;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: 1),
          child: SizedBox(width: 20, height: 20, child: Center(child: ExcludeSemantics(child: leading))),
        ),
        SizedBox(width: dense ? OmiSpacing.xs : OmiSpacing.sm),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: (dense ? OmiType.footnote : OmiType.subhead).copyWith(fontWeight: FontWeight.w500)),
              if (detail != null) ...[
                const SizedBox(height: 2),
                Text(detail!, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary, height: 1.35)),
              ],
              if (action != null) ...[const SizedBox(height: OmiSpacing.xs), action!],
            ],
          ),
        ),
      ],
    );
  }
}

/// The mark for a blocker: a clock when the user can fix it, an info glyph when only a newer
/// conversation can. Both neutral: nothing is lost, and the line's button does the asking.
Widget blockerMark(VoiceBlocker blocker) => stepFor(blocker) == null
    ? Icon(Icons.info_outline, size: 18, color: OmiColors.textSecondary)
    : Icon(Icons.schedule, size: 18, color: OmiColors.textSecondary);

/// What a blocker says, with the button that fixes it. After a fix the line shows the next blocker.
class VoiceBlockerLine extends StatefulWidget {
  const VoiceBlockerLine({super.key, required this.blocker, required this.name, this.dense = false});

  final VoiceBlocker blocker;
  final String name;
  final bool dense;

  @override
  State<VoiceBlockerLine> createState() => _VoiceBlockerLineState();
}

class _VoiceBlockerLineState extends State<VoiceBlockerLine> {
  bool _busy = false;
  bool _asking = false;

  Future<void> _fix(VoiceSetupStep step) async {
    if (_asking) return;
    _asking = true;
    final bool done;
    try {
      done = await completeVoiceSetupStep(context, step, busy: (b) {
        if (mounted) setState(() => _busy = b);
      });
    } finally {
      _asking = false;
    }
    // No "Done, Omi will learn it now": turning a setting on does not retry the earlier label, so
    // the line moves straight to what is next (another setting, or labeling the person again).
    if (mounted && done) OmiHaptics.success();
  }

  @override
  Widget build(BuildContext context) {
    final blocker = widget.blocker;
    final (title, detail) = blockerCopy(context, blocker, widget.name);
    final step = stepFor(blocker);
    final cloudAudioSaving =
        step == VoiceSetupStep.cloudAudio && (_maybeWatch<UserProvider>(context)?.privateCloudSyncSaving ?? false);
    return VoiceStatusLine(
      key: Key('voice_blocker_${blocker.name}'),
      leading: blockerMark(blocker),
      title: title,
      detail: detail,
      dense: widget.dense,
      action: step == null
          ? null
          : OmiButton.secondary(
              key: Key('voice_blocker_fix_${blocker.name}'),
              label: setupActionLabel(context, step),
              size: OmiButtonSize.compact,
              pill: true,
              isLoading: _busy || cloudAudioSaving,
              // Synchronous on purpose: the button spins for the write only, not behind the question.
              onPressed: cloudAudioSaving
                  ? null
                  : () {
                      _fix(step);
                    },
            ),
    );
  }
}
