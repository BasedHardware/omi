// Loads the memories Omi saved from the guided first memory's recording, for the save screen.
// A failed load is reported as failed, never as "nothing saved", so a reader is never told wrongly.
import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/api/memories.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/pages/voice_profile/activation_capture.dart';

/// One ask for the memories of a conversation. [ok] false is a failed load, never "none yet".
@immutable
class GuidedMemoryLookup {
  const GuidedMemoryLookup({required this.ok, this.memories = const []});

  final bool ok;
  final List<Memory> memories;
}

/// Where the guided recording's memories come from.
abstract class GuidedMemorySource {
  /// The memories the recording that started listening at [since] made. [conversationId] is the
  /// recording's id when the phone learned it: an extra way in, never the only one.
  Future<GuidedMemoryLookup> memoriesFor({required DateTime since, String? conversationId});
}

/// The reader's memories from Omi's server that came from the guided recording, oldest first.
///
/// The server stores the finished conversation under a new id, so the phone's id rarely matches.
/// A memory counts when it came from a conversation and either its recording started after
/// listening started, or the server saved it after listening started from a recording begun shortly
/// before (the Omi records from the moment it connects, so a quiet reader's recording can start on an
/// earlier screen: the server dates a memory by its recording's start), or when its conversation id is
/// the one the phone has.
class ServerGuidedMemorySource implements GuidedMemorySource {
  ServerGuidedMemorySource({this.send});

  /// Tests stand in for the network.
  final Future<http.Response?> Function(String url, Map<String, String> headers)? send;

  /// The phone's and the server's clocks can differ a little.
  static const clockSlack = Duration(seconds: 30);

  /// How long before listening a recording may have started and still be this one: the Omi records
  /// from the moment it connects, through the screens before the questions. Older memories never count.
  static const recordingReach = Duration(minutes: 15);

  @override
  Future<GuidedMemoryLookup> memoriesFor({required DateTime since, String? conversationId}) async {
    // A new reader has few memories and the list is newest first, so one page holds these.
    final result = await getMemoriesResult(limit: 50, send: send);
    if (!result.ok) return const GuidedMemoryLookup(ok: false);
    final from = since.subtract(clockSlack);
    final id = conversationId?.trim() ?? '';
    final memories = result.memories
        // An edited fact can come back as a new memory; the one it replaced is marked, not deleted.
        .where((memory) {
      final source = memory.conversationId?.trim() ?? '';
      final startedSince = !memory.createdAt.isBefore(from);
      final savedSince = !memory.updatedAt.isBefore(from) && !memory.createdAt.isBefore(since.subtract(recordingReach));
      final fromThisTalk = (id.isNotEmpty && source == id) || (source.isNotEmpty && (startedSince || savedSince));
      return fromThisTalk && !memory.deleted && memory.invalidAt == null && (memory.supersededBy ?? '').trim().isEmpty;
    }).toList()
      ..sort((a, b) => a.createdAt.compareTo(b.createdAt));
    return GuidedMemoryLookup(ok: true, memories: memories);
  }
}

/// Sample memories for the demo capture ([DemoActivationCapture]); never touches the network.
class DemoGuidedMemorySource implements GuidedMemorySource {
  @override
  Future<GuidedMemoryLookup> memoriesFor({required DateTime since, String? conversationId}) async {
    if (conversationId != DemoActivationCapture.conversationId) return const GuidedMemoryLookup(ok: true);
    final now = DateTime.now();
    return GuidedMemoryLookup(ok: true, memories: [
      _sample('demo-memory-name', 'You like to be called Sam', now),
      _sample('demo-memory-plan', 'You need to send Maya the plan by Friday', now.add(const Duration(seconds: 1))),
    ]);
  }

  static Memory _sample(String id, String content, DateTime at) => Memory(
        id: id,
        uid: SharedPreferencesUtil().uid,
        content: content,
        category: MemoryCategory.manual,
        createdAt: at,
        updatedAt: at,
        conversationId: DemoActivationCapture.conversationId,
        visibility: MemoryVisibility.private,
      );
}

GuidedMemorySource defaultGuidedMemorySource() =>
    DemoActivationCapture.enabled ? DemoGuidedMemorySource() : ServerGuidedMemorySource();

/// Where the memories of the guided recording stand.
enum GuidedSaveState {
  /// The recording is closing and Omi is writing; asked again every [GuidedSaveWatcher.checkEvery].
  saving,

  /// At least one memory came back.
  found,

  /// The wait ran out with no memories and no failure; still asked now and then until
  /// [GuidedSaveWatcher.giveUpAfter].
  stillWriting,

  /// The wait ran out and the last ask failed: the reader can try again.
  failed,

  /// Omi decided the talk was not worth keeping.
  nothingSaved,
}

