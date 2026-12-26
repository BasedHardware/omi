import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/wals/wal.dart';

/// "Keep everything on this phone": while it is on, no recording and no text of one leaves the phone by
/// any route. Recordings are transcribed here, or wait here until they can be.
///
/// The choice belongs to the account that made it. It stays through sign-out for that account's return,
/// holds while nobody is signed in, and does not apply to another account.
abstract final class KeepOnPhone {
  static const _key = OnDeviceSettingsStore.keepOnDeviceKey;

  /// When each account had it on: `{uid: [[from, until], [from]]}` in seconds. An open pair is still on.
  /// The first `from` is negative when it was found on then, and since when is not known.
  static const timesKey = 'onDeviceTranscription.keptTimes';

  /// Stay on the phone when an account leaves it.
  static const keys = {_key, timesKey};

  /// Read from storage each time, so it holds before the on-device controller loads and whatever its
  /// flags say. A value that cannot be read, or was set aside as unreadable, counts as on.
  static bool get on {
    final prefs = SharedPreferencesUtil.rawPreferences;
    final value = prefs?.get(_key);
    if (prefs == null || value == false) return false;
    if (value == null && !prefs.getKeys().any((key) => key.startsWith('$_key.corrupt-'))) return false;
    final uid = SharedPreferencesUtil().uid;
    return uid.isEmpty || _isOpen(_times()[uid]) || !onForAnyone;
  }

  /// Some account on this phone is known to have it on.
  static bool get onForAnyone => _times().values.any(_isOpen);

  /// This account turns it on or off now. The caller stores the switch itself.
  static Future<void> turn(bool value) async {
    final found = note(on), turned = note(value, DateTime.now());
    await found;
    await turned;
  }

  /// Notes for this account whether it is on. Without [turnedAt] it was found that way: on since it was last
  /// off, or since nobody knows when. A stored value that could not be read is put right here.
  static Future<void> note(bool value, [DateTime? turnedAt]) async {
    final prefs = SharedPreferencesUtil(), uid = prefs.uid, own = _times()[uid] ?? const [];
    if (value && SharedPreferencesUtil.rawPreferences?.get(_key) != true) unawaited(prefs.saveBool(_key, true));
    if (uid.isEmpty || _isOpen(own) == value) return;
    final at = (turnedAt ?? DateTime.now()).millisecondsSinceEpoch ~/ 1000;
    final since = turnedAt != null
        ? at
        : own.isEmpty
            ? -at
            : own.last.last;
    final next = value
        ? [
            ...own,
            [since]
          ]
        : [
            ...own.take(own.length - 1),
            [own.last.first, at]
          ];
    await prefs.saveString(timesKey, jsonEncode({..._times(), uid: next}));
  }

  /// Whether [wal] was recorded, even in part, while the switch was on.
  static bool recordedWhileOn(Wal wal) => _during(wal, (from) => from.abs());

  /// Whether only a person may send [wal]: it was, or may have been, recorded while the switch was on.
  static bool staysHere(Wal wal) => _during(wal, (from) => max(from, 0));

  static bool _during(Wal wal, int Function(int from) start) {
    final end = wal.timerStart + wal.seconds;
    final times = _times()[SharedPreferencesUtil().uid] ?? const [];
    return times.any((t) => end > start(t.first) && (t.length == 1 || wal.timerStart < t.last));
  }

  /// Whether [wal] is from before the switch was found on. The app of that time could record for the cloud
  /// although it was on.
  static bool fromBefore(Wal wal) {
    final first = _times()[SharedPreferencesUtil().uid]?.first.first ?? 0;
    return first < 0 && wal.timerStart < -first;
  }

  /// Whether [wal] is phone-only because the switch was on. Other phone-only recordings may already have
  /// a live transcript, and a second one would be a duplicate conversation.
  static bool kept(Wal wal) => wal.capturedOnDeviceOnly == true && recordedWhileOn(wal);

  /// The formats this phone can turn into text. Others are kept, but wait.
  static bool decodes(BleAudioCodec codec) => codec.isOpusSupported() || codec == BleAudioCodec.pcm16;

  /// The phone copy of a live packet without the Omi header, in 10 ms pieces when it is plain PCM.
  static List<WalFrame> framesOf(Uint8List packet, BleAudioCodec codec) {
    final size = codec == BleAudioCodec.pcm16 ? 320 : packet.length;
    return [
      for (var at = 0; at < packet.length; at += size)
        WalFrame(
            payload: Uint8List.sublistView(packet, at, min(at + size, packet.length)),
            syncKey: FrameSyncKey.fromIndex(0)),
    ];
  }

  static bool _isOpen(List<List<int>>? times) => times != null && times.isNotEmpty && times.last.length == 1;

  /// Asked for every waiting recording, so the text is only read again when it changed.
  static Map<String, List<List<int>>> _times() {
    final raw = SharedPreferencesUtil().getString(timesKey);
    if (raw.isEmpty) return const {};
    if (_read case (final text, final times) when text == raw) return times;
    var times = const <String, List<List<int>>>{};
    try {
      times = {
        for (final MapEntry(:key, :value) in (jsonDecode(raw) as Map).entries)
          key as String: [for (final pair in value as List) List<int>.from(pair as List)],
      };
    } catch (_) {}
    _read = (raw, times);
    return times;
  }

  static (String, Map<String, List<List<int>>>)? _read;
}
