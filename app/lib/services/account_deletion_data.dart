import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

Future<ApiResult<AccountDeletionStatus>> readAccountDeletionForSignIn({
  AccountDeletionApi api = const AccountDeletionApi(),
  void Function(ApiFallbackEvent)? fallback,
  bool allowCachedOfflineAccount = false,
}) async {
  final result = await api.status();
  if (result case ApiFailure<AccountDeletionStatus>(:final problem)) {
    if (problem.kind == ApiProblemKind.transport && allowCachedOfflineAccount) {
      (fallback ?? recordFallback)(
          const ApiFallbackEvent(reason: ApiFallbackReason.offline, outcome: ApiFallbackOutcome.degraded));
      return const ApiSuccess(AccountDeletionStatus());
    }
    if (problem.statusCode == 404 || problem.statusCode == 405) {
      (fallback ?? recordFallback)(
          const ApiFallbackEvent(reason: ApiFallbackReason.error, outcome: ApiFallbackOutcome.degraded));
      return const ApiSuccess(AccountDeletionStatus());
    }
  }
  return result;
}

/// The account appears signed in a moment before sign-in finishes writing its session, and that write
/// turns away every request already on its way. Asks again when that happened, so a new sign-in does not
/// open on an error page. At most [attempts] reads; a failure in a session that stood still is the answer.
Future<ApiResult<AccountDeletionStatus>> readForSettledSession({
  required Future<ApiResult<AccountDeletionStatus>> Function() read,
  required AuthSessionSnapshot? Function() session,
  required bool Function(AuthSessionSnapshot) isCurrent,
  int attempts = 3,
}) async {
  for (var attempt = 1;; attempt++) {
    final before = session();
    final result = await read();
    if (result is! ApiFailure<AccountDeletionStatus> || before == null || attempt >= attempts) return result;
    if (isCurrent(before) || session() == null) return result;
  }
}

/// The deletion checks of one signed-in account. Checks can overlap and answer out of order: the server's
/// answer to the latest check that got one counts, for the open screen, whoever still waits and the saved mark.
class AccountDeletionChecks {
  AccountDeletionChecks(this.uid, {required this.isCurrent, required this.onAnswer});

  final String uid;

  /// Whether this account is still the signed-in one.
  final bool Function(AccountDeletionChecks) isCurrent;

  /// Called with each answer that counts. [repeated] when an open screen may show an earlier one.
  final Future<void> Function(AccountDeletionStatus answer, {required bool repeated}) onAnswer;

  Future<ApiResult<AccountDeletionStatus>>? _latest;

  /// The answer that counts, once this phone has acted on it.
  Future<ApiResult<AccountDeletionStatus>>? _answer;
  int _answeredCheck = 0;
  int _started = 0;
  bool _latestRunning = false;

  /// [read] says whether the server answered: an account let in without a connection is only assumed active.
  Future<ApiResult<AccountDeletionStatus>> latest(
    Future<({ApiResult<AccountDeletionStatus> result, bool answered})> Function() read, {
    bool refresh = false,
  }) {
    final latest = _latest;
    if (latest != null && !refresh) return latest;
    _latestRunning = true;
    return _latest = _check(++_started, read);
  }

  Future<ApiResult<AccountDeletionStatus>> _check(
    int check,
    Future<({ApiResult<AccountDeletionStatus> result, bool answered})> Function() read,
  ) async {
    final (:result, :answered) = await read();
    if (check == _started) _latestRunning = false;
    if (!isCurrent(this)) return const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
    if (check < _answeredCheck) return await _answer!;
    if (result is! ApiSuccess<AccountDeletionStatus>) return result;
    if (!answered) return await _answer ?? result;
    _answeredCheck = check;
    final answer = _answer = _settle(check, result, after: _answer);
    // The latest check ended without the server's answer, so this one is the latest known.
    if (check != _started && !_latestRunning) _latest = answer;
    await answer;
    return isCurrent(this) ? await _answer! : const ApiFailure(ApiProblem(ApiProblemKind.authTerminal));
  }

  /// One answer at a time: erasing for an earlier one must not go on into a later one that keeps the account.
  Future<ApiResult<AccountDeletionStatus>> _settle(
    int check,
    ApiSuccess<AccountDeletionStatus> result, {
    Future<ApiResult<AccountDeletionStatus>>? after,
  }) async {
    try {
      await after;
    } catch (_) {} // Whoever waited for that answer was told.
    if (check == _answeredCheck && isCurrent(this)) await onAnswer(result.data, repeated: _started > 1);
    return result;
  }
}

/// Preserve an existing owner's offline startup without admitting another account
/// or overriding a deletion decision the server already confirmed.
bool canUseCachedAccountOffline({
  required String uid,
  required String startupUid,
  required String pendingUid,
  required bool onboardingCompleted,
}) =>
    uid.isNotEmpty && uid == startupUid && uid != pendingUid && onboardingCompleted;

class DeletionPendingData {
  const DeletionPendingData(
      {required this.processingCount, required this.notUploadedCount, required this.gracePeriodDays});
  final int processingCount;
  final int notUploadedCount;
  final int gracePeriodDays;
  bool get hasGrace => gracePeriodDays > 0;
  int get pendingCount => processingCount + notUploadedCount;
}

/// The WAL store already scopes its active inventory to this session; additionally
/// require explicit ownership so retired and unowned legacy audio is never counted.
int countOnPhoneRecordings(Iterable<Wal> wals, String uid) => uid.isEmpty
    ? 0
    : wals
        .where((wal) =>
            wal.ownerUid == uid &&
            (wal.storage == WalStorage.disk || wal.storage == WalStorage.mem) &&
            wal.status != WalStatus.uploaded &&
            wal.status != WalStatus.synced &&
            wal.status != WalStatus.corrupted &&
            wal.status != WalStatus.unsupportedAudio)
        .length;

Future<DeletionPendingData> loadDeletionPendingData() async {
  final uid = SharedPreferencesUtil().uid;
  final phone = ServiceManager.instance().wal.getSyncs().phone as LocalWalSync;
  final wals = await phone.getAllWals();
  final result = await const AccountDeletionApi().status();
  if (SharedPreferencesUtil().uid != uid) throw StateError('Account changed');
  final localCount = countOnPhoneRecordings(wals, uid);
  if (result case ApiSuccess<AccountDeletionStatus>(:final data)) {
    return DeletionPendingData(
      processingCount: data.processingCount + data.heldCount,
      notUploadedCount: localCount,
      gracePeriodDays: data.graceDaysAt(DateTime.now()),
    );
  }
  // An older backend or unavailable policy cannot justify a restoration promise.
  recordFallback(const ApiFallbackEvent(reason: ApiFallbackReason.error, outcome: ApiFallbackOutcome.degraded));
  return DeletionPendingData(
    processingCount: wals.where((wal) => wal.ownerUid == uid && wal.status == WalStatus.uploaded).length,
    notUploadedCount: localCount,
    gracePeriodDays: 0,
  );
}
