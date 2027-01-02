import 'package:flutter/material.dart';

import 'package:collection/collection.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/speaker_labels.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/conversation_detail/widgets/speaker_voice_sample.dart';
import 'package:omi/pages/settings/people.dart';
import 'package:omi/services/experiments/speaker_whole_voice_default.dart';
import 'package:omi/utils/audio/conversation_playback_controller.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/ui/ui.dart';

/// Number of people (excluding the synthetic "You" row) above which the
/// person picker shows a search field.
const int _kPersonSearchThreshold = 10;

/// Number of person chips rendered before the grid is capped and completed by
/// a "Show all" expander (only when not searching).
const int _kPersonGridCap = 24;

/// Case- and diacritic-insensitive fold of Latin accented letters, used to
/// match people by name regardless of accents or capitalization.
const Map<String, String> _diacriticFolds = {
  'à': 'a',
  'á': 'a',
  'â': 'a',
  'ã': 'a',
  'ä': 'a',
  'å': 'a',
  'ā': 'a',
  'ă': 'a',
  'ą': 'a',
  'æ': 'ae',
  'ç': 'c',
  'ć': 'c',
  'ĉ': 'c',
  'ċ': 'c',
  'č': 'c',
  'ď': 'd',
  'đ': 'd',
  'ð': 'd',
  'è': 'e',
  'é': 'e',
  'ê': 'e',
  'ë': 'e',
  'ē': 'e',
  'ĕ': 'e',
  'ė': 'e',
  'ę': 'e',
  'ě': 'e',
  'ĝ': 'g',
  'ğ': 'g',
  'ġ': 'g',
  'ģ': 'g',
  'ǵ': 'g',
  'ĥ': 'h',
  'ħ': 'h',
  'ì': 'i',
  'í': 'i',
  'î': 'i',
  'ï': 'i',
  'ĩ': 'i',
  'ī': 'i',
  'ĭ': 'i',
  'į': 'i',
  'ı': 'i',
  'ĵ': 'j',
  'ķ': 'k',
  'ĺ': 'l',
  'ļ': 'l',
  'ľ': 'l',
  'ŀ': 'l',
  'ł': 'l',
  'ñ': 'n',
  'ń': 'n',
  'ņ': 'n',
  'ň': 'n',
  'ò': 'o',
  'ó': 'o',
  'ô': 'o',
  'õ': 'o',
  'ö': 'o',
  'ø': 'o',
  'ō': 'o',
  'ŏ': 'o',
  'ő': 'o',
  'œ': 'oe',
  'ŕ': 'r',
  'ŗ': 'r',
  'ř': 'r',
  'ś': 's',
  'ŝ': 's',
  'ş': 's',
  'š': 's',
  'ß': 'ss',
  'ţ': 't',
  'ť': 't',
  'ŧ': 't',
  'ù': 'u',
  'ú': 'u',
  'û': 'u',
  'ü': 'u',
  'ũ': 'u',
  'ū': 'u',
  'ŭ': 'u',
  'ů': 'u',
  'ű': 'u',
  'ų': 'u',
  'ý': 'y',
  'ÿ': 'y',
  'ŷ': 'y',
  'ź': 'z',
  'ż': 'z',
  'ž': 'z',
};

String _normalizeForSearch(String value) {
  var normalized = value.toLowerCase();
  for (final entry in _diacriticFolds.entries) {
    normalized = normalized.replaceAll(entry.key, entry.value);
  }
  return normalized;
}

bool _isNamed(TranscriptSegment line) => line.isUser || (line.personId?.isNotEmpty ?? false);

/// Whether naming [segmentId] starts on "whole voice": only for an unnamed line whose voice has no line
/// already named to someone or marked as the wearer. Correcting a named line starts on this line alone, and
/// the kill switch [SpeakerWholeVoiceDefault] restores this line alone everywhere.
bool wholeVoiceByDefault(List<TranscriptSegment> segments, String segmentId) {
  if (!SpeakerWholeVoiceDefault.enabled) return false;
  final tapped = segments.firstWhereOrNull((line) => line.id == segmentId);
  if (tapped == null || tapped.isUnplacedSpeech || _isNamed(tapped)) return false;
  return !segments.any((line) => line.id != segmentId && tapped.sameRecordingVoice(line) && _isNamed(line));
}

