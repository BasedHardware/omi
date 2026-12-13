// Loads the memories Omi saved from the guided first memory's conversation, for the save screen.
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
  Future<GuidedMemoryLookup> memoriesFor(String conversationId);
}

/// The reader's memories from Omi's server that came from [conversationId], oldest first.
class ServerGuidedMemorySource implements GuidedMemorySource {
  ServerGuidedMemorySource({this.send});

  /// Tests stand in for the network.
  final Future<http.Response?> Function(String url, Map<String, String> headers)? send;

  @override
  Future<GuidedMemoryLookup> memoriesFor(String conversationId) async {
    // A new reader has few memories and the list is newest first, so one page holds these.
    final result = await getMemoriesResult(limit: 50, send: send);
    if (!result.ok) return const GuidedMemoryLookup(ok: false);
    final memories = result.memories
        // An edited fact can come back as a new memory; the one it replaced is marked, not deleted.
        .where((memory) =>
            memory.conversationId == conversationId &&
            !memory.deleted &&
            memory.invalidAt == null &&
            (memory.supersededBy ?? '').trim().isEmpty)
        .toList()
      ..sort((a, b) => a.createdAt.compareTo(b.createdAt));
    return GuidedMemoryLookup(ok: true, memories: memories);
  }
}

/// Sample memories for the demo capture ([DemoActivationCapture]); never touches the network.
class DemoGuidedMemorySource implements GuidedMemorySource {
  @override
  Future<GuidedMemoryLookup> memoriesFor(String conversationId) async {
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

/// Waits for the recording to close, then asks for its memories until some arrive or the wait ends
/// (ux-contract §17.9: no wait without an end; §17.2: a failure is never shown as empty).
class GuidedSaveWatcher extends ChangeNotifier {
  GuidedSaveWatcher({
    required this.source,
    this.window = const Duration(seconds: 45),
    this.checkEvery = const Duration(seconds: 3),
    this.quietEvery = const Duration(seconds: 10),
    this.giveUpAfter = const Duration(minutes: 2),
  });

  final GuidedMemorySource source;

  /// How long Saving waits before it says "still writing" (or "couldn't load").
  final Duration window;
  final Duration checkEvery;

  /// How often it still asks once the reader sees "still writing".
  final Duration quietEvery;

  /// After this, no more asks: the memories land in Memories on their own.
  final Duration giveUpAfter;

  GuidedSaveState _state = GuidedSaveState.saving;
  GuidedSaveState get state => _state;

  List<Memory> _memories = const [];
  List<Memory> get memories => _memories;

  /// Whether memories that arrive now will still show up here. False once the asks stopped, or
  /// when Omi could not tell which conversation the talk became.
  bool get stillChecking => _conversationId != null && !_stopped;

  String? _conversationId;
  bool _lastAskOk = true;
  bool _asking = false;
  bool _quiet = false;
  bool _stopped = false;
  bool _disposed = false;
  Timer? _windowTimer;
  Timer? _giveUpTimer;
  Timer? _nextAsk;

  /// Starts the wait; [finishing] is the capture's one finish().
  void start(Future<ActivationResult> finishing) {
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

  /// Asks once more (after an edit). An edit can give a memory a new id: when the answer brings a
  /// row not shown before, it is the edited one, so the answer replaces the list. When it brings
  /// nothing new, rows it lacks are kept, so a row never vanishes while the server catches up.
  Future<void> refresh() async {
    final id = _conversationId;
    if (id == null || _disposed) return;
    final lookup = await _lookup(id);
    if (_disposed || !lookup.ok || lookup.memories.isEmpty) return;
    final shown = {for (final m in _memories) m.id};
    final fresh = {for (final m in lookup.memories) m.id};
    final replaced = fresh.any((id) => !shown.contains(id));
    final kept = replaced ? const <Memory>[] : _memories.where((m) => !fresh.contains(m.id)).toList();
    _memories = [...lookup.memories, ...kept]..sort((a, b) => a.createdAt.compareTo(b.createdAt));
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
    if (result != null && result.discarded) {
      _stop();
      _setState(GuidedSaveState.nothingSaved);
      return;
    }
    _conversationId = result?.conversationId;
    if (_conversationId == null) {
      // Omi could not tell which conversation the talk became, so nothing here can find its
      // memories: say so now instead of waiting. They still land in Memories.
      _stop();
      _setState(GuidedSaveState.stillWriting);
      return;
    }
    _askNow();
  }

  Future<void> _askNow() async {
    final id = _conversationId;
    if (id == null || _asking || _stopped || _disposed) return;
    _nextAsk?.cancel();
    _asking = true;
    final lookup = await _lookup(id);
    _asking = false;
    if (_disposed) return;
    _lastAskOk = lookup.ok;
    if (lookup.ok && lookup.memories.isNotEmpty) {
      _stop();
      _memories = lookup.memories;
      _setState(GuidedSaveState.found);
      return;
    }
    if (_stopped || _state == GuidedSaveState.failed) return;
    _nextAsk = Timer(_quiet ? quietEvery : checkEvery, _askNow);
  }

  Future<GuidedMemoryLookup> _lookup(String id) async {
    try {
      return await source.memoriesFor(id);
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
