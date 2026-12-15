import 'dart:io';

import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Presents unfinished phone recordings separately from cloud progress.
/// An empty cloud queue can still leave unfinished recordings here or at the server.
/// Backup copies of saved conversations are internal custody, never user work (ruling David
/// 2026-12-14), so they never hold back the synced claim.
/// A recording the owner kept on this phone for their own upload ([HeldOnPhone]) is never
/// "all synced": it reads as saved on this phone once its file is confirmed, and makes no claim
/// before that.
String idleSyncTitle(SyncProvider sync, AppLocalizations l, {HeldOnPhone? held}) {
  if (held != null && held.unresolved) return l.syncCardNoNewRecordings;
  final heldSeconds = held?.availableSeconds;
  if (heldSeconds != null) return heldOnPhoneTitle(heldSeconds, l);
  return sync.hasPhoneOnlyPending || sync.derivedWals.hasPhoneKeptWaiting || sync.uploadedWals.any((w) => w.serverHeld)
      ? l.syncCardNoNewRecordings
      : l.syncCardAllBackedUp;
}

String heldOnPhoneTitle(int seconds, AppLocalizations l) =>
    seconds > 0 ? l.audioSavedLocally(OmiDuration.compact(seconds, l)) : l.privateAndSecureOnDevice;

enum HeldFile { unknown, available, missing }

/// Offline Sync's read-only check that the signed-in account's held files
/// ([walIsUserHeldCandidate]) are still on this phone. Only files recorded for this account count;
/// owner-unknown files are never claimed for whoever is signed in. One per page; each file is read once per
/// page and account, and only when the held set changes ([WalDerivedViews.heldRevision]), never
/// on progress. No native intake, ledger write or upload. Display only.
class HeldOnPhone extends ChangeNotifier {
  @visibleForTesting
  static Future<int> Function(String file) fileBytes = _diskBytes;

  static Future<int> _diskBytes(String file) async {
    final path = await Wal.getFilePath(file);
    if (path == null) return 0;
    try {
      return await File(path).length();
    } catch (_) {
      return 0;
    }
  }

  /// Held-set reads since the page opened; progress ticks must not add any.
  @visibleForTesting
  int recomputes = 0;

  Object? _key;
  String _uid = '';
  int _session = 0;
  final _files = <String, HeldFile>{};
  List<Wal> _held = const [];
  int? _seconds;
  bool _unresolved = false;
  bool _disposed = false;

  /// A held file of this account is not checked yet: claim neither saved nor synced.
  bool get unresolved => _unresolved;

  /// Length of the confirmed held files, or null when none is confirmed.
  int? get availableSeconds => _seconds;

  HeldFile? fileOf(Wal w) => walIsUserHeldCandidate(w) && _ours(w) ? _files[w.filePath] ?? HeldFile.unknown : null;

  bool _ours(Wal w) => _uid.isNotEmpty && w.ownerUid == _uid;

  /// Call from build. Constant time unless the held set or the account changed.
  void watch(WalDerivedViews views) {
    final uid = SharedPreferencesUtil().uid;
    final key = (identityHashCode(views), views.heldRevision, uid);
    if (key == _key) return;
    _key = key;
    recomputes++;
    if (uid != _uid) {
      _files.clear();
      _session++;
    }
    _uid = uid;
    final session = _session;
    _held = views.userHeldCandidates.where(_ours).toList(growable: false);
    for (final w in _held) {
      final file = w.filePath!;
      if (_files.containsKey(file)) continue;
      _files[file] = HeldFile.unknown;
      fileBytes(file).catchError((Object _) => 0).then((bytes) {
        if (_disposed || session != _session || _files[file] != HeldFile.unknown) return;
        _files[file] = bytes > 0 ? HeldFile.available : HeldFile.missing;
        _summarize();
        notifyListeners();
      });
    }
    _summarize();
  }

  void _summarize() {
    var unresolved = false, found = false, seconds = 0;
    for (final w in _held) {
      final state = _files[w.filePath];
      if (state == HeldFile.unknown) unresolved = true;
      if (state != HeldFile.available) continue;
      found = true;
      seconds += w.seconds > 0 ? w.seconds : 0;
    }
    _unresolved = unresolved;
    _seconds = found ? seconds : null;
  }

  @override
  void dispose() {
    _disposed = true;
    super.dispose();
  }
}

/// The row of a recording with held files, or null when the page's own wording applies.
/// Errors and activity on any file keep their wording ([failed]); so do recordings with files
/// that upload by themselves, whose wording comes from those files only ([automatic]). A whole
/// held recording reads as saved only when every file is confirmed, and never as retrying: no
/// automatic retry runs for it.
({List<Wal> automatic, String? label})? heldRowLabel(List<Wal> members, HeldOnPhone? held, AppLocalizations l,
    {bool failed = false}) {
  if (held == null || failed) return null;
  final automatic = <Wal>[];
  var anyHeld = false, allAvailable = true;
  for (final w in members) {
    final state = w.syncDisplayState;
    if (state != WalSyncDisplayState.waiting && state != WalSyncDisplayState.retrying) return null;
    final file = held.fileOf(w);
    if (file == null) {
      automatic.add(w);
    } else {
      anyHeld = true;
      if (file != HeldFile.available) allAvailable = false;
    }
  }
  if (!anyHeld) return null;
  if (automatic.isNotEmpty) return (automatic: automatic, label: null);
  return (automatic: const [], label: allAvailable ? l.privateAndSecureOnDevice : l.syncStatusWaiting);
}

/// Phone-only recordings are separate from the cloud queue and allowance holds.
class PhoneRecordings extends StatelessWidget {
  const PhoneRecordings(this.sync, {super.key});

  final SyncProvider sync;

  @override
  Widget build(BuildContext context) {
    // The allowance card requires a measured duration. Keep an unmeasured tail visible too.
    final views = sync.derivedWals;
    final unmeasuredHold = views.hasPhoneKeptWaiting && views.phoneKeptSeconds == 0;
    // Copies of saved conversations wait for transcript coverage, never for the user: not listed.
    if (!sync.hasPhoneOnlyPending && !unmeasuredHold) return const SizedBox.shrink();
    final l = context.l10n;
    final seconds = sync.phoneOnlyPendingSeconds;
    final label = seconds > 0 ? l.syncPhonePending(OmiDuration.compact(seconds, l)) : l.onDeviceAudioWaiting;
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.sm),
      child: sync.hasPhoneOnlyPending && sync.canReviewPhoneRecordings
          ? OmiSettingsGroup(children: [
              OmiSettingsRow(
                  key: const Key('review_phone_recordings'),
                  title: l.syncReviewRecordings,
                  subtitle: label,
                  onTap: () => _review(context)),
            ])
          : Text(label, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
    );
  }

  Future<void> _review(BuildContext context) async {
    final l = context.l10n;
    final review = sync.reviewPhoneRecordings();
    if (review == null) {
      OmiFeedback.error(context, l.syncPhoneReviewFailed);
      return;
    }
    final send = await showOmiConfirm(
      context,
      title: l.syncReviewRecordings,
      message: l.syncPhoneReviewBody(OmiDuration.long(review.seconds, l)),
      confirmLabel: l.syncSendToCloud,
      cancelLabel: l.syncKeepOnPhone,
    );
    if (!send || !context.mounted) return;
    final queued = await sync.confirmPhoneRecordings(review);
    if (!queued && context.mounted) OmiFeedback.error(context, l.syncPhoneReviewFailed);
  }
}
