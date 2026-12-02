import 'package:flutter/material.dart';

import 'package:omi/backend/schema/person.dart';
import 'package:omi/pages/settings/widgets/voice_readiness.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The first line of a person's Voice section: recognized, learning, what is in the way (with the
/// button that clears it), how much more speech is needed, or that there is no sample yet.
class PersonVoiceStatus extends StatefulWidget {
  const PersonVoiceStatus({super.key, required this.person});

  final Person person;

  @override
  State<PersonVoiceStatus> createState() => _PersonVoiceStatusState();
}

class _PersonVoiceStatusState extends State<PersonVoiceStatus> {
  /// The settings read failed: the unread line offers Try Again.
  bool _readFailed = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _read());
  }

  Future<void> _read() async {
    if (!mounted) return;
    if (_readFailed) setState(() => _readFailed = false);
    final known = await loadVoiceReadiness(context);
    if (mounted && !known) setState(() => _readFailed = true);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final person = widget.person;
    final name = person.name;
    final state = person.voiceLearningState;
    if (person.voiceReadiness == 'ready' || state == 'learned') {
      return VoiceStatusLine(
        key: const Key('person_voice_learned'),
        leading: Icon(Icons.check, size: 18, color: OmiColors.success),
        title: l10n.personVoiceRecognized(name),
      );
    }
    // Only a running teaching job spins; a stored sample still waiting for processing is shown below.
    if (state == 'pending') {
      return VoiceStatusLine(
        key: const Key('person_voice_pending'),
        leading: const OmiSpinner(size: OmiSpinnerSize.small),
        title: l10n.personVoiceLearning(name),
        detail: l10n.speakerLabelVoiceDetail('pending', name),
      );
    }
    final readiness = VoiceReadiness.of(context);
    final blocker = readiness.blockerFor(state);
    if (blocker != null) return VoiceBlockerLine(key: const Key('person_voice_blocked'), blocker: blocker, name: name);
    if (state == 'needs_more_speech') {
      final needed = person.voiceNeededSeconds;
      return VoiceStatusLine(
        key: const Key('person_voice_needs_more_speech'),
        leading: Icon(Icons.schedule, size: 18, color: OmiColors.textSecondary),
        title: l10n.speakerLabelVoiceStatus('other'),
        detail: needed != null && needed > 0
            ? l10n.personVoiceNeedsSeconds(needed.ceil(), name)
            : l10n.speakerLabelVoiceDetail('other', name),
      );
    }
    if (state == 'disabled') {
      // The server said no and the settings that say why are not read (yet, or the read failed).
      return unreadVoiceLine(context, key: const Key('person_voice_checking'), failed: _readFailed, onRetry: _read);
    }
    if (person.voiceReadiness == 'saved_sample_awaiting_embedding') {
      // A sample is stored but not processed, and no job is running for it: say so, no spinner.
      return VoiceStatusLine(
        key: const Key('person_voice_sample_saved'),
        leading: Icon(Icons.graphic_eq, size: 18, color: OmiColors.textSecondary),
        title: l10n.voiceRecognitionStatus('saved_sample_awaiting_embedding'),
      );
    }
    return VoiceStatusLine(
      key: const Key('person_voice_no_sample'),
      leading: Icon(Icons.graphic_eq, size: 18, color: OmiColors.textSecondary),
      title: l10n.personVoiceNoSample,
      detail: l10n.personVoiceNoSampleDetail(name),
    );
  }
}
