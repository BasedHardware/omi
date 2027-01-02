import 'dart:async';

import 'package:just_audio/just_audio.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/providers/base_provider.dart';
import 'package:omi/utils/logger.dart';

class PeopleProvider extends BaseProvider {
  PeopleProvider({
    Future<bool> Function(String, String)? renamePerson,
    Future<Person?> Function(String)? addPerson,
    Future<PeopleListResponse?> Function()? loadPeople,
    Future<bool> Function(String, int, String)? deleteSample,
    Future<bool> Function(String)? deletePersonById,
    Future<bool> Function(String, bool)? setPinned,
    void Function(ApiFallbackEvent)? fallback,
    Stream<PlayerState>? samplePlayerStates,
    Future<void> Function(String)? loadSample,
  })  : _samplePlayerStates = samplePlayerStates,
        _loadSample = loadSample,
        _deletePersonById = deletePersonById ?? deletePerson,
        _setPinned = setPinned ?? setPersonPinned,
        _renamePerson = renamePerson ?? updatePersonName,
        _addPerson = addPerson ?? createPerson,
        _loadPeople = loadPeople ?? (() => getAllPeople(includeStats: true)),
        _fallback = fallback ?? recordFallback,
        _deleteSample = deleteSample ?? deletePersonSpeechSample;
  final Future<PeopleListResponse?> Function() _loadPeople;
  final void Function(ApiFallbackEvent) _fallback;
  final Future<bool> Function(String, String) _renamePerson;
  final Future<Person?> Function(String) _addPerson;
  final Future<bool> Function(String, int, String) _deleteSample;
  final Future<bool> Function(String) _deletePersonById;
  final Future<bool> Function(String, bool) _setPinned;
  final Stream<PlayerState>? _samplePlayerStates;
  final Future<void> Function(String)? _loadSample;
  List<Person> people = SharedPreferencesUtil().cachedPeople;
  bool statsTruncated = SharedPreferencesUtil().cachedPeopleStatsTruncated;
  Map<String, List<String>> samplesUrl = {};

  final AudioPlayer _audioPlayer = AudioPlayer();
  int? currentPlayingPersonIndex;
  int? currentPlayingIndex;
  bool isPlaying = false;

  /// True when the last load failed; the list then shows what was cached, or an error state.
  bool loadFailed = false;
  StreamSubscription<PlayerState>? _playerStateSubscription;
  bool _disposed = false;
  bool _confidenceLoaded = false;

  Future<void> initialize() {
    loading = true;
    notifyListeners();
    if (_playerStateSubscription == null) {
      _setupAudioPlayerListeners();
    }
    return setPeople();
  }

  /// Pull-to-refresh: reloads without the first-load spinner.
  Future<void> refresh() => setPeople();

  int _sessionGeneration = 0;

  void clearUserData() {
    _sessionGeneration++;
    _samplePositionsUnknown = false;
    _pinOperations.clear();
    _pendingPins.clear();
    _refreshPins = null;
    loading = false;
    loadFailed = false;
    _confidenceLoaded = false;
    statsTruncated = false;
    people = [];
    selectedIds.clear();
    selecting = false;
    samplesUrl = {};
    currentPlayingPersonIndex = null;
    currentPlayingIndex = null;
    isPlaying = false;
    _audioPlayer.stop();
    notifyListeners();
  }

  Future<void> setPeople() async {
    _confidenceLoaded = false;
    notifyListeners();
    // Only the latest read can update the list. An older one may predate a sample deletion.
    final savedPins = _refreshPins = <String, DateTime?>{};
    final PeopleListResponse? value;
    try {
      value = await _loadPeople();
      if (!identical(_refreshPins, savedPins)) return;
    } finally {
      if (identical(_refreshPins, savedPins)) _refreshPins = null;
    }
    loading = false;
    loadFailed = value == null;
    if (value != null) {
      _confidenceLoaded = true;
      final fetched = value.statsTruncated
          ? preserveCachedPeopleStats(
              value.people,
              SharedPreferencesUtil().cachedPeople,
            )
          : value.people;
      final server = savedPins.isEmpty ? fetched : _withPins(fetched, savedPins).toList();
      people = [
        ...server.map(_withPendingPin),
        ...people.where((person) => person.id.startsWith('optimistic-person:')),
      ];
      SharedPreferencesUtil().cachedPeople = server;
      statsTruncated = value.statsTruncated;
      SharedPreferencesUtil().cachedPeopleStatsTruncated = value.statsTruncated;
      if (value.statsTruncated) {
        _fallback(
          const ApiFallbackEvent(
            reason: ApiFallbackReason.staleData,
            outcome: ApiFallbackOutcome.degraded,
          ),
        );
      }
    }
    Logger.debug("${SharedPreferencesUtil().cachedPeople.length} people");
    notifyListeners();
  }

