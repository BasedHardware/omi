import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/audio_backlog.dart';
import 'package:omi/services/wals/custody_legacy_projection.dart';
import 'package:omi/services/wals/custody_state_machine.dart';

final _digest = 'a' * 64;
final _other = 'b' * 64;
const _now = 1000000;

/// A representative row of each state.
final _rows = {
  CustodyState.capturing: const CustodyRow(CustodyState.capturing),
  CustodyState.queued: const CustodyRow(CustodyState.queued),
  CustodyState.sending: const CustodyRow(CustodyState.sending, leaseOwner: 'e', leaseUntil: _now, attempts: 1),
  CustodyState.serverProcessing: const CustodyRow(CustodyState.serverProcessing, jobId: 'job'),
  CustodyState.waitingServer:
      const CustodyRow(CustodyState.waitingServer, reason: CustodyReason.recordCaptureConflict, nextAttemptAt: _now),
  CustodyState.needsUser: const CustodyRow(CustodyState.needsUser, reason: CustodyReason.tooLarge),
  CustodyState.phoneOnly: const CustodyRow(CustodyState.phoneOnly, reason: CustodyReason.userHeld),
  CustodyState.settledUnproved: const CustodyRow(CustodyState.settledUnproved, reason: CustodyReason.covered),
  CustodyState.serverConfirmed: CustodyRow(CustodyState.serverConfirmed, proofDigest: _digest),
  CustodyState.reclaimed: CustodyRow(CustodyState.reclaimed, proofDigest: _digest),
  CustodyState.lost: const CustodyRow(CustodyState.lost, reason: CustodyReason.diskFull),
};

ServerAnswered _answer(ServerVerdict verdict, {String? sent, String? current}) =>
    ServerAnswered(verdict, now: _now, jobId: 'job', storedDigest: sent ?? _digest, currentDigest: current ?? _digest);

