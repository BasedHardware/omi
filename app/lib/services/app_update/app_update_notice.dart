import 'package:flutter/foundation.dart';

/// A newer store version the reader can install, for the quiet update surfaces: the dot on
/// Home's Settings gear and the Update Omi row at the top of Settings.
///
/// The update alert on Home ([MyUpgradeAlert]) sets it after each store check, and clears it when
/// there is nothing to install or the install is a TestFlight build (TestFlight updates itself).
class AppUpdateNotice extends ChangeNotifier {
  AppUpdateNotice();

  /// The app-wide notice Home and Settings listen to.
  static final AppUpdateNotice instance = AppUpdateNotice();

  String? _version;
  VoidCallback? _openStore;

  /// The store version on offer, like `1.0.605`; null when there is none.
  String? get version => _version;

  bool get available => _version != null;

  /// Offers [version]; [openStore] takes the reader to the store listing.
  void offer(String version, {required VoidCallback openStore}) {
    _openStore = openStore;
    if (_version == version) return;
    _version = version;
    notifyListeners();
  }

  void clear() {
    _openStore = null;
    if (_version == null) return;
    _version = null;
    notifyListeners();
  }

  /// Clears the offer only if [openStore] is still the one on record, so an alert going away does
  /// not erase an offer a newer alert already made (a new Home mounts before the old one is
  /// disposed, as after signing out and back in).
  void withdraw(VoidCallback openStore) {
    if (identical(_openStore, openStore)) clear();
  }

  /// Opens the store listing for the offered version. Does nothing when there is none.
  void openStore() => _openStore?.call();
}