  void _setupAudioPlayerListeners() {
    _playerStateSubscription = (_samplePlayerStates ?? _audioPlayer.playerStateStream).listen((playerState) {
      if (_disposed) return;
      if (playerState.processingState == ProcessingState.completed) {
        currentPlayingPersonIndex = null;
        currentPlayingIndex = null;
        isPlaying = false;
        // Nothing else rebuilds the sample row when a sample ends, so without this it keeps its pause icon.
        notifyListeners();
      }
    });
  }

  /// Throws when the sample cannot be loaded.
  Future<void> playPause(int personIdx, int sampleIdx, String fileUrl) async {
    if (currentPlayingPersonIndex == personIdx && currentPlayingIndex == sampleIdx) {
      if (isPlaying) {
        _audioPlayer.pause();
        isPlaying = false;
      } else {
        _audioPlayer.play();
        isPlaying = true;
      }
      notifyListeners();
    } else {
      _audioPlayer.stop();
      // The sample that was playing has stopped, whether or not the next one loads.
      currentPlayingPersonIndex = null;
      currentPlayingIndex = null;
      isPlaying = false;
      notifyListeners();
      final generation = _sessionGeneration;
      try {
        await (_loadSample ?? _audioPlayer.setUrl)(fileUrl);
      } on PlayerInterruptedException {
        return; // Another sample was tapped while this one loaded.
      }
      if (generation != _sessionGeneration) return;
      currentPlayingPersonIndex = personIdx;
      currentPlayingIndex = sampleIdx;
      isPlaying = true; // setState?
      notifyListeners();
      await _audioPlayer.play();
    }
  }

  Future<Person?> createPersonProvider(String name) async {
    if (loading) return null;
    loading = true;
    notifyListeners();

    final generation = _sessionGeneration;
    Person? newPerson = await _addPerson(name);
    if (generation != _sessionGeneration) return null;
    if (newPerson == null) {
      loading = false;
      notifyListeners();
      return null;
    }

    people.add(newPerson);
    people.sort((a, b) => a.name.compareTo(b.name));
    _cachePeople();

    loading = false;
    notifyListeners();
    return newPerson;
  }

  /// Takes the voice-learning state from a fresher read of one person (a voice that finished
  /// learning while its page was open).
  void updateVoiceState(Person fresh) {
    final index = people.indexWhere((p) => p.id == fresh.id);
    if (index == -1) return;
    people[index] = people[index].withVoiceOf(fresh);
    SharedPreferencesUtil().replaceCachedPerson(_confirmedPerson(people[index]));
    notifyListeners();
  }

  void addOptimisticPerson(Person person) {
    people.add(person);
    notifyListeners();
  }

  void removeOptimisticPerson(String id) {
    people.removeWhere((person) => person.id == id);
    notifyListeners();
  }

  /// False when the server did not take the new name; the old one stays.
  Future<bool> updatePersonProvider(Person person, String name) async {
    if (loading) return false;
    loading = true;
    notifyListeners();

    final generation = _sessionGeneration;
    final updated = await _renamePerson(person.id, name);
    if (generation != _sessionGeneration) return false;
    final index = people.indexWhere((p) => p.id == person.id);
    if (updated && index != -1) {
      people[index] = people[index].copyWith(name: name, updatedAt: DateTime.now());
      people.sort((a, b) => a.name.compareTo(b.name));
      _cachePeople();
    }

    loading = false;
    notifyListeners();
    return updated;
  }

  Future<void> _sampleDeletes = Future.value();

  /// A delete was sent and its answer is unknown, so the positions in [people] may be wrong.
  bool _samplePositionsUnknown = false;

  /// Deletes the sample stored at [sampleUrl]. The server addresses samples by position, and every
  /// delete moves the ones after it, so deletes run one at a time and look the position up last.
  Future<void> deletePersonSample(String personId, String sampleUrl) {
    final generation = _sessionGeneration;
    Future<void> run() => _deletePersonSampleNow(personId, sampleUrl, generation);
    // A delete that threw must not stop the ones queued behind it.
    return _sampleDeletes = _sampleDeletes.then((_) => run(), onError: (_) => run());
  }

  /// A signed URL is reissued on refresh; its path names the sample.
  static String _samplePath(String url) => url.split('?').first;

