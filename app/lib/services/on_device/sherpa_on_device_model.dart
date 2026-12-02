import 'dart:async';
import 'dart:ffi' show Abi;
import 'dart:io';
import 'dart:isolate';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:crypto/crypto.dart';
import 'package:device_info_plus/device_info_plus.dart';
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/phone_power_source.dart';
import 'package:omi/services/on_device/sherpa_batch_engine.dart';
import 'package:omi/utils/logger.dart';

/// Model files live in `<app support>/models/sherpa/<model id>/`; a model is installed when its
/// [installedMarker] names its pinned revision. Only one model is kept: starting a download, or
/// picking another model, deletes the others.
const String installedMarker = '.installed';

/// Retries per file within one download, with these waits; a later attempt resumes the partial file.
const List<Duration> asrDownloadBackoff = [Duration(seconds: 2), Duration(seconds: 10), Duration(seconds: 30)];

/// How often a download waiting for Wi-Fi or a charger checks again.
const Duration asrDownloadRecheck = Duration(minutes: 1);

/// Reads the phone facts model choice depends on. The ABI is this process's own (an x86_64
/// emulator that translates arm64 still loads x86_64 libraries). Memory is cached, so a headless
/// worker whose plugin call fails still picks the model the app installed.
Future<AsrDevice> readAsrDevice() async {
  const ramKey = 'onDeviceTranscription.deviceRamMiB';
  final arm64 = Abi.current() == Abi.androidArm64;
  final prefs = SharedPreferencesUtil();
  try {
    final ram = (await DeviceInfoPlugin().androidInfo).physicalRamSize;
    if (ram > 0) await prefs.saveInt(ramKey, ram);
    return AsrDevice(arm64: arm64, ramMiB: ram > 0 ? ram : null);
  } catch (e) {
    Logger.debug('[SherpaModel] device info unavailable: $e');
    final ram = prefs.getInt(ramKey);
    return AsrDevice(arm64: arm64, ramMiB: ram > 0 ? ram : null);
  }
}

/// SHA-256 of a file, off the UI isolate (Parakeet's encoder is 622 MiB).
Future<String> sha256OfFile(String path) => Isolate.run(() async {
      final sink = _DigestSink();
      final input = sha256.startChunkedConversion(sink);
      await for (final chunk in File(path).openRead()) {
        input.add(chunk);
      }
      input.close();
      return sink.value.toString();
    });

class _DigestSink implements Sink<Digest> {
  late Digest value;
  @override
  void add(Digest data) => value = data;
  @override
  void close() {}
}

class AsrChecksumMismatch implements Exception {
  const AsrChecksumMismatch(this.file);
  final String file;
  @override
  String toString() => 'Checksum mismatch: $file';
}

/// The Android speech model: chosen by language (or picked), downloaded on demand from
/// [asrModelBaseUrl], checksum-verified, resumable, and opened as a [SherpaBatchEngine].
class SherpaOnDeviceModel extends OnDeviceModel {
  SherpaOnDeviceModel({
    Future<AsrDevice> Function()? readDevice,
    OnDeviceSettings Function()? readSettings,
    String Function()? readLanguage,
    Future<Directory> Function()? root,
    Future<List<ConnectivityResult>> Function()? checkConnectivity,
    Stream<List<ConnectivityResult>>? connectivityChanges,
    PhonePowerSource? power,
    http.Client Function()? newClient,
    Future<String> Function(String path)? hashFile,
    AsrChoice Function({required String language, required String picked, required AsrDevice device})? choose,
    this.backoff = asrDownloadBackoff,
    this.recheck = asrDownloadRecheck,
  })  : _readDevice = readDevice ?? readAsrDevice,
        _readSettings = readSettings ?? (() => OnDeviceSettingsStore().load()),
        _readLanguage = readLanguage ?? (() => SharedPreferencesUtil().userPrimaryLanguage),
        _root = root ?? _defaultRoot,
        _checkConnectivity = checkConnectivity ?? (() => Connectivity().checkConnectivity()),
        _connectivityChanges = connectivityChanges,
        _power = power ?? const NativePhonePowerSource(),
        _newClient = newClient ?? http.Client.new,
        _hashFile = hashFile ?? sha256OfFile,
        _choose = choose ?? chooseAsrModel;

