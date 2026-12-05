/// A sparse sample of completed recording/upload intervals for product analytics.
/// Never replays disk or support-report rows. Both endpoints must belong to the
/// same admitted identity and build. The owner replaces this sampler on retirement.
class ResourceReleaseSampler {
  static const eventName = 'Mobile Recording Resource Sample';
  String? _previousBuild;
  String? _previousJournal;
  int? _lastSentTick;

  static Future<void> publish(
    Map<String, Object> sample, {
    required Future<bool> Function() refresh,
    required bool Function() stillEligible,
    required void Function(Map<String, Object>) send,
  }) async {
    if (await refresh() && stillEligible()) send(sample);
  }

  Map<String, Object>? observe({
    required Map<String, Object>? interval,
    required int tick,
    required String? admittedBuild,
    required String journal,
  }) {
    final previousBuild = _previousBuild;
    final previousJournal = _previousJournal;
    _previousBuild = admittedBuild;
    _previousJournal = journal;
    if (interval == null || admittedBuild == null || admittedBuild != previousBuild) return null;
    final duration = (interval['end_ms'] as int) - (interval['start_ms'] as int);
    if (duration < Duration.millisecondsPerMinute) return null;
    final lastSent = _lastSentTick;
    if (lastSent != null && tick - lastSent < Duration.millisecondsPerHour) return null;
    _lastSentTick = tick;
    return {
      'trigger': 'background',
      'observation_build': admittedBuild,
      'wal_journal_setting': journal == previousJournal ? journal : 'mixed',
      'observed_ms': duration,
      for (final key in const [
        'mode',
        'app_state',
        'network',
        'cpu_ms',
        'rss_start_bytes',
        'rss_end_bytes',
        'wal_written_bytes',
        'batch_body_attempted_bytes',
        'ble_bytes',
        'websocket_bytes',
        'unplugged_endpoint_drop_pp',
      ])
        if (interval[key] case final Object value) key: value,
    };
  }
}
