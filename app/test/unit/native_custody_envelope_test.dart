import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/native_custody_envelope.dart';

void main() {
  final fixture = jsonDecode(File('test/fixtures/custody_sidecar_envelope_v1.json').readAsStringSync()) as Map;
  final now = (fixture['now_ms'] as int) ~/ 1000;
  final digest = fixture['sha256'] as String;
  final changed = '0' * 64;
  const sending = CustodyRow(CustodyState.sending, attempts: 2, leaseOwner: 'native');
  CustodyEvent? read(Map data) => NativeCustodyEnvelope.readSidecar(data, now: now, currentDigest: digest);

  for (final item in fixture['cases']) {
    final data = item['envelope'];
    // Native tests assert that invalid HTTP answers emit no sidecar.
    if (data == null) continue;
    test(item['name'] as String, () {
      final lost = data['state'] == 'lost';
      final event = NativeCustodyEnvelope.readSidecar(data as Map, now: now, currentDigest: lost ? null : digest);
      expect(event, isNotNull);
      final result = NativeCustodyEnvelope.fold(sending, event)!;
      expect(result.accepted, isTrue);
      final row = result.next;
      expect(row.state.name, data['state']);
      expect(row.reason?.name, data['reason']);
      expect(
          row.nextAttemptAt, data['next_attempt_at_ms'] == null ? null : (data['next_attempt_at_ms'] as int) ~/ 1000);
      expect(row.proofDigest, data['proof_digest']);
      expect(row.jobId, data['job_id']);
      expect(row.attempts, 2);
      expect(row.leaseOwner, isNull);
      if (lost) {
        expect(result.effect, CustodyEffect.reportLoss);
        expect(read(data), isNull);
      } else {
        expect(NativeCustodyEnvelope.fold(sending, read({'custody': data}))!.next, row);
      }
      if (row.state == CustodyState.phoneOnly) {
        const polling = CustodyRow(CustodyState.serverProcessing, jobId: 'old');
        expect(transition(polling, event!).next.jobId, isNull);
        expect(row.route, CustodyRoute.phone);
      }
      if (row.state == CustodyState.serverProcessing) {
        expect(NativeCustodyEnvelope.fold(const CustodyRow(CustodyState.queued), event)!.next.jobId, row.jobId);
      }
      if (row.state == CustodyState.needsUser) expect(result.effect, CustodyEffect.askUser);
      if (row.state == CustodyState.waitingServer) {
        expect(result.effect, CustodyEffect.scheduleRetry);
        expect(transition(row, RetryDue(now: row.nextAttemptAt! - 1)).accepted, isFalse);
        expect(transition(row, RetryDue(now: row.nextAttemptAt!)).effect,
            row.jobId == null ? CustodyEffect.upload : CustodyEffect.pollJob);
      }
      expect(
          transition(row, ReclaimRequested(currentDigest: digest)).accepted, row.state == CustodyState.serverConfirmed);
      expect(transition(row, ReclaimRequested(currentDigest: changed)).accepted, isFalse);
    });
  }

  test('only the dispatched digest can confirm unchanged bytes', () {
    final proof = {'schema_version': 1, 'state': 'serverConfirmed', 'sha256': digest, 'proof_digest': digest};
    final stale = NativeCustodyEnvelope.readSidecar(proof, now: now, currentDigest: changed);
    expect(transition(sending, stale!).next.reason, CustodyReason.bytesChanged);
    expect(read({...proof, 'proof_digest': changed}), isNull);
    expect(read({...proof, 'schema_version': 2, 'syncJobId': 'old', 'uploadedAt': now}), isNull);
    expect(read({...proof, 'reason': 'covered'}), isNull);
    expect(read({'custody': null, 'conflict_retry_at_ms': 42}), isNull);
    expect(read({'schema_version': 1, 'state': 'serverProcessing', 'job_id': 'bad id', 'sha256': digest}), isNull);
    expect(read({'schema_version': 1, 'state': 'settledUnproved', 'sha256': changed, 'reason': 'covered'}), isNull);
  });

  test('legacy park stamp alone never proves an upload, matching job receipt resumes polling', () {
    final stamp = {'uid': 'owner', 'recordingSessionId': 'session'};
    expect(read(stamp), isNull);
    final receipt = {'syncJobId': 'job_1', 'uploadedAt': now, 'sha256': digest};
    expect(transition(sending, read(receipt)!).next.jobId, 'job_1');
    expect(read({...receipt, 'sha256': changed}), isNull);
    expect(read({...receipt, 'syncJobId': ''}), isNull);
    expect(read({...receipt, 'uploadedAt': 0}), isNull);
    expect(read({...stamp, ...receipt}), isA<ServerAnswered>());
  });

  test('legacy conflict retains its absolute deadline across restarts, rounding up to seconds', () {
    final event = read({'conflict_retry_at_ms': now * 1000 + 1501});
    final row = transition(sending, event!).next;
    expect(row.reason, CustodyReason.recordCaptureConflict);
    expect(row.nextAttemptAt, now + 2);
  });
}