  static Future<Directory> _defaultRoot() async =>
      Directory('${(await getApplicationSupportDirectory()).path}/models/sherpa');

  final Future<AsrDevice> Function() _readDevice;
  final OnDeviceSettings Function() _readSettings;
  final String Function() _readLanguage;
  final Future<Directory> Function() _root;
  final Future<List<ConnectivityResult>> Function() _checkConnectivity;
  final Stream<List<ConnectivityResult>>? _connectivityChanges;
  final PhonePowerSource _power;
  final http.Client Function() _newClient;
  final Future<String> Function(String path) _hashFile;
  final AsrChoice Function({required String language, required String picked, required AsrDevice device}) _choose;
  final List<Duration> backoff;
  final Duration recheck;

  OnDeviceModelStatus _status = const OnDeviceModelStatus(phase: OnDeviceModelPhase.notDownloaded, sizeBytes: 0);
  AsrChoice? _choice;
  AsrDevice? _device;
  http.Client? _client;
  Timer? _waiting;
  bool _waitingWifiOnly = true;
  bool _disposed = false;

  @override
  OnDeviceModelStatus get status => _status;

  /// The model this phone uses now, after [refresh].
  AsrChoice? get choice => _choice;

  /// Phone facts, after [refresh].
  AsrDevice? get device => _device;

  @override
  String? get engine => _choice?.spec?.engine;

  @override
  bool get engineResolved => _choice != null;

  void _set(OnDeviceModelStatus status) {
    if (_disposed || status == _status) return;
    _status = status;
    notifyListeners();
  }

  Future<AsrChoice> _resolve() async {
    final device = _device ??= await _readDevice();
    final language = normalizeAsrLanguage(_readLanguage(), deviceLocale: Platform.localeName);
    final choice = _choose(language: language, picked: _readSettings().asrModel, device: device);
    if (choice != _choice) {
      _choice = choice;
      notifyListeners();
    }
    return choice;
  }

  Future<Directory> _dirFor(AsrModelSpec spec) async => Directory('${(await _root()).path}/${spec.id.name}');

  Future<bool> _isInstalled(AsrModelSpec spec) async {
    final dir = await _dirFor(spec);
    final marker = File('${dir.path}/$installedMarker');
    if (!await marker.exists() || (await marker.readAsString()).trim() != spec.revision) return false;
    for (final file in spec.files) {
      final f = File('${dir.path}/${file.name}');
      if (!await f.exists() || await f.length() != file.sizeBytes) return false;
    }
    return true;
  }

  /// The installed model's directory for the current choice, or null.
  Future<String?> installedDirectory() async {
    final spec = (await _resolve()).spec;
    if (spec == null || !await _isInstalled(spec)) return null;
    return (await _dirFor(spec)).path;
  }

  /// Opens the recognizer for the current choice. Throws when it is not installed (audio stays).
  Future<SherpaBatchEngine> openEngine({required String language}) async {
    final spec = (await _resolve()).spec;
    final dir = await installedDirectory();
    if (spec == null || dir == null) throw StateError('Speech model not installed');
    return SherpaBatchEngine.open(spec, dir, language: normalizeAsrLanguage(language));
  }

  @override
  Future<void> refresh() async {
    if (_status.phase == OnDeviceModelPhase.downloading) return;
    final spec = (await _resolve()).spec;
    if (spec == null) {
      _set(const OnDeviceModelStatus(phase: OnDeviceModelPhase.unsupported, sizeBytes: 0));
      return;
    }
    if (await _isInstalled(spec)) {
      _set(OnDeviceModelStatus(phase: OnDeviceModelPhase.installed, sizeBytes: spec.sizeBytes));
    } else if (_status.phase == OnDeviceModelPhase.failed || _waiting != null) {
      // Keep the failure, or the Wi-Fi/charger wait, visible; only the size follows the choice.
      _set(OnDeviceModelStatus(
          phase: _status.phase, sizeBytes: spec.sizeBytes, waitingForCharger: _status.waitingForCharger));
    } else {
      _set(OnDeviceModelStatus(phase: OnDeviceModelPhase.notDownloaded, sizeBytes: spec.sizeBytes));
    }
  }