/// Opens the sheet that names the speaker of [segmentId] (a person, a new person, or "You"),
/// titled with the conversation's dense speaker number when that line has one.
Future<void> showNameSpeakerSheet(
  BuildContext context, {
  required int speakerId,
  required String segmentId,
  required List<TranscriptSegment> segments,
  required Future<bool> Function(
    int speakerId,
    String personId,
    String personName,
    List<String> segmentIds,
    bool applyToSpeaker,
  ) onSpeakerAssigned,
  SpeakerLabelSuggestionEvent? suggestion,
  bool defaultApplyToSpeaker = false,
  bool wholeRecording = false,
  bool Function()? recordingCoverageComplete,
  Future<List<TranscriptSegment>> Function()? loadRecordingLines,
  Future<bool> Function(SpeakerRejection kind)? onSpeakerRejected,
  Future<bool> Function()? onNotAPerson,
  bool unresolvedSpeakers = false,
  ConversationPlaybackController? clipPlayback,
  Set<String>? playableSegmentIds,
}) {
  return showOmiSheet<void>(
    context: context,
    title: unresolvedSpeakers || segments.any((s) => s.id == segmentId && s.isUnplacedSpeech)
        ? context.l10n.nameSpeakerTitle
        : context.l10n.tagSpeaker(TranscriptSegment.getDisplaySpeakerId(speakerId, segments)),
    builder: (_) => NameSpeakerBottomSheet(
      speakerId: speakerId,
      segmentId: segmentId,
      segments: segments,
      suggestion: suggestion,
      defaultApplyToSpeaker: defaultApplyToSpeaker,
      wholeRecording: wholeRecording,
      recordingCoverageComplete: recordingCoverageComplete,
      loadRecordingLines: loadRecordingLines,
      onSpeakerAssigned: onSpeakerAssigned,
      onSpeakerRejected: onSpeakerRejected,
      onNotAPerson: onNotAPerson,
      feedbackContext: context,
      clipPlayback: clipPlayback,
      playableSegmentIds: playableSegmentIds,
    ),
  );
}

class NameSpeakerBottomSheet extends StatefulWidget {
  final bool wholeRecording;
  final bool Function()? recordingCoverageComplete;
  final Future<List<TranscriptSegment>> Function()? loadRecordingLines;
  final int speakerId;
  final String segmentId;
  final Future<bool> Function(
    int speakerId,
    String personId,
    String personName,
    List<String> segmentIds,
    bool applyToSpeaker,
  ) onSpeakerAssigned;
  final List<TranscriptSegment> segments;
  final SpeakerLabelSuggestionEvent? suggestion;
  final bool defaultApplyToSpeaker;

  /// Says the current label is wrong without naming who it is: "Not Me", "Not <name>",
  /// "Not a Person". Null hides the label rejections; [onNotAPerson] can still expose exclusion.
  final Future<bool> Function(SpeakerRejection kind)? onSpeakerRejected;

  /// Exclude a media speaker cluster without assigning or teaching a person.
  final Future<bool> Function()? onNotAPerson;

  /// The page that opened the sheet: its toasts land there once the sheet closes, so they keep the
  /// page's clearance above a pinned bottom action ([OmiFeedbackClearance]).
  final BuildContext? feedbackContext;

  /// The detail page's player, for the speaker's clips; null (a live capture, a conversation
  /// without audio) shows the talk time alone.
  final ConversationPlaybackController? clipPlayback;

  /// Lines on [clipPlayback]'s clock. Lines loaded from the capture's other recordings run on
  /// their own clocks and are never offered as clips.
  final Set<String>? playableSegmentIds;

  const NameSpeakerBottomSheet({
    super.key,
    required this.speakerId,
    required this.segmentId,
    required this.onSpeakerAssigned,
    required this.segments,
    this.suggestion,
    this.defaultApplyToSpeaker = false,
    this.wholeRecording = false,
    this.recordingCoverageComplete,
    this.loadRecordingLines,
    this.feedbackContext,
    this.onSpeakerRejected,
    this.onNotAPerson,
    this.clipPlayback,
    this.playableSegmentIds,
  });