  Future<void> _deletePersonSampleNow(String personId, String sampleUrl, int generation) async {
    if (generation != _sessionGeneration) return;
    if (_samplePositionsUnknown && !await _reloadSamplePositions(generation)) return;
    int personIndex() => people.indexWhere((person) => person.id == personId);
    int sampleIndex(int personIdx) => personIdx < 0
        ? -1
        : (people[personIdx].speechSamples ?? const <String>[])
            .indexWhere((url) => _samplePath(url) == _samplePath(sampleUrl));

    final sentIdx = sampleIndex(personIndex());
    if (sentIdx < 0) return;
    _samplePositionsUnknown = true;
    bool success = await _deleteSample(personId, sentIdx, Uri.parse(sampleUrl).pathSegments.last);
    if (generation != _sessionGeneration) return;
    if (success) {
      _samplePositionsUnknown = false;
      final personIdx = personIndex();
      final sampleIdx = sampleIndex(personIdx);
      if (sampleIdx < 0) return;
      final person = people[personIdx];
      final samples = [...person.speechSamples!]..removeAt(sampleIdx);
      final transcripts = person.speechSampleTranscripts;
      people[personIdx] = Person.fromJson({
        ...person.toJson(),
        'speech_samples': samples,
        if (transcripts != null && sampleIdx < transcripts.length)
          'speech_sample_transcripts': [...transcripts]..removeAt(sampleIdx),
        if (samples.isEmpty) 'voice_readiness': 'not_learned',
      });
      SharedPreferencesUtil().replaceCachedPerson(_confirmedPerson(people[personIdx]));
      await setPeople();
      if (generation != _sessionGeneration) return;
      notifyListeners();
    } else {
      Logger.debug('Failed to delete speech sample at index: $sentIdx');
      await _reloadSamplePositions(generation);
    }
  }

  /// Until this succeeds no other sample is deleted: its position could name the wrong one.
  Future<bool> _reloadSamplePositions(int generation) async {
    await setPeople();
    if (generation != _sessionGeneration || _refreshPins != null || loadFailed) return false;
    _samplePositionsUnknown = false;
    return true;
  }

  Future<void> deletePersonProvider(Person person) async {
    people.remove(person);
    _cachePeople();
    notifyListeners();

    final generation = _sessionGeneration;
    try {
      if (await _deletePersonById(person.id)) return;
    } catch (e) {
      Logger.debug('Failed to delete person ${person.id}: $e');
    }
    if (generation != _sessionGeneration) return;
    if (!people.any((p) => p.id == person.id)) {
      people.add(person);
      people.sort((a, b) => a.name.compareTo(b.name));
      _cachePeople();
      notifyListeners();
    }
  }

  // ---- Pinning and clean-up ----

  final Map<String, Future<bool>> _pinOperations = {};
  // A null timestamp means unpin. Pending changes are shown but not cached.
  final _pendingPins = <String, ({DateTime? at, Person confirmed})>{};
  Map<String, DateTime?>? _refreshPins;

  Person _withPendingPin(Person fresh) {
    final pending = _pendingPins[fresh.id];
    if (pending == null) return fresh;
    _pendingPins[fresh.id] = (at: pending.at, confirmed: fresh);
    return fresh.copyWith(pinned: pending.at != null, pinnedAt: () => pending.at);
  }

  // Another edit can persist the whole list while a pin request is still in flight.
  Person _confirmedPerson(Person person) {
    final confirmed = _pendingPins[person.id]?.confirmed;
    if (confirmed == null) return person;
    return person.copyWith(pinned: confirmed.pinned, pinnedAt: () => confirmed.pinnedAt);
  }

  void _cachePeople() {
    SharedPreferencesUtil().cachedPeople =
        people.where((person) => !person.id.startsWith('optimistic-person:')).map(_confirmedPerson).toList();
  }

  Iterable<Person> _withPins(List<Person> rows, Map<String, DateTime?> pins) => rows.map((person) {
        if (!pins.containsKey(person.id)) return person;
        final at = pins[person.id];
        return person.copyWith(pinned: at != null, pinnedAt: () => at);
      });

  /// Pins or unpins at once and rolls back when the server refuses. Returns true when stored.
  Future<bool> setPinned(String personId, bool pinned) {
    final previous = _pinOperations[personId];
    final generation = _sessionGeneration;
    final operation = previous == null
        ? _applyPinned(personId, pinned)
        : previous.then<bool>((_) {
            if (generation != _sessionGeneration) return false;
            return _applyPinned(personId, pinned);
          });
    _pinOperations[personId] = operation;
    operation.whenComplete(() {
      if (identical(_pinOperations[personId], operation)) _pinOperations.remove(personId);
    }).ignore();
    return operation;
  }

