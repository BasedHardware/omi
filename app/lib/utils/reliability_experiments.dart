// Reliability experiments: candidate behaviour changes that stay off unless switched on.
//
// The released app's behaviour is the baseline. A proposed change to it lives
// in the same function it changes, behind `ReliabilityExperiments.enabled`,
// and does nothing until it is switched on. Mirrors
// backend/config/reliability_experiments.py, with which it shares names.
//
// Two sources switch a name on:
//  - the account's remote flags (services/experiments/reliability_flags.dart), in every build;
//  - a local selection (a compile-time define or a file in the app's Documents directory), only in
//    a debug build or a `local_dev` profile build. A released build ignores both.
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/services/experiments/reliability_flags.dart';

class ReliabilityExperiments {
  ReliabilityExperiments._();

  /// Selects every registered experiment.
  static const all = 'all';

  /// Optional file in the app's Documents directory: comma or newline
  /// separated names. When present it replaces the compile-time selection; an
  /// empty file selects nothing. Read only where [localSelectionAllowed].
  static const fileName = 'reliability_experiments.txt';

  /// `--dart-define=OMI_RELIABILITY_EXPERIMENTS=name,other` (or `all`).
  static const compileTimeValue = String.fromEnvironment('OMI_RELIABILITY_EXPERIMENTS');

  /// A local selection applies to a debug build and to a `local_dev` profile build (the build a
  /// developer installs against a local stack, which has no flag snapshot). Never to a released build.
  static const localSelectionAllowed = kDebugMode || String.fromEnvironment('OMI_APP_PROFILE') == 'local_dev';

  /// name -> what turning it on changes. Register here before using a name.
  static const Map<String, String> registered = {
    'shared_capture_receipts': 'For positioned mono WALs, reconcile durable Listen packs before multipart upload.',
    'receipt_long_poll': 'In the foreground, wait for the 16 newest uploaded jobs using completion notes and '
        'poll outstanding jobs once a minute as a backstop, honoring longer server hints. Off: paced GETs only.',
    'receipt_check_during_drain': 'While one upload or drain is in flight, accepted jobs are status-checked every '
        '20 s. Off: no status check until the drain ends.',
    'status_fetch_failure_isolated': 'An exception from one job status GET becomes a transient (or throttled) '
        'result and the pass continues. Off: the exception ends the reconcile pass.',
    'fast_end_feedback': 'After a conversation is ended (End Conversation, Finish, Wrap Up, the record button\'s '
        'stop or a pendant double-tap), two waiting requests (waitForConversationSummary) return it the moment it is '
        'committed with its outline and the moment its summary is stored; Home, the open conversation page and the '
        'processing page apply each answer. Off: they learn of both from their existing polls, and the endpoint is '
        'never called. No layout change.',
    'phone_recogniser_mute': 'Test only. The phone\'s own speech recogniser runs as usual and its results are '
        'dropped before display, so the display fallback words can be seen on a phone '
        'whose recogniser works. Off: its results show.',
    'wal_index_journal': 'The index of recorded audio files (wals.json) is saved by appending. Each save adds one '
        'checksummed record with the changed rows to wals.journal and flushes it, instead of writing the whole index. '
        'The whole index is written only at a checkpoint: after the first save for snapshots up to 4 MiB, or when the '
        'journal reaches 2,000 records or 4 MiB; the backup copy is refreshed there. wals.json keeps its format. '
        'Loading replays the journal on top of the snapshot it names and stops at the first record that does not '
        'check; this replay runs whether or not the experiment is on. Off: every save writes the whole index, as '
        'before, and the first such save removes a journal left from when it was on.',
  };

  static Set<String> _selected = localSelectionAllowed ? parse(compileTimeValue) : const {};
  static Set<String>? _override;
  static bool Function(String name) _remote = ReliabilityFlags.enabled;

  /// Names currently selected, including `all` and names this build does not know.
  static Set<String> get selected => Set.unmodifiable(_override ?? _selected);

  /// Selected names no code reads: a typo would otherwise silently run the baseline.
  static Set<String> get unknown => selected.where((name) => name != all && !registered.containsKey(name)).toSet();

  static bool enabled(String name) {
    if (!registered.containsKey(name)) {
      throw ArgumentError.value(name, 'name', 'Unregistered reliability experiment');
    }
    final names = _override ?? _selected;
    if (names.contains(name) || names.contains(all)) return true;
    // A test's selection is exact; otherwise the account's remote flag decides.
    return _override == null && _remote(name);
  }

  static Set<String> parse(String text) =>
      text.split(RegExp(r'[,\r\n]')).map((item) => item.trim()).where((item) => item.isNotEmpty).toSet();

  /// Reads the local selection once at start-up. Never throws: any failure leaves
  /// the compile-time selection in place. A released build reads nothing and returns at once.
  static Future<void> load({
    Future<Directory> Function() documentsDirectory = getApplicationDocumentsDirectory,
    String compileTime = compileTimeValue,
    bool allowed = localSelectionAllowed,
  }) async {
    if (!allowed) {
      _selected = const {};
      return;
    }
    var names = <String>{};
    try {
      names = parse(compileTime);
      final file = await (() async {
        final candidate = File('${(await documentsDirectory()).path}/$fileName');
        return await candidate.exists() ? await candidate.readAsString() : null;
      })()
          .timeout(const Duration(seconds: 2));
      if (file != null) names = parse(file);
    } catch (error) {
      debugPrint('ReliabilityExperiments: selection file unavailable: ${error.runtimeType}');
    }
    _selected = names;
    final unread = unknown;
    if (unread.isNotEmpty) debugPrint('ReliabilityExperiments: unknown names ignored: ${unread.join(', ')}');
  }

  /// Replaces the remote flag read in a test; `null` restores the account's flags.
  @visibleForTesting
  static void remoteForTesting(bool Function(String name)? read) => _remote = read ?? ReliabilityFlags.enabled;

  /// Replaces the selection in a test; `null` restores the loaded one.
  @visibleForTesting
  static void overrideForTesting(Set<String>? names) {
    for (final name in names ?? const <String>{}) {
      if (name != all && !registered.containsKey(name)) {
        throw ArgumentError.value(name, 'names', 'Unregistered reliability experiment');
      }
    }
    _override = names == null ? null : Set.of(names);
  }
}
