import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/shared.dart' show accountDeletionCodes;
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/startup_auth.dart';

const _tooSlow = ApiFailure<AccountDeletionStatus>(ApiProblem(ApiProblemKind.transport, detail: 'too_slow'));
const _refused = ApiFailure<AccountDeletionStatus>(ApiProblem(ApiProblemKind.authTerminal));

/// Ending a refused session takes a few seconds, and only then does the request itself return.
ApiResult<AccountDeletionStatus> _noAnswerInTime() =>
    AuthService.instance.captureSessionSnapshot() == null ? _refused : _tooSlow;

/// With [allowCachedOfflineAccount] (see [canUseCachedAccountOffline]) a server that gives no clear answer in time
/// does not keep the app closed (see [AccountDeletionStatus.unanswered]).
Future<ApiResult<AccountDeletionStatus>> readAccountDeletionForSignIn({
  AccountDeletionApi api = const AccountDeletionApi(),
  void Function(ApiFallbackEvent)? fallback,
  bool allowCachedOfflineAccount = false,
}) async {
  final answer = api.status();
  final result =
      await (allowCachedOfflineAccount ? answer.timeout(startupAuthTimeout, onTimeout: _noAnswerInTime) : answer);
  if (result case ApiFailure<AccountDeletionStatus>(:final problem)) {
    if (accountDeletionCodes.contains(problem.detail)) {
      return const ApiSuccess(AccountDeletionStatus(pendingDeletion: true));
    }
    if (problem.statusCode == 404 || problem.statusCode == 405) {
      (fallback ?? recordFallback)(
          const ApiFallbackEvent(reason: ApiFallbackReason.error, outcome: ApiFallbackOutcome.degraded));
      return const ApiSuccess(AccountDeletionStatus());
    }
    // A session the server or Firebase refuses is an answer, also when it could not be renewed after that.
    final refused = problem.kind == ApiProblemKind.authTerminal ||
        (problem.kind == ApiProblemKind.authTransient && problem.statusCode != null);
    if (allowCachedOfflineAccount && !refused) {
      final reason = switch (problem.kind) {
        _ when identical(result, _tooSlow) => ApiFallbackReason.timeout,
        ApiProblemKind.transport || ApiProblemKind.authTransient => ApiFallbackReason.offline,
        _ => ApiFallbackReason.error,
      };
      (fallback ?? recordFallback)(ApiFallbackEvent(reason: reason, outcome: ApiFallbackOutcome.degraded));
      return ApiSuccess(AccountDeletionStatus(unanswered: reason));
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
