import 'dart:async';
import 'dart:ffi' show Abi;
import 'dart:io';
import 'dart:isolate';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:crypto/crypto.dart';
import 'package:device_info_plus/device_info_plus.dart';
import 'package:flutter/foundation.dart' show compute;
import 'package:flutter/services.dart' show MethodChannel, rootBundle;
import 'package:http/http.dart' as http;
import 'package:package_info_plus/package_info_plus.dart';
import 'package:path_provider/path_provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/android_onnx_compatibility.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/phone_power_source.dart';
import 'package:omi/services/on_device/sherpa_batch_engine.dart';
import 'package:omi/services/on_device/sherpa_decode_guard.dart';
import 'package:omi/utils/logger.dart';

/// Model files live in `<app support>/models/sherpa/<model id>/`; a model is installed when its
/// [installedMarker] names its pinned revision. Only one model is kept: starting a download, or
/// picking another model, deletes the others.
const String installedMarker = '.installed';

/// Retries per file within one download, with these waits; a later attempt resumes the partial file.
const List<Duration> asrDownloadBackoff = [Duration(seconds: 2), Duration(seconds: 10), Duration(seconds: 30)];

/// How often a download waiting for Wi-Fi or a charger checks again.
const Duration asrDownloadRecheck = Duration(minutes: 1);

/// How often a charging-only download checks, while it runs, that the phone is still charging.
const Duration asrDownloadPowerPoll = Duration(seconds: 15);