/// Waits for the recording to close, then asks for its memories until some arrive or [giveUpAfter]
/// ends the wait (ux-contract §17.9: no wait without an end; §17.2: a failure is never shown as
/// empty). It asks by time, so a recording whose id the phone never learned still finds them.
class GuidedSaveWatcher extends ChangeNotifier {
  GuidedSaveWatcher({
    required this.source,
    this.window = const Duration(seconds: 45),
    this.checkEvery = const Duration(seconds: 3),
    this.quietEvery = const Duration(seconds: 10),
    this.giveUpAfter = const Duration(minutes: 2),
    this.keepLookingAfterFound = const Duration(seconds: 20),
  });

  final GuidedMemorySource source;

  /// How long Saving waits before it says "still writing" (or "couldn't load").
  final Duration window;
  final Duration checkEvery;

  /// How often it still asks once the reader sees "still writing".
  final Duration quietEvery;

  /// After this, no more asks: the memories land in Memories on their own.
  final Duration giveUpAfter;

  /// How long it keeps asking every [checkEvery] once the first memories show; after that every
  /// [quietEvery] until [giveUpAfter]. One talk can end up in more than one conversation (a long quiet
  /// makes the server close one mid-way), and an earlier one's memories can be ready first: later ones
  /// join the list as they arrive.
  final Duration keepLookingAfterFound;

  GuidedSaveState _state = GuidedSaveState.saving;
  GuidedSaveState get state => _state;

  List<Memory> _memories = const [];
  List<Memory> get memories => _memories;

  /// Whether memories that arrive now will still show up here. False once the asks stopped.
  bool get stillChecking => !_stopped;

  /// When the recording started listening: memories made after it are this recording's.
  DateTime? _since;
  String? _conversationId;
  bool _lastAskOk = true;
  bool _asking = false;
  bool _quiet = false;
  bool _stopped = false;
  bool _paused = false;
  bool _hasEarlierPart = false;
  bool _disposed = false;
  Timer? _windowTimer;
  Timer? _giveUpTimer;
  Timer? _nextAsk;
  Timer? _keepLookingTimer;

  /// Starts the wait; [finishing] is the capture's one finish(), [since] when it started listening.
  /// [hasEarlierPart]: a long quiet closed an earlier part of the talk, which makes memories of its own
  /// whatever becomes of the last part.
  void start(Future<ActivationResult> finishing, {required DateTime since, bool hasEarlierPart = false}) {
    _since = since;
    _hasEarlierPart = hasEarlierPart;
    _openWindow();
    finishing.then(_finished, onError: (Object _) => _finished(null));
  }

  /// "Try Again" after a failed load: a new wait, asking right away.
  void retry() {
    if (_disposed || _state != GuidedSaveState.failed) return;
    _setState(GuidedSaveState.saving);
    _openWindow();
    _askNow();
  }

  /// What the reader saved in the edit sheet, by id: it wins over any answer from the server, so the
  /// screen never shows the words from before an edit while the server catches up.
  final Map<String, Memory> _edited = {};

  /// Rows an edit replaced with a new row (a knowledge-ledger edit): never shown again.
  final Set<String> _replacedByEdit = {};

  /// Where a new row from an edit belongs: the date of the row it replaced. Omi dates the new row when
  /// it is saved, which would move it to the end of the list.
  final Map<String, DateTime> _placeOf = {};

  /// Oldest first. Memories with the same date stay in the order already on screen, new ones after them.
  List<Memory> _inOrder(List<Memory> memories) {
    final onScreen = {for (final (i, m) in _memories.indexed) m.id: i};
    final places = [
      for (final (i, m) in memories.indexed)
        (memory: m, date: _placeOf[m.id] ?? m.createdAt, index: onScreen[m.id] ?? _memories.length + i),
    ]..sort((a, b) {
        final byDate = a.date.compareTo(b.date);
        return byDate != 0 ? byDate : a.index.compareTo(b.index);
      });
    return [for (final place in places) place.memory];
  }

  /// The reader saved [before] in the edit sheet. Omi's edit changes [before] itself, or saves
  /// [replacement] as a new row in its place; either way the row shows the saved words at once,
  /// whatever the next ask brings.
  void recordEdit(Memory before, {Memory? replacement}) {
    if (_disposed) return;
    stopLooking();
    if (replacement != null && replacement.id != before.id) {
      _replacedByEdit.add(before.id);
      _edited.remove(before.id);
      _edited[replacement.id] = replacement;
      _placeOf[replacement.id] = _placeOf[before.id] ?? before.createdAt;
      _memories = [for (final m in _memories) m.id == before.id ? replacement : m];
    } else {
      _edited[before.id] = before;
    }
    notifyListeners();
  }