  @override
  State<NameSpeakerBottomSheet> createState() => _NameSpeakerBottomSheetState();
}

class _NameSpeakerBottomSheetState extends State<NameSpeakerBottomSheet> with WidgetsBindingObserver {
  List<TranscriptSegment>? _recordingLines;
  List<TranscriptSegment> get _segments => _recordingLines ?? widget.segments;

  Iterable<TranscriptSegment> get _sameSpeakerLines {
    // The detail loader supplies a proven voice across member conversations.
    if (_recordingLines != null) return _recordingLines!;
    final anchor = _segments.firstWhereOrNull((s) => s.id == widget.segmentId);
    return _segments.where((s) => anchor?.sameRecordingVoice(s) ?? s.speakerId == widget.speakerId);
  }

  /// The voice's lines "whole voice" may name: unnamed lines and lines with the tapped line's own label
  /// (correcting a named voice). A line named to someone else or marked as the wearer stays as it is.
  Iterable<TranscriptSegment> get _wholeVoiceLines {
    final anchor = _segments.firstWhereOrNull((s) => s.id == widget.segmentId) ??
        widget.segments.firstWhereOrNull((s) => s.id == widget.segmentId);
    return _sameSpeakerLines.where((s) =>
        s.id == widget.segmentId ||
        !_isNamed(s) ||
        (anchor != null && s.isUser == anchor.isUser && s.personId == anchor.personId));
  }

  Future<void> _loadRecordingLines() async {
    final load = widget.loadRecordingLines;
    if (load == null) return;
    List<TranscriptSegment>? lines;
    try {
      lines = await load();
    } catch (_) {
      lines = null;
    }
    if (!mounted) return;
    if (loading) {
      _recordingPending = false;
      return;
    }
    setState(() {
      _recordingPending = false;
      if (lines != null) _recordingLines = lines;
      // The default was read from the open conversation; another part of the recording may name this voice.
      // A failed or incomplete load cannot rule that out, so the default falls back to this line.
      final unproven = lines == null || widget.recordingCoverageComplete?.call() == false;
      if (_applyToSpeaker && !_toggledApplyToSpeaker && (unproven || !wholeVoiceByDefault(lines, widget.segmentId))) {
        _applyToSpeaker = false;
        _selectedSegmentIds = [widget.segmentId];
      }
      final eligible = _wholeVoiceLines.map((line) => line.id).toList();
      if (_applyToSpeaker) _selectedSegmentIds = eligible;
      _isSegmentsExpanded = _applyToSpeaker && eligible.length > 1;
    });
  }

  final TextEditingController _controller = TextEditingController();
  final TextEditingController _searchController = TextEditingController();
  String selectedPerson = '';
  String selectedPersonName = '';
  List<String> _selectedSegmentIds = [];
  bool _isSegmentsExpanded = false;
  bool _applyToSpeaker = false;
  bool _toggledApplyToSpeaker = false;
  // A whole-voice save waits until the recording's other lines have been checked.
  bool _recordingPending = false;
  bool allowSave = false;
  bool loading = false;
  bool _saveFailed = false;
  String? speakerTextSample;
  bool _isCreatingNewPerson = false;
  String? _duplicateNameError;
  String _personSearchQuery = '';
  bool _showAllPeople = false;

  // A pinned near match reaches this sheet only when choosing alternatives;
  // accepting it uses the inline Yes action. Never prefill or offer it here.
  String? get _rejectedPersonId =>
      widget.suggestion?.personId.isEmpty == true ? widget.suggestion?.suggestedPersonId : null;

  void setLoading(bool value) {
    if (loading == value) return;
    if (!mounted) return;
    setState(() {
      loading = value;
    });
  }

  void setAllowSave(bool value) {
    if (allowSave == value) return;
    setState(() {
      allowSave = value;
    });
  }

  void setSelectedPerson(String personId) {
    if (selectedPerson == personId) return;
    setState(() {
      selectedPerson = personId;
      _controller.clear();
      allowSave = true;
    });
  }

  void setSelectedPersonName(String name) {
    if (selectedPersonName == name) return;
    setState(() {
      selectedPersonName = name;
    });
  }