/// Reads the phone facts model choice depends on. The ABI is this process's own (an x86_64
/// emulator that translates arm64 still loads x86_64 libraries). Only RAM can be reused across OS
/// upgrades. A headless worker must also verify the current SDK before opening a model.
Future<AsrDevice> readAsrDevice() async {
  const ramKey = 'onDeviceTranscription.deviceRamMiB';
  final arm64 = Abi.current() == Abi.androidArm64;
  var onnxCompatible = false;
  try {
    onnxCompatible = runsBundledOnnx();
  } catch (e) {
    Logger.debug('[SherpaModel] ONNX compatibility unknown: $e');
  }
  final prefs = SharedPreferencesUtil();
  int? sdk;
  try {
    final info = await DeviceInfoPlugin().androidInfo;
    sdk = info.version.sdkInt;
    final ram = info.physicalRamSize;
    if (ram > 0) await prefs.saveInt(ramKey, ram);
    return AsrDevice(androidSdk: sdk, arm64: arm64, onnxCompatible: onnxCompatible, ramMiB: ram > 0 ? ram : null);
  } catch (e) {
    Logger.debug('[SherpaModel] device info unavailable: $e');
    final ram = prefs.getInt(ramKey);
    return AsrDevice(androidSdk: sdk, arm64: arm64, onnxCompatible: onnxCompatible, ramMiB: ram > 0 ? ram : null);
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

typedef SherpaRecognizerOpener = Future<SherpaBatchEngine?> Function(
  AsrModelSpec spec,
  String directory, {
  required String language,
  SherpaDecodeGuard? guard,
});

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
    SherpaRecognizerOpener? openRecognizer,
    AsrChoice Function({required String language, required String picked, required AsrDevice device})? choose,
    this.backoff = asrDownloadBackoff,
    this.recheck = asrDownloadRecheck,
    this.powerPoll = asrDownloadPowerPoll,
  })  : _readDevice = readDevice ?? readAsrDevice,
        _readSettings = readSettings ?? (() => OnDeviceSettingsStore().load()),
        _readLanguage = readLanguage ?? (() => SharedPreferencesUtil().userPrimaryLanguage),
        _root = root ?? _defaultRoot,
        _checkConnectivity = checkConnectivity ?? (() => Connectivity().checkConnectivity()),
        _connectivityChanges = connectivityChanges,
        _power = power ?? const NativePhonePowerSource(),
        _newClient = newClient ?? http.Client.new,
        _hashFile = hashFile ?? sha256OfFile,
        _openRecognizer = openRecognizer ?? SherpaBatchEngine.open,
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
  final SherpaRecognizerOpener _openRecognizer;
  final _verifiedFiles = <String, ({String digest, int size, DateTime modified, DateTime changed})>{};
  final AsrChoice Function({required String language, required String picked, required AsrDevice device}) _choose;
  final List<Duration> backoff;
  final Duration recheck;
  final Duration powerPoll;

  OnDeviceModelStatus _status = const OnDeviceModelStatus(phase: OnDeviceModelPhase.notDownloaded, sizeBytes: 0);
  AsrChoice? _choice;
  // The model (id and revision) [_status] was last worked out for; null before the first check.
  String? _statusFor;
  AsrDevice? _device;
  http.Client? _client;
  Timer? _waiting;
  bool _waitingWifiOnly = true;
  bool _disposed = false;

  @override
  OnDeviceModelStatus get status => _status;

  /// The model this phone uses now, after [refresh].
  AsrChoice? get choice => _choice;

  /// Held recordings can predate a language change. Keep one resumable
  /// replay pack separate from the selected model and its settings.
  SherpaOnDeviceModel? forHeldReplay(String language) {
    final device = _device;
    if (device == null || _choose(language: language, picked: _readSettings().asrModel, device: device).spec == null) {
      return null;
    }
    return SherpaOnDeviceModel(
      readDevice: _readDevice,
      readSettings: _readSettings,
      readLanguage: () => language,
      root: () async => Directory('${(await _root()).path}/held'),
      checkConnectivity: _checkConnectivity,
      connectivityChanges: _connectivityChanges,
      power: _power,
      newClient: _newClient,
      hashFile: _hashFile,
      openRecognizer: _openRecognizer,
      choose: _choose,
      backoff: backoff,
    );
  }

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

  static String _keyOf(AsrModelSpec? spec) => spec == null ? 'none' : '${spec.directoryName}@${spec.revision}';

  /// The current choice. The language (or the pick) can move the choice to another model while the
  /// app runs; the status then follows that model's files on disk, so a model the new language
  /// needs and that is not installed shows as not downloaded, not as the old model's "installed".
  Future<AsrChoice> _resolve() async {
    if (_device == null) await _removeRetiredModels();
    final device = _device?.androidSdk != null ? _device! : await _readDevice();
    _device = device;
    final language = normalizeAsrLanguage(_readLanguage(), deviceLocale: Platform.localeName);
    final choice = _choose(language: language, picked: _readSettings().asrModel, device: device);
    if (choice != _choice) {
      _choice = choice;
      notifyListeners();
    }
    if (_status.phase != OnDeviceModelPhase.downloading && _statusFor != _keyOf(choice.spec)) {
      await _check(choice.spec, keepFailure: false);
    }
    return choice;
  }

  /// Works out [_status] for [spec] from disk. A failure is kept only for the model it happened to;
  /// a Wi-Fi or charger wait is kept because its retry downloads whatever the choice is then.
  Future<void> _check(AsrModelSpec? spec, {required bool keepFailure}) async {
    _statusFor = _keyOf(spec);
    final installed = spec != null && await _isInstalled(spec);
    // A download that started while the disk was read is the newer answer.
    if (_isDownloading) return;
    if (spec == null) {
      _set(const OnDeviceModelStatus(phase: OnDeviceModelPhase.unsupported, sizeBytes: 0));
    } else if (installed) {
      _set(OnDeviceModelStatus(phase: OnDeviceModelPhase.installed, sizeBytes: spec.sizeBytes));
    } else if ((keepFailure && _status.phase == OnDeviceModelPhase.failed) || _waiting != null) {
      // Keep the failure, or the Wi-Fi/charger wait, visible; only the size follows the choice.
      _set(OnDeviceModelStatus(
          phase: _status.phase, sizeBytes: spec.sizeBytes, waitingForCharger: _status.waitingForCharger));
    } else {
      _set(OnDeviceModelStatus(phase: OnDeviceModelPhase.notDownloaded, sizeBytes: spec.sizeBytes));
    }
  }

  Future<Directory> _dirFor(AsrModelSpec spec) async => Directory('${(await _root()).path}/${spec.directoryName}');

  Future<bool> _isInstalled(AsrModelSpec spec) async {
    final dir = await _dirFor(spec);
    final marker = File('${dir.path}/$installedMarker');
    if (!await marker.exists() || (await marker.readAsString()).trim() != spec.revision) return false;
    for (final download in spec.files) {
      final file = download.unpacked ?? download;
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

  /// Opens the recognizer for the current choice, or returns null when that model is not installed
  /// (for example, the language moved to a model not downloaded yet). The caller keeps the audio
  /// pending, and [status] now offers the download.
  Future<SherpaBatchEngine?> openEngine({required String language}) async {
    final spec = (await _resolve()).spec;
    if (spec == null || !await _isInstalled(spec)) {
      if (_status.phase != OnDeviceModelPhase.downloading) await _check(spec, keepFailure: true);
      return null;
    }
    final dir = await _dirFor(spec);
    SherpaDecodeGuard? guard;
    if (Platform.isAndroid && spec.id != AsrModelId.tinyAsr) {
      final package = await PackageInfo.fromPlatform();
      final support = await getApplicationSupportDirectory();
      guard = SherpaDecodeGuard(
        File('${support.path}/sherpa-decode/${spec.id.name}.json'),
        '${package.version}+${package.buildNumber}/${spec.revision}/${Abi.current()}',
      );
      await SherpaBatchEngine.checkModel(spec, guard);
    }
    for (final download in spec.files) {
      final file = download.unpacked ?? download;
      if (!await _verifyFile(File('${dir.path}/${file.name}'), file, reuseVerification: true)) {
        // Keep the download eligible to repair this installation. Its reuse path verifies files too.
        try {
          await File('${dir.path}/$installedMarker').delete();
        } on PathNotFoundException {
          // Another runner already invalidated the installation.
        }
        await _check(spec, keepFailure: false);
        Logger.warning({'event': 'sherpa_model_integrity_failed', 'model': spec.id.name, 'file': file.name});
        return null;
      }
    }
    if (spec.id == AsrModelId.tinyAsr) {
      final vad = File('${dir.path}/silero_vad.onnx');
      final data = await rootBundle.load('assets/models/silero_vad.onnx');
      final bytes = data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes);
      // Never truncate the file another foreground or headless engine may be opening.
      final temp = await dir.createTemp('vad-');
      try {
        final staged = await File('${temp.path}/vad').writeAsBytes(bytes);
        await staged.rename(vad.path);
      } finally {
        await temp.delete(recursive: true);
      }
    }
    return _openRecognizer(spec, dir.path,
        language: normalizeAsrLanguage(language, deviceLocale: Platform.localeName), guard: guard);
  }

  Future<bool> _verifyFile(File target, AsrModelFile file, {bool reuseVerification = false}) async {
    final stat = await target.stat();
    if (stat.type != FileSystemEntityType.file || stat.size != file.sizeBytes) return false;
    final stamp = (digest: file.sha256, size: stat.size, modified: stat.modified, changed: stat.changed);
    if (reuseVerification && _verifiedFiles[target.path] == stamp) return true;
    _verifiedFiles.remove(target.path);
    if (await _hashFile(target.path) != file.sha256) return false;
    // A concurrent replacement must go through verification on its own.
    final after = await target.stat();
    if (after.size != stat.size || after.modified != stat.modified || after.changed != stat.changed) return false;
    if (reuseVerification) _verifiedFiles[target.path] = stamp;
    return true;
  }

  @override
  Future<void> refresh() async {
    if (_status.phase == OnDeviceModelPhase.downloading) return;
    final spec = (await _resolve()).spec;
    if (_status.phase == OnDeviceModelPhase.downloading) return;
    await _check(spec, keepFailure: true);
  }

  /// The reader picked a model (or Auto) in settings: stop any download, delete every other model,
  /// and show the new choice. The new model downloads when setup or the runner asks for it.
  Future<void> choiceChanged() async {
    cancel();
    _stopWaiting();
    final spec = (await _resolve()).spec;
    if (spec == null) return refresh();
    await _lockInstallation();
    try {
      await _deleteAllExcept(spec.directoryName);
    } finally {
      await _unlockInstallation();
    }
    _status = OnDeviceModelStatus(phase: OnDeviceModelPhase.notDownloaded, sizeBytes: spec.sizeBytes);
    await refresh();
    notifyListeners();
  }

  Future<void> _removeRetiredModels() async {
    final root = await _root();
    for (final id in retiredAsrModels) {
      final dir = Directory('${root.path}/$id');
      try {
        if (await dir.exists()) await dir.delete(recursive: true);
      } on FileSystemException catch (e) {
        Logger.debug('[SherpaModel] retired cache cleanup: $e');
      }
    }
  }

  // The process-wide Android lease is released on engine teardown, including
  // WorkManager timeouts. Keep contention bounded even during a slow download.
  static const _lease = MethodChannel('com.omi/on_device/install');
  static bool _installing = false;

  static Future<void> _lockInstallation() async {
    final wait = Stopwatch()..start();
    while (wait.elapsed < const Duration(seconds: 5)) {
      if (!_installing) {
        _installing = true;
        try {
          if (!Platform.isAndroid || await _lease.invokeMethod<bool>('acquire') == true) return;
        } catch (_) {
          _installing = false;
          rethrow;
        }
        _installing = false;
      }
      await Future<void>.delayed(const Duration(milliseconds: 100));
    }
    throw TimeoutException('Another speech model installation is running');
  }

  static Future<void> _unlockInstallation() async {
    try {
      if (Platform.isAndroid) await _lease.invokeMethod<void>('release');
    } finally {
      _installing = false;
    }
  }

  Future<void> _deleteAllExcept(String? keep) async {
    _verifiedFiles.clear();
    final root = await _root();
    if (!await root.exists()) return;
    await for (final entry in root.list()) {
      if (entry is Directory && entry.uri.pathSegments.where((s) => s.isNotEmpty).last != keep) {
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

  bool get _isDownloading => _status.phase == OnDeviceModelPhase.downloading;

  @override
  Future<void> download({required bool wifiOnly}) async {
    if (_isDownloading) return;
    final spec = (await _resolve()).spec;
    if (spec == null) return refresh();
    if (await _isInstalled(spec)) {
      _stopWaiting();
      return refresh();
    }
    final waitForWifi = wifiOnly && !(await _checkConnectivity()).contains(ConnectivityResult.wifi);
    final waitForCharger = !waitForWifi && _readSettings().chargingOnlyDownload && !(await _power.read()).isCharging;
    // Another tap or the runner can have started the download during the checks above, and two of them
    // would write the same partial files. Nothing is awaited between here and the downloading phase.
    if (_disposed || _isDownloading || _keyOf(_choice?.spec) != _keyOf(spec)) return;
    if (waitForWifi) {
      _waitAndRetry(wifiOnly: wifiOnly);
      _set(OnDeviceModelStatus(phase: OnDeviceModelPhase.waitingForWifi, sizeBytes: spec.sizeBytes));
      return;
    }
    if (waitForCharger) {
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
    _statusFor = _keyOf(spec);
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
    // Charging-only: unplugging pauses the download (partial files stay) until the charger is back.
    var unplugged = false;
    Timer? powerWatch;
    powerWatch = Timer.periodic(powerPoll, (_) async {
      if (!_readSettings().chargingOnlyDownload) return;
      final charging = (await _power.read()).isCharging;
      if (charging || !identical(_client, client) || wifiLost) return;
      unplugged = true;
      powerWatch?.cancel();
      cancel();
    });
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
    var locked = false;
    try {
      await _lockInstallation();
      locked = true;
      if (!identical(_client, client)) throw StateError('Download cancelled');
      if (await _isInstalled(spec)) {
        _set(OnDeviceModelStatus(phase: OnDeviceModelPhase.installed, sizeBytes: total));
        return;
      }
      await _deleteAllExcept(spec.directoryName);
      final dir = await _dirFor(spec);
      await dir.create(recursive: true);
      final marker = File('${dir.path}/$installedMarker');
      if (await marker.exists()) await marker.delete();
      for (final file in spec.files) {
        final target = File('${dir.path}/${file.name}');
        if (!await _verifyFile(target, file)) {
          await _fetchWithRetry(client, spec, file, target, (bytes, added) => progress(bytes, newBytes: added));
        }
        final raw = file.unpacked;
        if (raw != null) {
          final output = File('${dir.path}/${raw.name}');
          await compute(_unpack, (target.path, output.path, raw));
          await target.delete();
        }
        if (!identical(_client, client)) throw StateError('Download cancelled');
        done += file.sizeBytes;
        progress(0, newBytes: 0);
      }
      final staged = await File('${marker.path}.part').writeAsString(spec.revision, flush: true);
      await staged.rename(marker.path);
      _set(OnDeviceModelStatus(phase: OnDeviceModelPhase.installed, sizeBytes: total));
    } catch (e) {
      Logger.debug('[SherpaModel] download stopped: $e');
      final contended = !locked && e is TimeoutException;
      final cancelled = !identical(_client, client);
      if (!_disposed && (wifiLost || unplugged || (contended && !cancelled))) _waitAndRetry(wifiOnly: wifiOnly);
      _set(OnDeviceModelStatus(
        phase: wifiLost
            ? OnDeviceModelPhase.waitingForWifi
            : cancelled || contended
                ? OnDeviceModelPhase.notDownloaded
                : OnDeviceModelPhase.failed,
        sizeBytes: total,
        waitingForCharger: unplugged && !wifiLost,
      ));
    } finally {
      powerWatch.cancel();
      if (locked) await _unlockInstallation();
      await wifiWatch?.cancel();
      client.close();
      if (identical(_client, client)) _client = null;
    }
  }

  // Bound memory and disk use, and verify the exact bytes native code will load.
  static Future<void> _unpack((String, String, AsrModelFile) input) async {
    final (archive, output, raw) = input;
    final staged = File('$output.part');
    var length = 0;
    final sink = _DigestSink();
    final digest = sha256.startChunkedConversion(sink);
    try {
      await File(archive).openRead().transform(gzip.decoder).map((chunk) {
        length += chunk.length;
        if (length > raw.sizeBytes) throw AsrChecksumMismatch(raw.name);
        digest.add(chunk);
        return chunk;
      }).pipe(staged.openWrite());
      digest.close();
      if (length != raw.sizeBytes || sink.value.toString() != raw.sha256) throw AsrChecksumMismatch(raw.name);
      await staged.rename(output);
    } finally {
      if (await staged.exists()) await staged.delete();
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
    _verifiedFiles.clear();
    await _lockInstallation();
    try {
      await _deleteAllExcept(null);
    } finally {
      await _unlockInstallation();
    }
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