  /// The reader picked a model (or Auto) in settings: stop any download, delete every other model,
  /// and show the new choice. The new model downloads when setup or the runner asks for it.
  Future<void> choiceChanged() async {
    cancel();
    _stopWaiting();
    final spec = (await _resolve()).spec;
    await _deleteAllExcept(spec?.id);
    _status = OnDeviceModelStatus(phase: OnDeviceModelPhase.notDownloaded, sizeBytes: spec?.sizeBytes ?? 0);
    await refresh();
    notifyListeners();
  }

  Future<void> _deleteAllExcept(AsrModelId? keep) async {
    final root = await _root();
    if (!await root.exists()) return;
    await for (final entry in root.list()) {
      if (entry is Directory && entry.uri.pathSegments.where((s) => s.isNotEmpty).last != keep?.name) {
        await entry.delete(recursive: true);
      }
    }
  }

  void _waitAndRetry({required bool wifiOnly}) {
    _waitingWifiOnly = wifiOnly;
    _waiting ??= Timer.periodic(recheck, (_) => unawaited(download(wifiOnly: _waitingWifiOnly)));
  }

  void _stopWaiting() {
    _waiting?.cancel();
    _waiting = null;
  }

  @override
  Future<void> download({required bool wifiOnly}) async {
    if (_status.phase == OnDeviceModelPhase.downloading) return;
    final spec = (await _resolve()).spec;
    if (spec == null) return refresh();
    if (await _isInstalled(spec)) {
      _stopWaiting();
      return refresh();
    }
    if (wifiOnly && !(await _checkConnectivity()).contains(ConnectivityResult.wifi)) {
      _waitAndRetry(wifiOnly: wifiOnly);
      _set(OnDeviceModelStatus(phase: OnDeviceModelPhase.waitingForWifi, sizeBytes: spec.sizeBytes));
      return;
    }
    if (_readSettings().chargingOnlyDownload && !(await _power.read()).isCharging) {
      _waitAndRetry(wifiOnly: wifiOnly);
      _set(OnDeviceModelStatus(
          phase: OnDeviceModelPhase.notDownloaded, sizeBytes: spec.sizeBytes, waitingForCharger: true));
      return;
    }
    _stopWaiting();
    await _download(spec, wifiOnly: wifiOnly);
  }

  Future<void> _download(AsrModelSpec spec, {required bool wifiOnly}) async {
    final client = _client = _newClient();
    var wifiLost = false;
    StreamSubscription<List<ConnectivityResult>>? wifiWatch;
    if (wifiOnly) {
      wifiWatch = (_connectivityChanges ?? Connectivity().onConnectivityChanged).listen((networks) {
        if (!networks.contains(ConnectivityResult.wifi)) {
          wifiLost = true;
          cancel();
        }
      });
    }
    final total = spec.sizeBytes;
    var done = 0;
    final started = DateTime.now();
    var fetched = 0;
    void progress(int fileBytes, {required int newBytes}) {
      fetched += newBytes;
      final elapsed = DateTime.now().difference(started).inMilliseconds;
      final rate = elapsed > 0 ? fetched / elapsed : 0;
      final left = total - done - fileBytes;
      _set(OnDeviceModelStatus(
        phase: OnDeviceModelPhase.downloading,
        progress: ((done + fileBytes) / total).clamp(0.0, 1.0),
        sizeBytes: total,
        timeLeft: rate > 0 ? Duration(milliseconds: (left / rate).round()) : null,
      ));
    }

    _set(OnDeviceModelStatus(phase: OnDeviceModelPhase.downloading, sizeBytes: total));
    try {
      await _deleteAllExcept(spec.id);
      final dir = await _dirFor(spec);
      await dir.create(recursive: true);
      final marker = File('${dir.path}/$installedMarker');
      if (await marker.exists()) await marker.delete();
      for (final file in spec.files) {
        final target = File('${dir.path}/${file.name}');
        if (!(await target.exists() && await target.length() == file.sizeBytes)) {
          await _fetchWithRetry(client, spec, file, target, (bytes, added) => progress(bytes, newBytes: added));
        }
        done += file.sizeBytes;
        progress(0, newBytes: 0);
      }
      await marker.writeAsString(spec.revision, flush: true);
      _set(OnDeviceModelStatus(phase: OnDeviceModelPhase.installed, sizeBytes: total));
    } catch (e) {
      Logger.debug('[SherpaModel] download stopped: $e');
      final cancelled = !identical(_client, client);
      if (wifiLost) _waitAndRetry(wifiOnly: wifiOnly);
      _set(OnDeviceModelStatus(
        phase: wifiLost
            ? OnDeviceModelPhase.waitingForWifi
            : cancelled
                ? OnDeviceModelPhase.notDownloaded
                : OnDeviceModelPhase.failed,
        sizeBytes: total,
      ));
    } finally {
      await wifiWatch?.cancel();
      client.close();
      if (identical(_client, client)) _client = null;
    }
  }

