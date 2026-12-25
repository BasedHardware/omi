import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/retention_tuning.dart';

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
    RetentionTuning.changes.addListener(_onTuning);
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

  /// The omi.me look in light mode: in connect-first onboarding, and in the whole app while the tuning
  /// payload asks for it. The payload can switch it while the app is open.
  bool get fresh => _firstRun || _tuned;
  bool _tuned = RetentionKnob.freshLook.value == 1;

  void _onTuning() {
    final tuned = RetentionKnob.freshLook.value == 1;
    if (_tuned == tuned) return;
    _tuned = tuned;
    notifyListeners();
  }

  @override
  void dispose() {
    RetentionTuning.changes.removeListener(_onTuning);
    super.dispose();
  }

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