  /// The reader opened a memory to edit: no new ask starts while the sheet is open. One already on
  /// its way may still add rows not shown yet, but never changes a row (saved words win). [refresh]
  /// still asks once after it.
  void stopLooking() {
    if (_state != GuidedSaveState.found || _stopped) return;
    _paused = true;
    _nextAsk?.cancel();
  }

  /// The reader closed the sheet without saving: the asks go on, until the same time limit.
  void resumeLooking() {
    if (_disposed || _stopped || !_paused) return;
    _paused = false;
    _nextAsk?.cancel();
    _nextAsk = Timer(_quiet ? quietEvery : checkEvery, _askNow);
  }

  /// Asks once more (after an edit). An edit can give a memory a new id: when the answer brings a
  /// row not shown before, it is the edited one, so the answer replaces the list. When it brings
  /// nothing new, rows it lacks are kept, so a row never vanishes while the server catches up. Rows
  /// the reader edited always show their saved words ([recordEdit]).
  Future<void> refresh() async {
    if (_since == null || _disposed) return;
    final lookup = await _lookup();
    if (_disposed || !lookup.ok || lookup.memories.isEmpty) return;
    final answer = [
      for (final m in lookup.memories)
        if (!_replacedByEdit.contains(m.id)) _edited[m.id] ?? m,
    ];
    final shown = {for (final m in _memories) m.id};
    final fresh = {for (final m in answer) m.id};
    final replaced = fresh.any((id) => !shown.contains(id));
    final kept = _memories.where((m) => !fresh.contains(m.id) && (!replaced || _edited.containsKey(m.id))).toList();
    _memories = _inOrder([...answer, ...kept]);
    notifyListeners();
  }

  void _openWindow() {
    _quiet = false;
    _stopped = false;
    _lastAskOk = true;
    _windowTimer?.cancel();
    _windowTimer = Timer(window, _windowEnded);
    _giveUpTimer?.cancel();
    _giveUpTimer = Timer(giveUpAfter, () {
      _stop();
      // The screen drops its "they'll show up here" note.
      notifyListeners();
    });
  }

  void _finished(ActivationResult? result) {
    if (_disposed || _state == GuidedSaveState.found) return;
    if (result != null && result.discarded && !_hasEarlierPart) {
      _stop();
      _setState(GuidedSaveState.nothingSaved);
      return;
    }
    // Often null when the recording took longer than finish() waits: the asks go by time anyway.
    _conversationId = result?.conversationId;
    _askNow();
  }

  Future<void> _askNow() async {
    if (_since == null || _asking || _stopped || _paused || _disposed) return;
    _nextAsk?.cancel();
    _asking = true;
    final lookup = await _lookup();
    _asking = false;
    if (_disposed) return;
    _lastAskOk = lookup.ok;
    if (lookup.ok && lookup.memories.isNotEmpty) {
      if (_state != GuidedSaveState.found) {
        _windowTimer?.cancel();
        // A late first find comes while the asks are slow: back to [checkEvery] for the ones after it.
        _quiet = false;
        _keepLookingTimer = Timer(keepLookingAfterFound, () => _quiet = true);
        _memories = lookup.memories;
        _setState(GuidedSaveState.found);
      } else if (_addNew(lookup.memories)) {
        notifyListeners();
      }
      if (!_stopped && !_paused) _nextAsk = Timer(_quiet ? quietEvery : checkEvery, _askNow);
      return;
    }
    if (_stopped || _paused || _state == GuidedSaveState.failed) return;
    _nextAsk = Timer(_quiet ? quietEvery : checkEvery, _askNow);
  }

  /// Adds the memories not shown yet; a row already shown, or one an edit replaced, is left as it is.
  bool _addNew(List<Memory> answer) {
    final shown = {for (final m in _memories) m.id};
    final added = [
      for (final m in answer)
        if (!shown.contains(m.id) && !_replacedByEdit.contains(m.id)) _edited[m.id] ?? m,
    ];
    if (added.isEmpty) return false;
    _memories = _inOrder([..._memories, ...added]);
    return true;
  }

  Future<GuidedMemoryLookup> _lookup() async {
    try {
      return await source.memoriesFor(since: _since!, conversationId: _conversationId);
    } catch (_) {
      return const GuidedMemoryLookup(ok: false);
    }
  }

  void _windowEnded() {
    if (_disposed || _state != GuidedSaveState.saving) return;
    if (_lastAskOk) {
      _quiet = true;
      _setState(GuidedSaveState.stillWriting);
      return;
    }
    _nextAsk?.cancel();
    _setState(GuidedSaveState.failed);
  }

  void _stop() {
    _stopped = true;
    _windowTimer?.cancel();
    _giveUpTimer?.cancel();
    _nextAsk?.cancel();
    _keepLookingTimer?.cancel();
  }

  void _setState(GuidedSaveState state) {
    _state = state;
    notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    _stop();
    super.dispose();
  }
}
