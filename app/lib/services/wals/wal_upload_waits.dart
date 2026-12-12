part of 'wal.dart';

/// The wait after a paced refusal: the first one when the server names none, and the bounds of
/// every one. Each further refusal doubles the wait up to the longest, which then repeats for good.
const int walRefusalWaitFirstSeconds = 15 * 60;
const int walRefusalWaitShortestSeconds = 30;
const int walRefusalWaitLongestSeconds = 6 * 60 * 60;

/// The two waits a server answer can leave on a pending recording. Both keep it out of the
/// automatic drain only: the audio stays on the phone and in the queue, and a deliberate
/// single-recording upload still goes through.
extension WalUploadWaits on Wal {
  /// Records one `record_capture_pending` answer. The server asks for its longest
  /// wait only for bytes it has already compared, so from the fourth answer in a
  /// row that carries that hint the phone waits [walRecordWaitLongSeconds]
  /// before posting the same file again. A shorter hint ends that wait and starts the count again.
  void noteRecordWait({required int nowSeconds, required bool longestServerHint}) {
    // The count only has to tell "past the third"; capping it keeps a recording refused for
    // weeks from rewriting its row on every answer.
    final longAnswers = !longestServerHint
        ? 0
        : (_recordWaitLongAnswers > walRecordWaitLongAfterAnswers
            ? _recordWaitLongAnswers
            : _recordWaitLongAnswers + 1);
    final until = longAnswers > walRecordWaitLongAfterAnswers ? nowSeconds + walRecordWaitLongSeconds : 0;
    if (_recordWaitCopy && longAnswers == _recordWaitLongAnswers && until == _recordWaitUntil) return;
    _changing();
    _recordWaitCopy = true;
    _recordWaitLongAnswers = longAnswers;
    _recordWaitUntil = until;
    _changed();
  }

  void clearRecordWait() {
    if (!_recordWaitCopy && _recordWaitLongAnswers == 0 && _recordWaitUntil == 0) return;
    _changing();
    _recordWaitCopy = false;
    _recordWaitLongAnswers = 0;
    _recordWaitUntil = 0;
    _changed();
  }

  /// Whether the long record wait still holds. A deadline further away than the
  /// wait itself comes from a clock that moved back and is ignored.
  bool recordWaitHolds(int nowSeconds) =>
      _recordWaitUntil > nowSeconds && _recordWaitUntil - nowSeconds <= walRecordWaitLongSeconds;

  /// Records one refusal the server is known to repeat for the same bytes. The first wait is
  /// the server's `Retry-After` when it sends one, else [walRefusalWaitFirstSeconds]; a refusal
  /// that answers a post made after the wait ran out doubles it. One that arrives while the wait
  /// still holds (a deliberate upload) changes nothing.
  ///
  /// [latestRetrySeconds] is the last moment the automatic drain may still be waiting: the wait
  /// ends there at the latest, and from then on none is set, so a wait never carries a recording
  /// past the age at which the server stops taking it.
  void noteRefusalWait({required int nowSeconds, int? retryAfterSeconds, required int latestRetrySeconds}) {
    if (refusalWaitHolds(nowSeconds)) return;
    final first = retryAfterSeconds != null && retryAfterSeconds > 0
        ? min(walRefusalWaitLongestSeconds, max(walRefusalWaitShortestSeconds, retryAfterSeconds))
        : walRefusalWaitFirstSeconds;
    final seconds =
        _refusalWaitSeconds > 0 ? min(walRefusalWaitLongestSeconds, max(first, _refusalWaitSeconds * 2)) : first;
    final until = min(nowSeconds + seconds, latestRetrySeconds);
    if (until <= nowSeconds) {
      clearRefusalWait();
      return;
    }
    _changing();
    _refusalWaitUntil = until;
    _refusalWaitSeconds = seconds;
    _changed();
  }

  void clearRefusalWait() {
    if (_refusalWaitUntil == 0 && _refusalWaitSeconds == 0) return;
    _changing();
    _resetRefusalWait();
    _changed();
  }

  /// Whether the refusal wait still holds. A deadline further away than this row's own wait
  /// comes from a clock that moved back and is ignored.
  bool refusalWaitHolds(int nowSeconds) =>
      _refusalWaitUntil > nowSeconds && _refusalWaitUntil - nowSeconds <= _refusalWaitSeconds;

  /// An accepted upload ends both waits.
  void clearUploadWaits() {
    clearRecordWait();
    clearRefusalWait();
  }

  void _resetRefusalWait() {
    _refusalWaitUntil = 0;
    _refusalWaitSeconds = 0;
  }

  /// Inside a change the caller already opened: neither wait outlives the `miss` status.
  void _resetUploadWaits() {
    _recordWaitCopy = false;
    _recordWaitLongAnswers = 0;
    _recordWaitUntil = 0;
    _resetRefusalWait();
  }
}
