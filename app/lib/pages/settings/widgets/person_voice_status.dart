import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/speaker_labels.dart' as api;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/pages/settings/widgets/voice_readiness.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The first line of a person's Voice section: recognized, learning, what is in the way (with the
/// button that clears it), how much more speech is needed, or that there is no sample yet.
class PersonVoiceStatus extends StatefulWidget {
  const PersonVoiceStatus({super.key, required this.person, this.fetchPerson});

  final Person person;

  /// Reads the person again while their voice is learning; the server by default.
  final Future<ApiResult<Person>> Function(String personId)? fetchPerson;

  /// How often, and how many times, a learning voice is read again before the line stops spinning.
  @visibleForTesting
  static Duration pollInterval = const Duration(seconds: 3);
  @visibleForTesting
  static int maxPolls = 20;

  @override
  State<PersonVoiceStatus> createState() => _PersonVoiceStatusState();
}

class _PersonVoiceStatusState extends State<PersonVoiceStatus> {
  /// The settings read failed: the unread line offers Try Again.
  bool _readFailed = false;

  /// The person as last read while their voice was learning; newer than [PersonVoiceStatus.person]
  /// until the page's own copy catches up.
  Person? _fresh;
  Timer? _poll;
  bool _checking = false;
  int _polls = 0;

  /// The learning job did not finish within the polls: the line stops spinning and offers Try Again.
  bool _stalled = false;

  Person get _person {
    final fresh = _fresh;
    return fresh != null && fresh.id == widget.person.id ? widget.person.withVoiceOf(fresh) : widget.person;
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _read());
    _followLearning();
  }

  @override
  void didUpdateWidget(PersonVoiceStatus old) {
    super.didUpdateWidget(old);
    if (!identical(old.person, widget.person)) {
      // The page read the person itself (pull to refresh, or the finished state from here).
      _fresh = null;
      if (old.person.id != widget.person.id || widget.person.voiceLearningState != 'pending') {
        _stalled = false;
        _polls = 0;
        _poll?.cancel();
        _poll = null;
      }
    }
    _followLearning();
  }

  @override
  void dispose() {
    _poll?.cancel();
    super.dispose();
  }

  Future<void> _read() async {
    if (!mounted) return;
    if (_readFailed) setState(() => _readFailed = false);
    final known = await loadVoiceReadiness(context);
    if (mounted && !known) setState(() => _readFailed = true);
  }

  /// While the voice is learning, reads the person again until the job ends or the polls run out.
  void _followLearning() {
    if (_person.voiceLearningState != 'pending' || _poll != null || _checking || _stalled) return;
    _poll = Timer(PersonVoiceStatus.pollInterval, () => unawaited(_check()));
  }

  Future<void> _check() async {
    _poll = null;
    final id = widget.person.id;
    _checking = true;
    final ApiResult<Person> result;
    try {
      result = await (widget.fetchPerson ?? api.getPerson)(id);
    } finally {
      _checking = false;
    }
    if (!mounted || id != widget.person.id) return;
    _polls++;
    if (result case ApiSuccess(:final data)) {
      _fresh = data;
      if (data.voiceLearningState != 'pending') {
        _polls = 0;
        // The page and the People list show the finished state too.
        try {
          context.read<PeopleProvider>().updateVoiceState(data);
        } on ProviderNotFoundException {
          // An isolated host: this line still shows it.
        }
      }
    }
    if (_person.voiceLearningState == 'pending' && _polls >= PersonVoiceStatus.maxPolls) _stalled = true;
    setState(() {});
    _followLearning();
  }

  void _tryAgain() {
    if (_checking) return;
    OmiHaptics.selection();
    _poll?.cancel();
    setState(() {
      _stalled = false;
      _polls = 0;
    });
    unawaited(_check());
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final person = _person;
    final name = person.name;
    final state = person.voiceLearningState;
    if (person.voiceReadiness == 'ready' || state == 'learned') {
      return VoiceStatusLine(
        key: const Key('person_voice_learned'),
        leading: Icon(Icons.check, size: 18, color: OmiColors.success),
        title: l10n.personVoiceRecognized(name),
      );
    }
    // Only a running teaching job spins, and only for as long as it is followed: after that the line
    // stops and offers Try Again rather than spin on a job that may have ended.
    if (state == 'pending') {
      return VoiceStatusLine(
        key: Key(_stalled ? 'person_voice_pending_stalled' : 'person_voice_pending'),
        leading: _stalled
            ? Icon(Icons.graphic_eq, size: 18, color: OmiColors.textSecondary)
            : const OmiSpinner(size: OmiSpinnerSize.small),
        title: l10n.personVoiceLearning(name),
        detail: l10n.speakerLabelVoiceDetail('pending', name),
        action: _stalled
            ? OmiButton.secondary(
                key: const Key('person_voice_pending_retry'),
                label: l10n.tryAgain,
                size: OmiButtonSize.compact,
                pill: true,
                onPressed: _tryAgain,
              )
            : null,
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
