import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';

Brightness resolveAppearanceBrightness(ThemeMode mode, Brightness systemBrightness) => switch (mode) {
      ThemeMode.light => Brightness.light,
      ThemeMode.dark => Brightness.dark,
      ThemeMode.system => systemBrightness,
    };

/// Persists the user's appearance choice. Preference initialization preserves
/// System for existing installs and pins Light for new ones; unknown values use Light.
class AppearanceProvider extends ChangeNotifier {
  AppearanceProvider({String Function()? read, Future<void> Function(String)? write})
      : _read = read ?? (() => SharedPreferencesUtil().appearanceMode),
        _write = write ?? ((value) => SharedPreferencesUtil().setAppearanceMode(value)) {
    _mode = parse(_read());
  }

  final String Function() _read;
  final Future<void> Function(String) _write;
  late ThemeMode _mode;

  /// The reader's choice, as Settings shows it.
  ThemeMode get mode => _mode;

  bool _firstRun = false;

  /// Connect-first onboarding is on screen: it is drawn light, in the omi.me look, and what it opens
  /// (sheets, the store, support) has to match.
  bool get firstRun => _firstRun;

  ThemeMode get shown => _firstRun ? ThemeMode.light : _mode;

  void setFirstRun(bool value) {
    if (_firstRun == value) return;
    _firstRun = value;
    notifyListeners();
  }

  static ThemeMode parse(String? value) => switch (value) {
        'dark' => ThemeMode.dark,
        'system' => ThemeMode.system,
        _ => ThemeMode.light,
      };

  Future<void> setMode(ThemeMode mode) async {
    if (_mode != mode) {
      _mode = mode;
      notifyListeners();
    }
    await _write(mode.name);
  }
}
