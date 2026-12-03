// Owns the opt-in and deferred retry for iOS live speech setup.
// Capture uses a separate bridge with an installed-assets-only contract.

import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/experiments/live_preview_gate.dart';

enum LivePreviewPermission { unknown, notDetermined, authorized, blocked }

/// The iOS affordances for getting an engine ready. Capture uses its own
/// channel and never calls this service.
class LivePreviewSetup {
  static final instance = LivePreviewSetup();
  static const _channel = MethodChannel('com.omi/live_preview_setup');
  static const _attemptedKey = 'livePreview/askedOnLivePage';
  static const _pendingKey = 'livePreview/pendingSpeechAsset';

  final _preferences = SharedPreferencesUtil();
  bool _attemptedOnLivePage = false;
  Future<void>? _installation;

  bool get supported => Platform.isIOS;
  Future<bool> enabled() async => supported && await LivePreviewGate.requestAllowed();

  Future<LivePreviewPermission> permission() => _readPermission('permission');

  Future<LivePreviewPermission> request() async {
    final status = await _readPermission('requestPermission');
    if (status == LivePreviewPermission.authorized) unawaited(prepareAsset());
    return status;
  }

  /// A dismissible or interrupted system prompt may leave the OS status
  /// undetermined. Remember the attempt across page visits and launches.
  Future<LivePreviewPermission> requestFromLivePage() async {
    if (!supported || _attemptedOnLivePage || _preferences.getBool(_attemptedKey)) {
      return LivePreviewPermission.notDetermined;
    }
    _attemptedOnLivePage = true;
    unawaited(_preferences.saveBool(_attemptedKey, true).catchError((Object _) => false));
    return request();
  }

  Future<LivePreviewPermission> _readPermission(String method) async {
    if (!supported) return LivePreviewPermission.unknown;
    try {
      return switch (await _channel.invokeMethod<String>(method)) {
        'notDetermined' => LivePreviewPermission.notDetermined,
        'authorized' => LivePreviewPermission.authorized,
        'blocked' => LivePreviewPermission.blocked,
        _ => LivePreviewPermission.unknown,
      };
    } on PlatformException {
      return LivePreviewPermission.unknown;
    } on MissingPluginException {
      return LivePreviewPermission.unknown;
    }
  }

  Future<bool> openSettings() async {
    if (!supported) return false;
    try {
      return await _channel.invokeMethod<bool>('openSettings') ?? false;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }

  Future<void> prepareAsset() => _installOrDefer(optIn: true);

  /// Called at launch and resume. Only a request previously started from UI
  /// can opt in; native setup checks the current default network path.
  Future<void> resumePendingAsset() => _installOrDefer(optIn: false);

  Future<void> _installOrDefer({required bool optIn}) async {
    if (!supported || (!optIn && !_preferences.getBool(_pendingKey))) return;
    await (_installation ??= _install().whenComplete(() => _installation = null));
  }

  Future<void> _install() async {
    if (!await enabled()) return;
    try {
      await _preferences.saveBool(_pendingKey, true);
      final language = _preferences.hasSetPrimaryLanguage ? _preferences.userPrimaryLanguage : 'multi';
      final result = await _channel.invokeMethod<String>('installAsset', {'language': language});
      final currentLanguage = _preferences.hasSetPrimaryLanguage ? _preferences.userPrimaryLanguage : 'multi';
      if (result == 'complete' && currentLanguage == language) {
        await _preferences.saveBool(_pendingKey, false);
      }
    } on PlatformException {
      // Keep the pending bit for the next foreground retry.
    } on MissingPluginException {
      // A build without the native setup bridge cannot install an asset.
    }
  }
}