  Future<void> _fetchWithRetry(http.Client client, AsrModelSpec spec, AsrModelFile file, File target,
      void Function(int fileBytes, int added) onBytes) async {
    for (var attempt = 0;; attempt++) {
      try {
        await _fetch(client, spec, file, target, onBytes);
        return;
      } on AsrChecksumMismatch {
        rethrow;
      } catch (e) {
        if (!identical(_client, client) || attempt >= backoff.length) rethrow;
        Logger.debug('[SherpaModel] ${file.name} attempt ${attempt + 1} failed, resuming: $e');
        await Future<void>.delayed(backoff[attempt]);
        if (!identical(_client, client)) rethrow;
      }
    }
  }

  /// Downloads [file] into `<name>.part`, resuming from its length with an HTTP range, then checks
  /// its size and SHA-256 before renaming it into place. A mismatch deletes the partial file.
  Future<void> _fetch(http.Client client, AsrModelSpec spec, AsrModelFile file, File target,
      void Function(int fileBytes, int added) onBytes) async {
    final partial = File('${target.path}.part');
    var have = await partial.exists() ? await partial.length() : 0;
    if (have > file.sizeBytes) {
      await partial.delete();
      have = 0;
    }
    if (have < file.sizeBytes) {
      final response = await _send(client, spec.urlFor(file), from: have);
      if (response.statusCode == 200) {
        have = 0; // The server ignored the range; start over.
      } else if (response.statusCode != 206) {
        throw HttpException('Model download failed: ${response.statusCode}', uri: spec.urlFor(file));
      }
      final sink = partial.openWrite(mode: have == 0 ? FileMode.write : FileMode.append);
      onBytes(have, 0);
      try {
        await for (final chunk in response.stream) {
          sink.add(chunk);
          have += chunk.length;
          onBytes(have, chunk.length);
        }
      } finally {
        await sink.close();
      }
    }
    final length = await partial.length();
    if (length != file.sizeBytes || await _hashFile(partial.path) != file.sha256) {
      await partial.delete();
      throw AsrChecksumMismatch(file.name);
    }
    await partial.rename(target.path);
  }

  /// GET with a byte range, following redirects by hand so the range reaches the CDN.
  Future<http.StreamedResponse> _send(http.Client client, Uri url, {required int from}) async {
    var current = url;
    for (var hop = 0; hop < 5; hop++) {
      final request = http.Request('GET', current)..followRedirects = false;
      if (from > 0) request.headers['Range'] = 'bytes=$from-';
      final response = await client.send(request);
      final location = response.headers['location'];
      if (response.isRedirect || (response.statusCode >= 300 && response.statusCode < 400 && location != null)) {
        await response.stream.drain<void>();
        current = current.resolve(location!);
        continue;
      }
      return response;
    }
    throw HttpException('Too many redirects', uri: url);
  }

  @override
  void cancel() {
    _stopWaiting();
    final client = _client;
    _client = null;
    client?.close();
  }

  @override
  Future<void> remove() async {
    cancel();
    final root = await _root();
    if (await root.exists()) await root.delete(recursive: true);
    _status = OnDeviceModelStatus(phase: OnDeviceModelPhase.notDownloaded, sizeBytes: _choice?.spec?.sizeBytes ?? 0);
    await refresh();
    notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    cancel();
    super.dispose();
  }
}