void main() {
  const c = CustodyState.capturing, q = CustodyState.queued, s = CustodyState.sending;
  const p = CustodyState.serverProcessing, w = CustodyState.waitingServer, u = CustodyState.needsUser;
  const o = CustodyState.phoneOnly, x = CustodyState.settledUnproved, y = CustodyState.serverConfirmed;
  const r = CustodyState.reclaimed, l = CustodyState.lost;

  // Columns follow CustodyState.values: c q s p w u o x y r l. Null is an illegal event: no change.
  final table = <String, (CustodyEvent, List<CustodyState?>)>{
    'sealed': (const Sealed(), [q, null, null, null, null, null, null, null, null, null, null]),
    'upload started': (
      const UploadStarted(leaseOwner: 'e', leaseUntil: _now + 60),
      [null, s, null, null, null, null, null, null, null, null, null]
    ),
    'lease expired': (const LeaseExpired(now: _now), [null, null, q, null, null, null, null, null, null, null, null]),
    'job expired': (const JobExpired(), [null, null, null, q, null, null, null, null, null, null, null]),
    'retry due': (const RetryDue(now: _now), [null, null, null, null, q, null, null, null, null, null, null]),
    'kept on phone': (const KeptOnPhone(CustodyReason.userHeld), [o, o, null, o, o, o, o, null, null, null, null]),
    'released': (const ReleasedToCloud(), [null, null, null, null, null, q, q, null, null, null, null]),
    'transcribed on phone': (
      const TranscribedOnPhone(),
      [null, null, null, null, null, null, x, null, null, null, null]
    ),
    'signed out': (const SignedOut(), [c, u, u, p, u, u, o, x, y, null, null]),
    'audio changed': (const AudioChanged(), [null, q, q, q, q, q, o, q, q, null, null]),
    'reclaim': (
      ReclaimRequested(currentDigest: _digest),
      [null, null, null, null, null, null, null, null, r, null, null]
    ),
    'bytes lost': (const BytesLost(CustodyReason.ringOverwrite), [l, l, l, l, l, l, l, l, r, null, null]),
    'parts (reserved)': (const PartsAnswered([PartReceipt.originalStored, PartReceipt.silent]), List.filled(11, null)),
    '202 accepted': (_answer(ServerVerdict.accepted), [null, null, p, p, p, null, null, x, y, null, null]),
    'stored': (_answer(ServerVerdict.stored), [null, y, y, y, y, y, y, y, y, null, null]),
    'stored, other bytes now': (
      _answer(ServerVerdict.stored, current: _other),
      [null, q, q, q, q, q, q, q, y, null, null]
    ),
    for (final v in [
      ServerVerdict.covered,
      ServerVerdict.silenceProved,
      ServerVerdict.noDisposition,
      ServerVerdict.conversationDeleted
    ])
      v.name: (_answer(v), [null, x, x, x, x, null, null, x, y, null, null]),
    for (final v in [
      ServerVerdict.recordCapturePending,
      ServerVerdict.recordCaptureConflict,
      ServerVerdict.byokConflict,
      ServerVerdict.contentInProgress,
      ServerVerdict.allowanceHeld,
      ServerVerdict.serverHeld,
      ServerVerdict.refused,
      ServerVerdict.unavailable,
      ServerVerdict.unknown
    ])
      v.name: (_answer(v), [null, w, w, w, w, null, null, x, y, null, null]),
    for (final v in [
      ServerVerdict.tooLarge,
      ServerVerdict.undecodable,
      ServerVerdict.privacyBlocked,
      ServerVerdict.signedOut
    ])
      v.name: (_answer(v), [null, u, u, u, u, null, null, x, y, null, null]),
    'kept_on_device': (_answer(ServerVerdict.keptOnDevice), [null, o, o, o, o, null, null, x, y, null, null]),
  };

  test('every event in every state', () {
    expect(_rows.keys, CustodyState.values);
    for (final MapEntry(key: name, value: (event, expected)) in table.entries) {
      expect(expected, hasLength(CustodyState.values.length), reason: name);
      for (final state in CustodyState.values) {
        final row = _rows[state]!, result = transition(row, event), want = expected[state.index];
        final reason = '${state.name} + $name';
        expect(result.accepted, want != null, reason: reason);
        expect(result.next.state, want ?? state, reason: reason);
        if (want == null) {
          expect(result.next, same(row), reason: reason);
          expect(result.effect, CustodyEffect.none, reason: reason);
        }
      }
    }
    final covered = {
      for (final (event, _) in table.values)
        if (event is ServerAnswered) event.verdict
    };
    expect(covered, ServerVerdict.values.toSet(), reason: 'every verdict is in the table');
  });

  test('invariants hold for every row and event, whatever proof the row carries', () {
    for (final (event, _) in table.values) {
      for (final row in [
        ..._rows.values,
        for (final state in CustodyState.values) CustodyRow(state, proofDigest: _digest, jobId: 'job'),
      ]) {
        final result = transition(row, event), why = '$row + ${event.runtimeType}';
        if (row.proofDigest != null && event is! AudioChanged) {
          expect(result.next.proofDigest, row.proofDigest, reason: 'proof downgraded: $why');
        }
        if (result.effect == CustodyEffect.deleteLocalBytes) {
          expect(row.state, CustodyState.serverConfirmed, reason: why);
          expect((event as ReclaimRequested).currentDigest, row.proofDigest, reason: why);
        }
        if (result.next.state == CustodyState.serverConfirmed) {
          expect(isCustodyDigest(result.next.proofDigest), isTrue, reason: why);
        }
      }
    }
  });

  test('reclaim is refused for other bytes and for a malformed digest', () {
    final row = _rows[CustodyState.serverConfirmed]!;
    expect(transition(row, ReclaimRequested(currentDigest: _other)).accepted, isFalse);
    const broken = CustodyRow(CustodyState.serverConfirmed, proofDigest: '');
    expect(transition(broken, const ReclaimRequested(currentDigest: '')).accepted, isFalse);
  });

  test('a stored receipt without a full digest proves nothing', () {
    final row = _rows[CustodyState.serverProcessing]!;
    expect(transition(row, _answer(ServerVerdict.stored, sent: 'abc', current: 'abc')).accepted, isFalse);
  });

  test('server answers read one way (SCA-11601 PR-7)', () {
    ServerVerdict of(int status, {String? reason, String? disposition}) =>
        ServerVerdict.classify(statusCode: status, reasonCode: reason, disposition: disposition);
    expect(of(409, reason: 'record_capture_conflict'), ServerVerdict.recordCaptureConflict);
    expect(of(409, reason: 'record_capture_byok_conflict'), ServerVerdict.byokConflict);
    expect(of(409, reason: 'sync_content_in_progress'), ServerVerdict.contentInProgress);
    expect(of(409, reason: 'record_capture_privacy_blocked'), ServerVerdict.privacyBlocked);
    expect(of(409, reason: 'sync_batch_privacy_blocked'), ServerVerdict.privacyBlocked);
    expect(of(503, reason: 'record_capture_pending'), ServerVerdict.recordCapturePending);
    expect(of(409), ServerVerdict.unknown);
    expect(of(503), ServerVerdict.unavailable);
    expect(of(429), ServerVerdict.unavailable);
    expect(of(413), ServerVerdict.tooLarge);
    expect(of(400, reason: 'too_many_parts'), ServerVerdict.tooLarge);
    expect(of(400), ServerVerdict.refused);
    expect(of(400, reason: 'audio_decode_failed'), ServerVerdict.undecodable);
    expect(of(401), ServerVerdict.signedOut);
    expect(of(202), ServerVerdict.accepted);
    expect(of(200, disposition: 'stored'), ServerVerdict.stored);
    expect(of(200, disposition: 'covered'), ServerVerdict.covered);
    expect(of(200, disposition: 'silence_proved'), ServerVerdict.silenceProved);
    expect(of(200, disposition: 'unproved'), ServerVerdict.noDisposition);
    expect(of(200), ServerVerdict.noDisposition);
    expect(of(200, disposition: 'new_word'), ServerVerdict.unknown);
    expect(of(200, disposition: 'stored', reason: 'conversation_deleted'), ServerVerdict.conversationDeleted);
  });

  test('waits: daily for a conflict, short for a pending record, the server\'s own time when it gives one', () {
    final sending = _rows[CustodyState.sending]!;
    int? next(ServerVerdict v, [int? retryAt]) =>
        transition(sending, ServerAnswered(v, now: _now, retryAt: retryAt)).next.nextAttemptAt;
    expect(next(ServerVerdict.recordCaptureConflict), _now + 86400);
    expect(next(ServerVerdict.byokConflict), _now + 86400);
    expect(next(ServerVerdict.contentInProgress), _now + 30);
    expect(next(ServerVerdict.recordCapturePending), _now + 30);
    expect(next(ServerVerdict.recordCapturePending, _now + 7), _now + 7);
    const early = CustodyRow(CustodyState.waitingServer, nextAttemptAt: _now + 1);
    expect(transition(early, const RetryDue(now: _now)).accepted, isFalse);
  });

  test('a waiting job is polled, and its expiry sends the file again', () {
    final held = transition(_rows[CustodyState.serverProcessing]!, _answer(ServerVerdict.allowanceHeld)).next;
    expect(held.jobId, 'job');
    final due = transition(held, RetryDue(now: held.nextAttemptAt!));
    expect((due.next.state, due.effect), (CustodyState.serverProcessing, CustodyEffect.pollJob));
    final gone = transition(held, const JobExpired());
    expect((gone.next.state, gone.next.jobId, gone.effect), (CustodyState.queued, null, CustodyEffect.upload));
  });

  group('legacy rows', () {
    Map<String, dynamic> legacy(Map<String, dynamic> fields) =>
        {'status': 'miss', 'storage': 'disk', 'file_path': 'a.bin', 'synced_at': 0, ...fields};
    CustodyRow of(Map<String, dynamic> fields) => custodyFromLegacy(legacy(fields));

    test('synced is confirmed only with server audio evidence and a full digest', () {
      for (final fields in <Map<String, dynamic>>[
        {},
        {'synced_at': 5},
        {'synced_at': 5, 'audio_evidence': 'transcript_only', 'custody_sha256': _digest},
        {'synced_at': 5, 'audio_evidence': 'server_audio'},
        {'synced_at': 5, 'audio_evidence': 'server_audio', 'custody_sha256': _digest, 'file_sha256': _other},
        {'synced_at': 5, 'audio_evidence': 'server_audio', 'custody_sha256': 'short'},
        {'synced_at': 5, 'custody_sha256': _digest, 'job_id': 'j', 'uploaded_at': 4},
        {'synced_at': 0, 'audio_evidence': 'server_audio', 'custody_sha256': _digest},
      ]) {
        expect(of({'status': 'synced', ...fields}).state, CustodyState.settledUnproved, reason: '$fields');
      }
      final proved =
          of({'status': 'synced', 'synced_at': 5, 'audio_evidence': 'server_audio', 'custody_sha256': _digest});
      expect((proved.state, proved.proofDigest), (CustodyState.serverConfirmed, _digest));
    });

    test('every other legacy shape', () {
      final cases = <(Map<String, dynamic>, CustodyState, CustodyReason?)>[
        ({}, CustodyState.queued, null),
        ({'status': 'inProgress'}, CustodyState.capturing, null),
        ({'status': 'from_the_future'}, CustodyState.capturing, null),
        ({'storage': 'mem'}, CustodyState.capturing, null),
        ({'storage': 'sdcard'}, CustodyState.queued, CustodyReason.onDevice),
        ({'hold_for_user': true}, CustodyState.phoneOnly, CustodyReason.userHeld),
        ({'on_device_only': true}, CustodyState.phoneOnly, CustodyReason.onDeviceTranscription),
        ({'on_device_only': true, 'kept_for_allowance': true}, CustodyState.phoneOnly, CustodyReason.keptForAllowance),
        ({'playback_copy': true}, CustodyState.phoneOnly, CustodyReason.playbackCopy),
        ({'record_wait_copy': true}, CustodyState.waitingServer, CustodyReason.recordCapturePending),
        ({'status': 'uploaded', 'job_id': 'j'}, CustodyState.serverProcessing, null),
        ({'status': 'uploaded', 'server_held': true}, CustodyState.waitingServer, CustodyReason.serverHeld),
        ({'status': 'uploaded', 'allowance_held': true}, CustodyState.waitingServer, CustodyReason.allowanceHeld),
        ({'status': 'unsupportedAudio'}, CustodyState.needsUser, CustodyReason.undecodable),
        ({'status': 'outsideRecoveryWindow'}, CustodyState.phoneOnly, CustodyReason.outsideRecoveryWindow),
        ({'status': 'corrupted'}, CustodyState.lost, CustodyReason.fileMissing),
        (
          {'status': 'uploadRejected', 'upload_rejection_reason': 'too_large'},
          CustodyState.needsUser,
          CustodyReason.tooLarge
        ),
        (
          {'status': 'uploadRejected', 'upload_rejection_reason': 'invalid_capture_time'},
          CustodyState.waitingServer,
          CustodyReason.serverRefused
        ),
        ({'on_device_conversation': {}}, CustodyState.settledUnproved, CustodyReason.transcribedOnPhone),
        ({'status': 'synced', 'audio_reclaimed': true, 'file_path': null}, CustodyState.reclaimed, null),
      ];
      for (final (fields, state, reason) in cases) {
        final row = of(fields);
        expect((row.state, row.reason), (state, reason), reason: '$fields');
      }
    });

    test('an ordinary recording agrees all the way; deleting unproved audio does not', () {
      final proof = {'audio_evidence': 'server_audio', 'custody_sha256': _digest};
      CustodyShadowStep walk(List<Map<String, dynamic>> steps) {
        CustodyShadowStep? step;
        for (var i = 0; i < steps.length; i++) {
          if (step != null) expect(step.agreed, isTrue, reason: 'step ${i - 1}');
          step = shadowCustodyStep(step?.row, i == 0 ? null : legacy(steps[i - 1]), legacy(steps[i]), now: _now);
        }
        return step!;
      }

      final gone = {'status': 'synced', 'synced_at': 5, 'audio_reclaimed': true, 'file_path': null};
      expect(
          walk([
            {'storage': 'sdcard'},
            {},
            {'record_wait_copy': true},
            {'status': 'uploaded', 'job_id': 'j'},
            {'status': 'uploaded', 'job_id': 'j', 'allowance_held': true},
            {'status': 'uploaded', 'job_id': 'j'},
            {'status': 'synced', 'synced_at': 5, ...proof},
            {...gone, ...proof},
          ]).agreed,
          isTrue);
      expect(
          walk([
            {},
            {'status': 'synced', 'synced_at': 5},
            gone
          ]).agreed,
          isFalse,
          reason: 'unproved audio was deleted');
    });
  });

  group('AudioBacklog', () {
    Map<String, dynamic> checkpoint(int read, int write, {int durable = 0, List<(int, int)> saved = const []}) => {
          'device_id': 'd',
          'ring_id': 7,
          'reported_read_seq': read,
          'reported_write_seq': write,
          'durable_seq': durable,
          'ring_ranges': [
            for (final (a, b) in saved) {'start_seq': a, 'end_seq': b}
          ],
        };
    List<(int, int, String?)> ranges(Map<String, dynamic> checkpoint) =>
        [for (final r in pendantRangesFromCheckpoint(checkpoint, now: _now)) (r.seqStart, r.seqEnd, r.proof)];
    AudioBacklog project(List<PendantRange> ranges, {Set<String> paired = const {'d'}, int unprojected = 0}) =>
        AudioBacklog.project(
          seconds: {for (final state in CustodyState.values) state: 1 << state.index},
          ranges: ranges,
          pairedDevices: paired,
          now: _now,
          unprojectedRows: unprojected,
        );

    test('a ring splits into saved and unsaved ranges', () {
      expect(ranges(checkpoint(10, 100)), [(10, 100, null)]);
      expect(ranges(checkpoint(10, 100, durable: 20, saved: [(15, 30), (50, 60), (90, 200)])),
          [(10, 30, 'phone'), (30, 50, null), (50, 60, 'phone'), (60, 90, null), (90, 100, 'phone')]);
      expect(ranges(checkpoint(100, 100)), [(100, 100, null)], reason: 'seen empty');
      expect(ranges({'device_id': 'd', 'ring_id': null}), isEmpty);
    });

    test('headline is the unsaved pendant audio plus queued and sending, and nothing else', () {
      final backlog = project(pendantRangesFromCheckpoint(checkpoint(0, 100, saved: [(0, 40)]), now: _now));
      expect(backlog.pendantRecords, 60);
      expect(backlog.headlineSeconds(secondsPerRecord: 0.5), 30 + (1 << q.index) + (1 << s.index));
      expect(backlog.serverProcessingSeconds, 1 << p.index);
      expect(backlog.waitingServerSeconds, 1 << w.index);
      expect(backlog.needsUserSeconds, 1 << u.index);
      expect(backlog.phoneOnlySeconds, 1 << o.index);
    });

    test('a stale, unseen or future pendant reading is unknown, never zero', () {
      for (final at in [_now - 901, _now + 1]) {
        final backlog = project(pendantRangesFromCheckpoint(checkpoint(5, 5), now: at));
        expect(backlog.pendantRecords, isNull);
        expect(backlog.headlineSeconds(secondsPerRecord: 1), isNull);
      }
      expect(project(const []).headlineSeconds(secondsPerRecord: 1), isNull);
      expect(project(pendantRangesFromCheckpoint(checkpoint(5, 5), now: _now)).pendantRecords, 0);
      expect(project(const [], paired: const {}).pendantRecords, 0, reason: 'no pendant is paired');
      expect(project(const [], paired: const {}, unprojected: 1).headlineSeconds(secondsPerRecord: 1), isNull);
    });
  });
}
