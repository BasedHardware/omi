import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/users_wire.g.dart' as wire;
import 'package:omi/services/account_deletion_data.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';

void main() {
  test('missing, invalid and expired policy cannot promise grace', () {
    final now = DateTime.utc(2026, 10, 28);
    for (final json in <Map<String, dynamic>>[
      {},
      {'grace_days': -1},
      {'grace_period_days': '14'},
      {'wipe_at': 'invalid'},
      {'wipe_at': now.toIso8601String()},
      {'pending_deletion': true, 'grace_days': 14}
    ]) {
      expect(AccountDeletionStatus.fromJson(json).graceDaysAt(now), 0);
    }
    expect(AccountDeletionStatus.fromJson({'grace_period_days': 7}).graceDaysAt(now), 7);
    expect(
        AccountDeletionStatus.fromJson({'wipe_at': now.add(const Duration(days: 5, hours: 3)).toIso8601String()})
            .graceDaysAt(now),
        5);
  });

  test('only the server says that an account is active or being deleted', () {
    AccountStanding standing(Map<String, dynamic> json) => AccountDeletionStatus.fromJson(json).standing;
    expect(const AccountDeletionStatus().standing, AccountStanding.unknown, reason: 'assumed offline');
    expect(standing({}), AccountStanding.unknown);
    expect(standing({'pending_deletion': false}), AccountStanding.unknown, reason: 'no status in the answer');
    expect(standing({'pending_deletion': 'false', 'status': null}), AccountStanding.unknown);
    // This account works, and its deletion can still finish.
    expect(standing({'pending_deletion': false, 'status': 'billing_failed'}), AccountStanding.billingFailed);
    for (final status in ['some later status', '', 1]) {
      expect(standing({'pending_deletion': false, 'status': status}), AccountStanding.unknown, reason: '$status');
    }
    for (final status in [null, 'cancelled']) {
      expect(standing({'pending_deletion': false, 'status': status}), AccountStanding.active, reason: '$status');
    }
    expect(standing({'pending_deletion': true, 'status': 'pending_deletion'}), AccountStanding.deleting);
    expect(standing({'pending_deletion': false, 'status': 'blocked_operational_hold'}), AccountStanding.onHold);
    for (final (pending, status) in [
      for (final other in [null, 'cancelled', 'some later status', 'pending', 'billing_failed']) (true, other),
      (false, 'pending_deletion'),
    ]) {
      final said = standing({'pending_deletion': pending, 'status': status});
      expect(said, AccountStanding.unknown, reason: '$pending and $status contradict each other');
    }
    for (final status in ['pending', 'deleting_auth', 'running', 'retrying', 'completed']) {
      expect(standing({'pending_deletion': false, 'status': status}), AccountStanding.deleting, reason: status);
    }
    // The server also stores this when a hold stopped the deletion. If it goes on, "retrying" follows.
    const failed = {'pending_deletion': false, 'status': 'failed'};
    expect(standing(failed), AccountStanding.unknown);
    expect(AccountDeletionStatus.fromJson(failed).confirmsDeletion(null), isFalse);
    // A server that names a hold during the waiting time keeps `pending_deletion` for released apps.
    final date = DateTime.utc(2027, 1, 10);
    final held = AccountDeletionStatus.fromJson({
      'pending_deletion': true,
      'status': 'blocked_operational_hold',
      'wipe_at': date.toIso8601String(),
    });
    expect(held.pendingDeletion, isTrue, reason: 'the account stays closed, and can be restored');
    expect(held.confirmsDeletion(date), isFalse);
  });

  // `account_deletion_status` (Python) and `deletionStatus` (Go) both send `pending_deletion: status == 'pending_deletion'`,
  // and have since the answer exists. These are all statuses the server stores.
  test('every answer the server can send has a clear meaning, a waiting deletion above all', () {
    final date = DateTime.utc(2027, 1, 10, 9, 30, 0, 0, 123);
    for (final (status, standing, confirmed) in [
      (null, AccountStanding.active, false),
      ('cancelled', AccountStanding.active, false),
      ('billing_failed', AccountStanding.billingFailed, false),
      ('blocked_operational_hold', AccountStanding.onHold, false),
      for (final said in [
        'pending_deletion', 'pending', 'deleting_auth', 'retrying', 'running', 'completed', //
      ])
        (said, AccountStanding.deleting, true),
      ('failed', AccountStanding.unknown, false),
    ]) {
      final pending = status == 'pending_deletion';
      final answer = AccountDeletionStatus.fromJson({
        'status': status,
        'pending_deletion': pending,
        'wipe_at': pending ? date.toIso8601String() : null,
        'grace_period_days': 14,
        'loss_summary': <String, dynamic>{},
      });
      expect((answer.standing, answer.pendingDeletion), (standing, pending), reason: '$status');
      expect(answer.confirmsDeletion(date), confirmed, reason: '$status');
      expect(answer.confirmsDeletion(date.add(const Duration(seconds: 1))), confirmed && !pending, reason: '$status');
    }
  });

  test('generated deletion adapter preserves legacy counts and grace aliases', () {
    final value = AccountDeletionStatus.fromJson({
      'grace_days': 7,
      'loss_summary': {'held_recordings': 3.5, 'backlog_conversations': '14'},
    });
    expect(value.gracePeriodDays, 7);
    expect(value.heldCount, 3);
    expect(value.processingCount, 0);
    final negative = AccountDeletionStatus.fromGenerated(const wire.GeneratedAccountDeletionStatusResponse(
      gracePeriodDays: -7,
      lossSummary: wire.GeneratedAccountDeletionLossSummary(heldRecordings: -3, backlogConversations: -14),
    ));
    expect(negative.gracePeriodDays, 0);
    expect(negative.heldCount, 0);
    expect(negative.processingCount, 0);
  });

  test('counts exclude uploaded/synced, retired/unowned and non-phone recordings', () {
    Wal wal(WalStatus status, {String? uid = 'current', WalStorage storage = WalStorage.disk}) => Wal(
        timerStart: 1,
        codec: BleAudioCodec.opus,
        seconds: 10,
        channel: 1,
        sampleRate: 16000,
        status: status,
        ownerUid: uid,
        storage: storage);
    final wals = [
      wal(WalStatus.miss),
      wal(WalStatus.inProgress),
      wal(WalStatus.uploadRejected),
      wal(WalStatus.uploaded),
      wal(WalStatus.synced),
      wal(WalStatus.miss, uid: 'other'),
      wal(WalStatus.miss, uid: null),
      wal(WalStatus.miss, storage: WalStorage.sdcard)
    ];
    expect(countOnPhoneRecordings(wals, 'current'), 3);
    expect(countOnPhoneRecordings(wals, ''), 0);
  });

  test('only absent endpoints allow legacy sign-in; unavailable status stays retryable', () async {
    for (final status in [404, 405, 503]) {
      var fallbacks = 0;
      final result = await readAccountDeletionForSignIn(
        api: AccountDeletionApi(baseUrl: 'http://fixture/', send: (_) async => http.Response('{}', status)),
        fallback: (_) => fallbacks++,
      );
      if (status == 503) {
        expect(result, isA<ApiFailure<AccountDeletionStatus>>());
        expect(fallbacks, 0);
      } else {
        expect((result as ApiSuccess<AccountDeletionStatus>).data.pendingDeletion, isFalse);
        expect(fallbacks, 1);
      }
    }
  });

  test('offline fallback stays bound to the cached owner and cannot override pending deletion', () async {
    bool allowed(String uid, String startup, String pending) => canUseCachedAccountOffline(
          uid: uid,
          startupUid: startup,
          pendingUid: pending,
          onboardingCompleted: true,
        );
    expect(allowed('a', 'a', ''), isTrue);
    expect(allowed('b', 'a', ''), isFalse);
    expect(allowed('a', 'a', 'a'), isFalse);
    expect(allowed('', '', ''), isFalse);
    expect(canUseCachedAccountOffline(uid: 'a', startupUid: 'a', pendingUid: '', onboardingCompleted: false), isFalse);
    final api =
        AccountDeletionApi(baseUrl: 'http://fixture/', send: (_) async => throw http.ClientException('offline'));
    expect(await readAccountDeletionForSignIn(api: api, fallback: (_) {}), isA<ApiFailure<AccountDeletionStatus>>());
    final offline = await readAccountDeletionForSignIn(api: api, allowCachedOfflineAccount: true, fallback: (_) {});
    expect((offline as ApiSuccess<AccountDeletionStatus>).data.gracePeriodDays, 0);
    expect(offline.data.pendingDeletion, isFalse);
    expect(offline.data.answered, isFalse);
  });

  test('status uses loss_summary; restore and erase-now retain typed failures', () async {
    final requests = <ApiRequest>[];
    final api = AccountDeletionApi(
        baseUrl: 'http://fixture/',
        send: (request) async {
          requests.add(request);
          if (request.method == 'GET') {
            return http.Response(
                '{"pending_deletion":true,"wipe_at":"2026-11-11T00:00:00Z","loss_summary":{"held_recordings":3,"backlog_conversations":14}}',
                200);
          }
          if (request.method == 'POST') return http.Response('{"restored":true}', 200);
          return http.Response('{"status":"ok"}', 200);
        });
    final status = await api.status() as ApiSuccess<AccountDeletionStatus>;
    expect(status.data.heldCount, 3);
    expect(status.data.processingCount, 14);
    expect(status.data.pendingDeletion, isTrue);
    expect(await api.restore(), isA<ApiSuccess<bool>>());
    expect(await api.finishDeleting(), isA<ApiSuccess<bool>>());
    expect(requests.map((r) => r.url), [
      'http://fixture/v1/users/deletion-status',
      'http://fixture/v1/users/restore-account',
      'http://fixture/v1/users/delete-account'
    ]);
    expect(requests.last.body, '{"erase_now":true}');
    final older = AccountDeletionApi(baseUrl: 'http://fixture/', send: (_) async => http.Response('{}', 404));
    expect(await older.status(), isA<ApiFailure<AccountDeletionStatus>>());
    expect(await older.restore(), isA<ApiFailure<bool>>());
    final stillPending = AccountDeletionApi(
        baseUrl: 'http://fixture/', send: (_) async => http.Response('{"status":"ok","pending_deletion":true}', 200));
    expect((await stillPending.finishDeleting() as ApiSuccess<bool>).data, isFalse);
  });
}
