/// A sparse sample of completed recording/upload intervals for product analytics.
/// Never replays disk or support-report rows. Both endpoints must belong to the
/// same admitted identity and build. Retiring an owner clears the endpoints and preserves the process-wide cap.
class ResourceReleaseSampler {
  static const eventName = 'Mobile Recording Resource Sample';
  String? _previousBuild;
  String? _previousJournal;
  int? _lastSentTick;

  void clearEndpoints() {
    _previousBuild = null;
    _previousJournal = null;
  }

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
      'trigger': 'system',
      if (interval['app_state'] case final String state) 'interval_app_state': state,
      if (interval['network'] case final String network) 'interval_network': network,
      'observation_build': admittedBuild,
      'wal_journal_setting': journal == previousJournal ? journal : 'mixed',
      'observed_ms': duration,
      for (final key in const [
        'mode',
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