  Map<String, int> _personFrequencies() {
    final personFrequencies = <String, int>{};
    for (final segment in widget.segments) {
      if (segment.personId != null) {
        personFrequencies.update(segment.personId!, (count) => count + 1, ifAbsent: () => 1);
      }
    }
    return personFrequencies;
  }

  /// Picker order: current segment's person, AI suggestion, "You", then
  /// most-recently-used, in-conversation frequency, and finally alphabetical.
  /// Missing recency entries tie and fall through to frequency.
  static int _comparePeopleForPicker(
    Person a,
    Person b, {
    required String? currentPersonId,
    required String? suggestionId,
    required Map<String, int> lastUsedMs,
    required Map<String, int> frequencies,
  }) {
    final aIsCurrent = a.id == currentPersonId;
    final bIsCurrent = b.id == currentPersonId;
    if (aIsCurrent != bIsCurrent) return aIsCurrent ? -1 : 1;

    final aIsSuggestion = a.id == suggestionId;
    final bIsSuggestion = b.id == suggestionId;
    if (aIsSuggestion != bIsSuggestion) return aIsSuggestion ? -1 : 1;

    final aIsUser = a.id == 'user';
    final bIsUser = b.id == 'user';
    if (aIsUser != bIsUser) return aIsUser ? -1 : 1;

    final lastUsedA = lastUsedMs[a.id] ?? 0;
    final lastUsedB = lastUsedMs[b.id] ?? 0;
    if (lastUsedA != lastUsedB) return lastUsedB.compareTo(lastUsedA);

    final freqA = frequencies[a.id] ?? 0;
    final freqB = frequencies[b.id] ?? 0;
    if (freqA != freqB) {
      return freqB.compareTo(freqA);
    }
    return a.name.compareTo(b.name);
  }

