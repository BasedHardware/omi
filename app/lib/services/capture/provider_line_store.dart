import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:uuid/uuid.dart';

/// Provisional live lines for custom STT. The provider's final text reaches the phone well before
/// Omi echoes it back as segments, so each final shows here at once and is retired when Omi's echo
/// of the same words arrives. View-only: never in `segments`, never persisted, no server id.
class ProviderLineStore {
  static const idPrefix = 'provisional-provider:';

  /// Share of a line's words an echo must carry to count as the same speech.
  static const matchShare = 0.8;
  static const maxLines = 500;

  static const _uuid = Uuid();
  static final _nonWord = RegExp(r"[^\p{L}\p{N}]+", unicode: true);
  static final _apostrophe = RegExp("['’]");

  final List<_ProviderLine> _lines = [];
  int _version = 0;

  Object? _mergedKey;
  List<TranscriptSegment>? _merged;

  bool get isEmpty => _lines.isEmpty;
  List<TranscriptSegment> get lines => [for (final line in _lines) line.segment];

  static bool isProvisional(String segmentId) => segmentId.startsWith(idPrefix);

  static Set<String> _words(String text) =>
      text.toLowerCase().replaceAll(_apostrophe, '').split(_nonWord).where((word) => word.isNotEmpty).toSet();

  /// Adds the provider's segments after [after], the latest end already shown, so they sort below it.
  /// Provider times count from the provider stream's start, which the session clock does not share.
  void add(List<Map<String, dynamic>> raw, {required int now, required double after}) {
    var cursor = _lines.isNotEmpty && _lines.last.segment.end > after ? _lines.last.segment.end : after;
    var added = false;
    for (final segment in raw) {
      final text = segment['text']?.toString().trim() ?? '';
      final words = _words(text);
      if (words.isEmpty) continue;
      final rawStart = (segment['start'] as num?)?.toDouble() ?? 0;
      final rawEnd = (segment['end'] as num?)?.toDouble() ?? rawStart;
      final start = cursor + 0.001;
      final end = start + (rawEnd > rawStart ? rawEnd - rawStart : 0);
      cursor = end;
      final speakerId = (segment['speaker_id'] as num?)?.toInt();
      _lines.add(_ProviderLine(
        segment: TranscriptSegment(
          id: '$idPrefix${_uuid.v4()}',
          text: text,
          speaker: segment['speaker']?.toString(),
          speakerId: speakerId ?? 0,
          isUser: segment['is_user'] == true,
          personId: null,
          start: start,
          end: end,
          translations: [],
        ),
        addedAt: now,
        words: words,
      ));
      added = true;
    }
    if (!added) return;
    if (_lines.length > maxLines) _lines.removeRange(0, _lines.length - maxLines);
    _version++;
  }

  /// Drops each line whose words Omi echoed. Only server segments that arrived (or were updated) at
  /// or after the line count, and lines match oldest first with each match using up the words it
  /// retired, so a lagging echo of an earlier line cannot also retire a later line sharing its words.
  bool retireEchoed(Iterable<TranscriptSegment> server, int? Function(String segmentId) arrivedAt) {
    if (_lines.isEmpty) return false;
    final arrivals = [
      for (final segment in server)
        if (arrivedAt(segment.id) case final at?) (at: at, end: segment.end, words: _words(segment.text)),
    ];
    if (arrivals.isEmpty) return false;
    final before = _lines.length;
    var echoEnd = double.negativeInfinity;
    _lines.removeWhere((line) {
      final eligible = [
        for (final arrival in arrivals)
          if (arrival.at >= line.addedAt) arrival
      ];
      final hits = line.words.where((word) => eligible.any((arrival) => arrival.words.contains(word))).toSet();
      if (hits.length < line.words.length * matchShare) return false;
      for (final arrival in eligible) {
        arrival.words.removeAll(hits);
        if (arrival.end > echoEnd) echoEnd = arrival.end;
      }
      return true;
    });
    if (_lines.length == before) return false;
    // The echo carries the real session time, later than the cursor-based guess, so lines still
    // waiting move below it instead of sorting above the speech they followed.
    var cursor = echoEnd;
    for (final line in _lines) {
      if (line.segment.start > cursor) break;
      final duration = line.segment.end - line.segment.start;
      line.segment.start = cursor + 0.001;
      line.segment.end = line.segment.start + duration;
      cursor = line.segment.end;
    }
    _version++;
    return true;
  }

  void clear() {
    if (_lines.isEmpty) return;
    _lines.clear();
    _version++;
  }

  /// [server] (sorted by start) with the provisional lines merged in by start. The same list is
  /// returned while neither side changed, so the screen's memoized derivations stay valid.
  List<TranscriptSegment> merge(List<TranscriptSegment> server, int serverVersion) {
    final key = (identityHashCode(server), server.length, serverVersion, _version);
    final cached = _merged;
    if (cached != null && _mergedKey == key) return cached;
    final merged = <TranscriptSegment>[];
    var i = 0;
    var j = 0;
    while (i < server.length || j < _lines.length) {
      if (j >= _lines.length || (i < server.length && server[i].start <= _lines[j].segment.start)) {
        merged.add(server[i++]);
      } else {
        merged.add(_lines[j++].segment);
      }
    }
    _mergedKey = key;
    return _merged = merged;
  }
}

class _ProviderLine {
  _ProviderLine({required this.segment, required this.addedAt, required this.words});

  final TranscriptSegment segment;
  final int addedAt;
  final Set<String> words;
}
