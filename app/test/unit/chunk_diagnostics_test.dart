import 'dart:convert';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/telemetry/chunk_diagnostics.dart';
import 'package:omi/services/wals/wal.dart';

class _SignedIn extends Fake implements AuthTokenGateway {
  @override
  AuthUserSnapshot get currentUser => const AuthUserSnapshot(uid: 'owner');
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('default starts now, survives restart and preserves explicit opt-outs and revocations', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    AuthService.installLocalHarnessTokenGateway(_SignedIn());
    final reports = ChunkDiagnostics();
    expect(reports.sharingEnabled('owner'), isTrue);
    expect(reports.enabledSince('owner'), 0); // Reading Settings never enrolls or sends.
    final before = DateTime.now().millisecondsSinceEpoch;
    final start = await reports.ensureEnrollment('owner');
    expect(start, greaterThanOrEqualTo(before));
    expect(await ChunkDiagnostics().ensureEnrollment('owner'), start);

    expect(await reports.setEnabled('owner', false), isTrue);
    expect(await ChunkDiagnostics().ensureEnrollment('owner'), 0);
    expect(reports.sharingEnabled('another'), isTrue);

    await SharedPreferencesUtil().saveInt('chunk_diagnostics_revoked_at', DateTime.now().millisecondsSinceEpoch);
    expect(reports.sharingEnabled('another'), isFalse);
    expect(await reports.ensureEnrollment('another'), 0);
  });

  test('an opt-out while automatic enrollment is saving wins', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    AuthService.installLocalHarnessTokenGateway(_SignedIn());
    final reports = ChunkDiagnostics();
    final pending = reports.ensureEnrollment('owner');
    expect(await reports.setEnabled('owner', false), isTrue);
    expect(await pending, 0);
    expect(await ChunkDiagnostics().ensureEnrollment('owner'), 0);
  });

  final hmac = Hmac(sha256, [3, 2, 1]);
  const start = 1893456000;
  Wal example() => Wal(
          timerStart: start,
          codec: BleAudioCodec.opus,
          channel: 1,
          sampleRate: 16000,
          seconds: 10,
          device: 'sensitive-device',
          status: WalStatus.uploaded,
          storage: WalStorage.disk,
          ownerUid: 'owner',
          filePath: 'test-sensitive-name.bin',
          uploadedAt: start + 20,
          jobId: '12345678-abcd-4321-a000-123456789abc',
          conversationId: 'secret-conversation',
          onDeviceConversation: {
            'text': 'secret-speech'
          },
          data: [
            [99, 101, 103]
          ]);
  Map<String, Object>? row(Wal w, {int since = start}) => chunkDiagnosticRow(w,
      uid: 'owner', key: hmac, consentMs: since * 1000, sinceMs: since * 1000, observedMs: (start + 120) * 1000);

  test('timing and receipt survive local reconciliation without exporting WAL contents', () {
    final w = example();
    expect(row(w)!['start_ms'], start * 1000);
    expect(row(w)!['end_ms'], (start + 10) * 1000);
    expect(row(w), isNot(contains('phone_confirmed_ms')));
    w.status = WalStatus.synced;
    w.syncedAt = start + 90;
    w.jobId = null;
    final r = row(Wal.fromJson(w.toJson()))!;
    expect(r['receipt'], '12345678-abcd-4321-a000-123456789abc');
    expect(r['phone_confirmed_ms'], (start + 90) * 1000);
    expect(r.keys.toSet(),
        {'key', 'start_ms', 'end_ms', 'state', 'estimated', 'phone_accepted_ms', 'phone_confirmed_ms', 'receipt'});
    final wire = jsonEncode(r);
    for (final marker in ['sensitive', 'secret', 'owner', '99,101,103']) {
      expect(wire, isNot(contains(marker)));
    }
  });

  test('a locally acknowledged empty clip has no phone confirmation of server processing', () {
    final w = example()
      ..status = WalStatus.synced
      ..uploadRejectionReason = WalUploadRejection.emptyClip
      ..syncedAt = start + 90;
    expect(row(w)!['state'], 'empty_local');
    expect(row(w), isNot(contains('phone_confirmed_ms')));
  });

  test('screen opens bypass the schedule and debounce across restarts at the one-minute boundary', () {
    const consent = 3600000;
    const visit = consent + 1000;
    ChunkDiagnosticsCadence cadence(int now, {int lastOpen = 0, int scheduled = 0}) =>
        ChunkDiagnosticsCadence(now: now, consent: consent, lastScheduled: scheduled, lastOpenAttempt: lastOpen);
    expect(cadence(visit).screen, isTrue);
    expect(cadence(visit).scheduled, isFalse);
    expect(cadence(visit + 59999, lastOpen: visit).screen, isFalse);
    expect(cadence(visit + 60000, lastOpen: visit).screen, isTrue);
    const next = consent + 12 * 3600000;
    expect(cadence(next, lastOpen: next - 2).scheduled, isTrue);
    // A full screen snapshot includes rows already seen in the last scheduled snapshot.
    final afterSchedule = cadence(next + 2000, scheduled: next);
    expect(afterSchedule.screen, isTrue);
    expect(afterSchedule.scheduled, isFalse);
    expect(afterSchedule.since(full: true), consent);
    expect(afterSchedule.since(full: false), next);
    final later = cadence(next + 35 * 86400000);
    expect(later.since(full: true), later.now - 30 * 86400000);
    expect(const ChunkDiagnosticsCadence(now: next, consent: 0, lastScheduled: 0, lastOpenAttempt: 0).screen, isFalse);
  });

  test('only consenting owner cloud recordings enter the report', () {
    expect(row(example()..ownerUid = null), isNull);
    expect(row(example()..ownerUid = 'another'), isNull);
    expect(row(example()..onDeviceOnly = true), isNull);
    expect(row(example()..holdForUser = true), isNull);
    expect(row(example(), since: start + 1), isNull);
    for (final prefix in ['bp_', 'bp_wh_']) {
      final handle = prefix + 'a' * 64;
      expect(row(example()..jobId = handle)!['receipt'], handle);
    }
    expect(row(example()..jobId = 'private-text'), isNot(contains('receipt')));
  });
}