  /// Best-effort recency tracking for the picker sort; never blocks or fails
  /// the speaker save.
  void _recordSpeakerLabelUsage(String personId) {
    try {
      final lastUsed = Map<String, int>.of(SharedPreferencesUtil().speakerLabelLastUsedMs);
      lastUsed[personId] = DateTime.now().millisecondsSinceEpoch;
      SharedPreferencesUtil().speakerLabelLastUsedMs = lastUsed;
    } catch (_) {}
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadRecordingLines();
    });
    _applyToSpeaker = widget.defaultApplyToSpeaker;
    _recordingPending = widget.loadRecordingLines != null;
    final sameSpeaker = _wholeVoiceLines;
    _selectedSegmentIds = _applyToSpeaker ? sameSpeaker.map((s) => s.id).toList() : [widget.segmentId];
    if (!_selectedSegmentIds.contains(widget.segmentId)) {
      _selectedSegmentIds.add(widget.segmentId);
    }
    _isSegmentsExpanded = _applyToSpeaker && sameSpeaker.any((s) => s.id != widget.segmentId);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final peopleProvider = context.read<PeopleProvider>();
      final people = peopleProvider.people;
      final userName = SharedPreferencesUtil().givenName;

      final currentSegment = _segments.firstWhereOrNull((s) => s.id == widget.segmentId);
      final sample = currentSegment?.text ?? "";
      setState(() {
        speakerTextSample = sample.isNotEmpty ? '"$sample"' : null;
      });

      if (_rejectedPersonId != null) return;

      // New person suggestion
      final suggestion = widget.suggestion;
      if (suggestion != null && suggestion.personName.isNotEmpty && suggestion.personId.isEmpty) {
        setState(() {
          _isCreatingNewPerson = true;
          _controller.text = suggestion.personName;
          setAllowSave(true);
        });
        return;
      }

      // Predict selected person
      if ((currentSegment != null && currentSegment.isUser) || people.isEmpty) {
        setSelectedPerson('user');
        setSelectedPersonName(userName);
      } else if (people.isNotEmpty) {
        final personFrequencies = _personFrequencies();
        final peopleList = List.from(people);
        final currentPersonId = currentSegment?.personId;
        peopleList.sort(
          (a, b) => _comparePeopleForPicker(
            a,
            b,
            currentPersonId: currentPersonId,
            suggestionId: widget.suggestion?.personId,
            lastUsedMs: SharedPreferencesUtil().speakerLabelLastUsedMs,
            frequencies: personFrequencies,
          ),
        );
        setSelectedPerson(peopleList[0].id);
        setSelectedPersonName(peopleList[0].name);
      }
    });
  }

  /// A clip's 8 s bound is enforced from the player's position reports in Dart
  /// ([ConversationPlaybackController.playClip]); just_audio has no native end point that leaves
  /// the conversation's playlist and wall mapping alone (`setClip` reloads the source as a single
  /// clipped URI with clip-relative positions). Once the app leaves the screen those reports may
  /// stop while the audio session keeps playing, so a clip would run on past its end. Stop it.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.hidden || state == AppLifecycleState.paused) {
      widget.clipPlayback?.stopClip();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    // A clip still playing stops with the sheet.
    widget.clipPlayback?.stopClip();
    _controller.dispose();
    _searchController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final peopleProvider = context.watch<PeopleProvider>();
    final people = peopleProvider.people;
    final userName = SharedPreferencesUtil().givenName;

    return SingleChildScrollView(
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xs),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            loading
                ? const Padding(
                    padding: EdgeInsets.symmetric(vertical: 40),
                    child: Center(child: OmiSpinner()),
                  )
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      _buildHeader(),
                      const SizedBox(height: OmiSpacing.sm),
                      SpeakerVoiceSampleSection(
                        lines: _sameSpeakerLines.toList(),
                        playableIds: widget.playableSegmentIds,
                        playback: widget.clipPlayback,
                      ),
                      const SizedBox(height: 16),
                      if (_isCreatingNewPerson)
                        _buildNewPersonInput(people, userName)
                      else
                        _buildPersonSelector(people, userName),
                      if ((widget.onSpeakerRejected != null || widget.onNotAPerson != null) && !_isCreatingNewPerson)
                        _buildRejections(people),
                      const SizedBox(height: 16),
                      _buildUntaggedSegments(),
                      const SizedBox(height: 8),
                      if (_saveFailed)
                        Text(context.l10n.somethingWentWrong, style: TextStyle(color: OmiColors.textSecondary)),
                      _buildSaveButton(),
                      const SizedBox(height: OmiSpacing.md),
                    ],
                  ),
          ],
        ),
      ),
    );
  }

  Widget _buildHeader() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (speakerTextSample != null && speakerTextSample!.isNotEmpty) ...[
          const SizedBox(height: 8),
          Text(
            speakerTextSample!,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, fontStyle: FontStyle.italic),
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
          ),
        ],
      ],
    );
  }

  void _validateNewPersonName(String value, List<Person> people, String userName) {
    final trimmedValue = value.trim();
    final isDuplicate = people.any((p) => p.name.toLowerCase() == trimmedValue.toLowerCase());
    final isOwnName = trimmedValue.toLowerCase() == userName.toLowerCase();

    selectedPerson = ''; // When typing, deselect any chosen person.
    if (isDuplicate) {
      _duplicateNameError = context.l10n.personNameAlreadyExists;
      setAllowSave(false);
    } else if (trimmedValue.isEmpty) {
      _duplicateNameError = null;
      setAllowSave(false);
    } else if (isOwnName) {
      _duplicateNameError = context.l10n.selectYouFromList;
      setAllowSave(false);
    } else {
      _duplicateNameError = null;
      setAllowSave(true);
    }
  }

  /// Switches to the new-person input with [name] prefilled, running the same
  /// duplicate/own-name validation as typing it by hand.
  void _startCreatePersonWithName(String name, List<Person> people, String userName) {
    final trimmed = name.trim();
    setState(() {
      _isCreatingNewPerson = true;
      _controller.text = trimmed;
      _validateNewPersonName(trimmed, people, userName);
    });
  }

  Widget _buildNewPersonInput(List<Person> people, String userName) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        TextField(
          controller: _controller,
          autofocus: true,
          onChanged: (value) => setState(() => _validateNewPersonName(value, people, userName)),
          decoration: InputDecoration(
            hintText: context.l10n.enterPersonsName,
            filled: true,
            contentPadding: const EdgeInsets.symmetric(horizontal: 16),
            fillColor: OmiColors.surface2,
            border: const OutlineInputBorder(borderRadius: OmiRadius.smAll, borderSide: BorderSide.none),
            hintStyle: TextStyle(color: OmiColors.textTertiary),
            errorText: _duplicateNameError,
          ),
        ),
        const SizedBox(height: 8),
        TextButton(
          onPressed: () {
            setState(() {
              _isCreatingNewPerson = false;
              _controller.clear();
              setAllowSave(selectedPerson.isNotEmpty);
            });
          },
          child: Text(context.l10n.cancel, style: TextStyle(color: OmiColors.textPrimary)),
        ),
      ],
    );
  }

  Widget _buildPersonSearchField() {
    return TextField(
      controller: _searchController,
      onChanged: (value) => setState(() => _personSearchQuery = value),
      decoration: InputDecoration(
        hintText: context.l10n.searchPeople,
        filled: true,
        contentPadding: const EdgeInsets.symmetric(horizontal: 16),
        fillColor: OmiColors.surface2,
        border: const OutlineInputBorder(borderRadius: OmiRadius.smAll, borderSide: BorderSide.none),
        hintStyle: TextStyle(color: OmiColors.textTertiary),
        prefixIcon: Icon(Icons.search, size: 18, color: OmiColors.textTertiary),
        suffixIcon: _personSearchQuery.isEmpty
            ? null
            : IconButton(
                icon: Icon(Icons.clear, size: 18, color: OmiColors.textTertiary),
                onPressed: () {
                  _searchController.clear();
                  setState(() => _personSearchQuery = '');
                },
              ),
      ),
    );
  }

  Widget _buildPersonSelector(List<Person> ppl, String userName) {
    final personFrequencies = _personFrequencies();
    final currentSegment = _segments.firstWhereOrNull((s) => s.id == widget.segmentId);

    final List<Person> people = [
      // The owner is "You" in the app (contract §9), never "<name> (You)".
      Person(id: 'user', name: context.l10n.you, colorIdx: 0, createdAt: DateTime.now(), updatedAt: DateTime.now()),
    ];
    people.addAll(ppl.where((person) => person.id != _rejectedPersonId));
    people.sort(
      (a, b) => _comparePeopleForPicker(
        a,
        b,
        currentPersonId: currentSegment?.personId,
        suggestionId: widget.suggestion?.personId,
        lastUsedMs: SharedPreferencesUtil().speakerLabelLastUsedMs,
        frequencies: personFrequencies,
      ),
    );

    final query = _personSearchQuery.trim();
    final isSearching = query.isNotEmpty;
    List<Person> visiblePeople = people;
    var noPersonMatches = false;
    if (isSearching) {
      final normalizedQuery = _normalizeForSearch(query);
      // "You" and the "+ Add Person" chip stay visible regardless of the filter.
      visiblePeople =
          people.where((p) => p.id == 'user' || _normalizeForSearch(p.name).contains(normalizedQuery)).toList();
      noPersonMatches = visiblePeople.length == 1;
    } else if (!_showAllPeople && ppl.length > _kPersonGridCap) {
      // "You" stays pinned; only the first ~24 people (post-sort) render until
      // the grid is expanded.
      visiblePeople = [
        ...people.where((p) => p.id == 'user'),
        ...people.where((p) => p.id != 'user').take(_kPersonGridCap),
      ];
    }
    final bool isCapped = !isSearching && !_showAllPeople && ppl.length > _kPersonGridCap;

    // The contract's chip (§3): tappable on the chip surface, the chosen one accent-filled.
    final List<Widget> chips = [
      OmiFilterChip(
        key: const Key('tag_speaker_add_person'),
        label: context.l10n.addPerson,
        icon: Icons.add,
        selected: _isCreatingNewPerson,
        onSelected: () {
          setState(() {
            _isCreatingNewPerson = true;
            selectedPerson = '';
            setAllowSave(false);
          });
        },
      ),
    ];
    chips.addAll(
      visiblePeople.map(
        (person) => OmiFilterChip(
          key: Key('tag_speaker_person_${person.id}'),
          label: person.name,
          selected: selectedPerson == person.id,
          onSelected: () {
            setSelectedPerson(person.id);
            setSelectedPersonName(person.id == 'user' ? userName : person.name);
          },
        ),
      ),
    );
    if (isCapped) {
      chips.add(
        OmiFilterChip(
          key: const Key('tag_speaker_show_all'),
          label: context.l10n.showAllPeople(ppl.length),
          selected: false,
          onSelected: () {
            setState(() => _showAllPeople = true);
          },
        ),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (ppl.length > _kPersonSearchThreshold) _buildPersonSearchField(),
        if (noPersonMatches)
          Padding(
            padding: const EdgeInsets.only(top: 8, bottom: 4),
            child: Align(
              alignment: Alignment.centerLeft,
              child: TextButton.icon(
                onPressed: () => _startCreatePersonWithName(query, ppl, userName),
                icon: Icon(Icons.person_add_alt, size: 18, color: OmiColors.textSecondary),
                label: Text(
                  context.l10n.addQueryAsNewPerson(query),
                  style: OmiType.caption.copyWith(color: OmiColors.textSecondary),
                ),
              ),
            ),
          ),
        const SizedBox(height: 8),
        Wrap(spacing: 8.0, children: chips),
      ],
    );
  }

  Future<void> _reject(SpeakerRejection kind) async {
    final reject = widget.onSpeakerRejected;
    final exclude = kind == SpeakerRejection.notAPerson ? widget.onNotAPerson : null;
    if ((reject == null && exclude == null) || loading) return;
    final l10n = context.l10n;
    setLoading(true);
    var saved = false;
    try {
      saved = exclude != null ? await exclude() : await reject!(kind);
    } catch (_) {
      saved = false;
    }
    setLoading(false);
    if (!mounted) return;
    if (!saved) {
      setState(() => _saveFailed = true);
      return;
    }
    final host = widget.feedbackContext;
    OmiFeedback.confirm(
      host != null && host.mounted ? host : context,
      kind == SpeakerRejection.notAPerson ? l10n.speakerTagPromptNotAPersonToast : l10n.speakerTagPromptRejectedToast,
    );
    Navigator.pop(context);
  }

  /// The answers that only say the label is wrong. "Not Me" / "Not <name>" appear when this line
  /// carries that label; "Not a Person" is always there (a TV, a voice assistant).
  Widget _buildRejections(List<Person> people) {
    final l10n = context.l10n;
    final current = _segments.firstWhereOrNull((s) => s.id == widget.segmentId);
    final person = people.firstWhereOrNull((p) => p.id == current?.personId);
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.sm),
      child: Wrap(
        spacing: OmiSpacing.xs,
        children: [
          if (widget.onSpeakerRejected != null && current?.isUser == true)
            OmiButton.secondary(
              key: const Key('name_speaker_not_me'),
              label: l10n.speakerTagPromptNotMeAction,
              size: OmiButtonSize.compact,
              onPressed: () => _reject(SpeakerRejection.notMe),
            ),
          if (widget.onSpeakerRejected != null && person != null)
            OmiButton.secondary(
              key: const Key('name_speaker_not_person'),
              label: l10n.speakerLabelText('notPerson', person.name),
              size: OmiButtonSize.compact,
              onPressed: () => _reject(SpeakerRejection.notPerson),
            ),
          OmiButton.secondary(
            key: const Key('name_speaker_not_a_person'),
            label: l10n.speakerTagPromptNotAPerson,
            size: OmiButtonSize.compact,
            onPressed: () => _reject(SpeakerRejection.notAPerson),
          ),
        ],
      ),
    );
  }

  Widget _buildUntaggedSegments() {
    final untaggedSegments = _wholeVoiceLines.where((s) => s.id != widget.segmentId).toList();
    final selectedUntaggedSegmentsCount = untaggedSegments.where((s) => _selectedSegmentIds.contains(s.id)).length;

    return Column(
      children: [
        CheckboxListTile(
          title: Text(
            widget.wholeRecording
                ? (widget.recordingCoverageComplete?.call() == true
                    ? context.l10n.speakerWholeRecording
                    : context.l10n.speakerRecordingCoverage('scope', 0))
                : _isSegmentsExpanded && untaggedSegments.isNotEmpty
                    ? context.l10n.tagOtherSegmentsFromSpeaker(selectedUntaggedSegmentsCount, untaggedSegments.length)
                    : context.l10n.tagSpeakerIncludingLaterSpeech,
            style: OmiType.footnote,
          ),
          value: _applyToSpeaker,
          onChanged: (value) {
            setState(() {
              _toggledApplyToSpeaker = true;
              _applyToSpeaker = value ?? false;
              _isSegmentsExpanded = _applyToSpeaker && untaggedSegments.isNotEmpty;
              if (_applyToSpeaker) {
                _selectedSegmentIds = {..._selectedSegmentIds, ...untaggedSegments.map((s) => s.id)}.toList();
              } else {
                final untaggedIds = untaggedSegments.map((s) => s.id).toSet();
                _selectedSegmentIds.removeWhere((id) => untaggedIds.contains(id));
              }
            });
          },
          controlAffinity: ListTileControlAffinity.leading,
          dense: true,
          activeColor: Theme.of(context).colorScheme.secondary,
          checkColor: Theme.of(context).colorScheme.onSecondary,
          contentPadding: EdgeInsets.zero,
          secondary: InkWell(
            onTap: () {
              routeToPage(context, const UserPeoplePage());
            },
            child: Padding(
              padding: const EdgeInsets.only(right: 8.0),
              child: Text(
                context.l10n.managePeople,
                style: OmiType.footnote.copyWith(
                  color: OmiColors.textSecondary,
                  decoration: TextDecoration.underline,
                  decorationColor: OmiColors.textSecondary,
                ),
              ),
            ),
          ),
        ),
        if (_isSegmentsExpanded && untaggedSegments.isNotEmpty)
          Container(
            constraints: const BoxConstraints(maxHeight: 150),
            child: ListView.builder(
              shrinkWrap: true,
              itemCount: untaggedSegments.length,
              itemBuilder: (context, index) {
                final segment = untaggedSegments[index];
                return CheckboxListTile(
                  title: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(segment.text, maxLines: 2, overflow: TextOverflow.ellipsis, style: OmiType.caption),
                      const SizedBox(height: 4),
                      Text(
                        OmiDuration.offset(segment.start),
                        style: OmiType.caption.copyWith(color: OmiColors.textTertiary),
                      ),
                    ],
                  ),
                  value: _selectedSegmentIds.contains(segment.id),
                  onChanged: (bool? value) {
                    setState(() {
                      if (value == true) {
                        _selectedSegmentIds.add(segment.id);
                      } else {
                        _selectedSegmentIds.remove(segment.id);
                        _applyToSpeaker = false;
                      }
                    });
                  },
                  controlAffinity: ListTileControlAffinity.leading,
                  dense: true,
                  activeColor: Theme.of(context).colorScheme.secondary,
                  checkColor: Theme.of(context).colorScheme.onSecondary,
                );
              },
            ),
          ),
      ],
    );
  }

  Widget _buildSaveButton() {
    return OmiButton(
      label: context.l10n.save,
      expand: true,
      isLoading: loading,
      onPressed: !allowSave || loading || (_applyToSpeaker && _recordingPending)
          ? null
          : () async {
              setLoading(true);
              String personIdToAssign = selectedPerson;
              String personNameToAssign = selectedPersonName;

              if (_controller.text.isNotEmpty && selectedPerson.isEmpty) {
                personNameToAssign =
                    _controller.text.toString()[0].toUpperCase() + _controller.text.toString().substring(1);
                personIdToAssign = ''; // Indicates a new person
              }

              bool saved = false;
              try {
                saved = await widget.onSpeakerAssigned(
                  widget.speakerId,
                  personIdToAssign,
                  personNameToAssign,
                  List<String>.of(_selectedSegmentIds),
                  _applyToSpeaker,
                );
              } catch (_) {
                saved = false;
              }

              // Fire-and-forget recency tracking; new persons have no known id
              // yet and are recorded on their next assignment from this sheet.
              if (saved && personIdToAssign.isNotEmpty) {
                _recordSpeakerLabelUsage(personIdToAssign);
              }

              setLoading(false);
              if (mounted) {
                if (saved) {
                  Navigator.pop(context);
                } else {
                  setState(() => _saveFailed = true);
                }
              }
            },
    );
  }
}