  Future<bool> _applyPinned(String personId, bool pinned) async {
    final index = people.indexWhere((p) => p.id == personId);
    if (index == -1) return false;
    final before = people[index];
    if (before.pinned == pinned) return true;
    final at = pinned ? DateTime.now() : null;
    _pendingPins[personId] = (at: at, confirmed: before);
    people[index] = before.copyWith(pinned: pinned, pinnedAt: () => at);
    selectedIds.remove(personId);
    notifyListeners();
    final generation = _sessionGeneration;
    bool ok;
    try {
      ok = await _setPinned(personId, pinned);
    } catch (e) {
      Logger.debug('Failed to pin person $personId: $e');
      ok = false;
    }
    if (generation != _sessionGeneration) return false;
    if (ok) {
      _refreshPins?[personId] = at;
      final cached = SharedPreferencesUtil().cachedPeople;
      final saved = cached.indexWhere((p) => p.id == personId);
      if (saved != -1) {
        cached[saved] = cached[saved].copyWith(pinned: pinned, pinnedAt: () => at);
        SharedPreferencesUtil().cachedPeople = cached;
      }
    } else {
      final current = people.indexWhere((p) => p.id == personId);
      if (current != -1) {
        people[current] = _confirmedPerson(people[current]);
      }
    }
    _pendingPins.remove(personId);
    if (!ok) notifyListeners();
    return ok;
  }

  /// Unverified, unpinned people: what Clean Up offers to delete. Pinned people are never included.
  List<Person> get cleanUpCandidates => !_confidenceLoaded
      ? []
      : people
          .where(
            (p) => !p.pinned && p.confidence == 'unverified' && !p.id.startsWith('optimistic-person:'),
          )
          .toList();

  // ---- Multi-select ----

  final Set<String> selectedIds = {};
  bool selecting = false;

  void beginSelection([String? personId]) {
    selecting = true;
    selectedIds
      ..clear()
      ..addAll(
        personId == null || people.any((p) => p.id == personId && p.pinned) ? const [] : [personId],
      );
    notifyListeners();
  }

  /// Selects every listed person except pinned ones, which are deleted one at a time from their page.
  void selectAll(Iterable<String> personIds) {
    final pinned = {
      for (final p in people)
        if (p.pinned) p.id,
    };
    selectedIds.addAll(personIds.where((id) => !pinned.contains(id)));
    notifyListeners();
  }

  void deselectAll(Iterable<String> personIds) {
    selectedIds.removeAll(personIds);
    notifyListeners();
  }

  void toggleSelected(String personId) {
    if (people.any((p) => p.id == personId && p.pinned)) return;
    if (!selectedIds.remove(personId)) selectedIds.add(personId);
    notifyListeners();
  }

  void endSelection() {
    selecting = false;
    selectedIds.clear();
    notifyListeners();
  }

  /// Deletes the selected people, one request each (a person's samples go with them). People whose
  /// request fails stay in the list and selected. Returns how many were deleted.
  Future<int> deleteSelected() => deletePeople(selectedIds.toList());

  Future<int> deletePeople(
    List<String> personIds, {
    bool allowPinned = false,
  }) async {
    allowPinned = allowPinned && personIds.toSet().length == 1;
    personIds = personIds
        .toSet()
        .where(
          (id) => people.any((p) => p.id == id && (!p.pinned || allowPinned)),
        )
        .toList();
    final generation = _sessionGeneration;
    final results = await Future.wait(
      personIds.map((id) async {
        try {
          return await _deletePersonById(id);
        } catch (e) {
          Logger.debug('Failed to delete person $id: $e');
          return false;
        }
      }),
    );
    if (generation != _sessionGeneration) return 0;
    final deleted = <String>{
      for (final (i, ok) in results.indexed)
        if (ok) personIds[i],
    };
    people.removeWhere((person) => deleted.contains(person.id));
    selectedIds.removeAll(deleted);
    if (selectedIds.isEmpty) selecting = false;
    _cachePeople();
    notifyListeners();
    return deleted.length;
  }

  @override
  void dispose() {
    _disposed = true;
    _sessionGeneration++;
    _refreshPins = null;
    unawaited(_playerStateSubscription?.cancel());
    _playerStateSubscription = null;
    unawaited(_audioPlayer.dispose());
    super.dispose();
  }
}
