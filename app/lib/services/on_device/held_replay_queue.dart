// Owns account-scoped retry claims, encrypted transcript staging and immutable held-audio commits.
// SQLite transactions arbitrate foreground and background engines. No recording bytes enter this queue.

import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart' show sha256;
import 'package:cryptography/cryptography.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:path_provider/path_provider.dart';
import 'package:omi/utils/persistent_isolate.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart' show HeldRow, HeldReceipt, heldReplayWorker;

import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/utils/wal_index_lock.dart';

export 'package:omi/services/wals/wal_sqlite_store.dart' show HeldRow, HeldReceipt, heldKey;

String _hash(String s) => sha256.convert(utf8.encode(s)).toString();

/// One database per owner. Only opaque lookup keys, timestamps, counts and
/// reason codes are searchable. Prepared transcripts and frozen POSTs are sealed.
/// No audio files or synthetic phone WALs. SQLite never runs on the UI isolate.
class HeldReplayQueue {
  HeldReplayQueue._(this._path, this._account, this._secret);
  final String _path;
  final String _account;
  final Uint8List _secret;
  static const _storage = FlutterSecureStorage(
    aOptions: AndroidOptions(encryptedSharedPreferences: true),
    iOptions: IOSOptions(accessibility: KeychainAccessibility.first_unlock_this_device),
  );

  static Future<String> _location(String account) async {
    // The native journal directory is backup-excluded and available after
    // first unlock. Android disables application backup in its manifest.
    final dir = Platform.isIOS
        ? await const MethodChannel('com.omi/pendant_journal').invokeMethod<String>('directory')
        : (await getApplicationSupportDirectory()).path;
    if (dir == null || dir.isEmpty) throw StateError('Private storage unavailable');
    return '$dir/held-$account.sqlite';
  }

  static Future<HeldReplayQueue> open(String owner) async {
    if (owner.isEmpty) throw StateError('Missing replay owner');
    final account = _hash(owner);
    final path = await _location(account);
    return withWalIndexLock(path, () async {
      if ((await readErasableAccountUids()).contains(owner)) throw StateError('Retired replay owner');
      final name = 'held-v1-$account';
      var encoded = await _storage.read(key: name);
      if (encoded == null) {
        // Never replace an unavailable key for an existing queue.
        if (await File(path).exists()) throw StateError('Replay key unavailable');
        final key = await AesGcm.with256bits().newSecretKey();
        encoded = base64Encode(await key.extractBytes());
        await _storage.write(key: name, value: encoded);
        if (await _storage.read(key: name) != encoded) throw StateError('Replay key unavailable');
      }
      final queue = HeldReplayQueue._(path, account, base64Decode(encoded));
      await queue._request<void>('open');
      return queue;
    });
  }

  static Future<bool> exists(String owner) async => File(await _location(_hash(owner))).exists();

  static Future<void> purge(String owner) async {
    if (owner.isEmpty) return;
    final account = _hash(owner);
    final path = await _location(account);
    await withWalIndexLock(path, () async {
      if (!await File(path).exists()) return;
      await _storage.delete(key: 'held-v1-$account');
      for (final suffix in ['', '-journal', '-wal', '-shm']) {
        final file = File('$path$suffix');
        if (await file.exists()) await file.delete();
      }
    });
  }

  Future<Uint8List> seal(String key, Map<String, dynamic> data) async {
    final box = await AesGcm.with256bits()
        .encrypt(utf8.encode(jsonEncode(data)), secretKey: SecretKey(_secret), aad: utf8.encode('$_account/$key'));
    return box.concatenation();
  }

  Future<Map<String, dynamic>> read(HeldRow row) async {
    final box = SecretBox.fromConcatenation(row.payload!, nonceLength: 12, macLength: 16);
    final bytes = await AesGcm.with256bits()
        .decrypt(box, secretKey: SecretKey(_secret), aad: utf8.encode('$_account/${row.key}'));
    return jsonDecode(utf8.decode(bytes)) as Map<String, dynamic>;
  }

  // No closure, secure-storage key or active runner crosses the worker boundary.
  static final _worker = PersistentIsolate('held_replay', heldReplayWorker);

  Future<T> _request<T>(Object op) => _worker.request<T>((_path, op));
  Future<bool> limited(int now) => _request(('limited', now));
  Future<void> throttle(int until) => _request(('throttle', until));

  /// Eligible units mapped to whether their transcript is already staged.
  Future<Map<String, bool>> eligible(List<String> ids, int now, bool rollback) =>
      _request(('eligible', ids, now, rollback));
  Future<HeldRow?> claim(String key, int capture, int now,
          {required bool rollback, bool commit = false, bool probe = false}) =>
      _request(('claim', key, capture, now, rollback, commit, probe));
  Future<bool> finish(HeldRow claim, String reason, int now, {Uint8List? prepared, bool report = false}) =>
      _request(('finish', claim.key, claim.token, claim.attempts, reason, now, prepared, report));
  Future<HeldRow?> freeze(String key, List<String> keys, int capture, Uint8List payload, int now) =>
      _request(('freeze', key, keys, capture, payload, now));
  Future<List<HeldRow>> batches(int now) => _request(('batches', now));
  Future<bool> acknowledge(HeldRow claim, int now) => _request(('ack', claim.key, claim.token, now));

  Future<Map<String, int>> takeFailures(int now) => _request(('takeFailures', now));
  Future<List<HeldReceipt>> receipts(int now) => _request(('receipts', now));
}
