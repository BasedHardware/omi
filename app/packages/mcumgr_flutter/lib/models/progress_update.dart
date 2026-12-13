part of mcumgr_flutter;

class ProgressUpdate {
  final int bytesSent;
  final int imageSize;
  final DateTime date;

  const ProgressUpdate(this.bytesSent, this.imageSize, this.date);
}

/// A failed update, with the state the native upgrade failed in.
class McuUpdateFailure implements Exception {
  final String message;
  final FirmwareUpgradeState? state;

  const McuUpdateFailure(this.message, this.state);

  /// The native upgrade failed before it sent any image data.
  bool get beforeUpload =>
      state == FirmwareUpgradeState.none ||
      state == FirmwareUpgradeState.requestMcuMgrParameters ||
      state == FirmwareUpgradeState.bootloaderInfo ||
      state == FirmwareUpgradeState.validate;

  @override
  String toString() => message;
}

class FirmwareUpgradeState {
  final String _rawValue;

  const FirmwareUpgradeState(this._rawValue);

  static const none = FirmwareUpgradeState("None");
  static const validate = FirmwareUpgradeState("Validate");
  static const upload = FirmwareUpgradeState("Upload");
  static const test = FirmwareUpgradeState("Test");
  static const reset = FirmwareUpgradeState("Reset");
  static const confirm = FirmwareUpgradeState("Confirm");
  static const success = FirmwareUpgradeState("Success");
  static const requestMcuMgrParameters = FirmwareUpgradeState("Request McuMgr parameters");
  static const eraseAppSettings = FirmwareUpgradeState("Erase app settings");
  static const bootloaderInfo = FirmwareUpgradeState("Bootloader info");

  static const values = [
    FirmwareUpgradeState.validate,
    FirmwareUpgradeState.upload,
    FirmwareUpgradeState.test,
    FirmwareUpgradeState.reset,
    FirmwareUpgradeState.confirm,
    FirmwareUpgradeState.success,
    FirmwareUpgradeState.requestMcuMgrParameters,
    FirmwareUpgradeState.eraseAppSettings,
    FirmwareUpgradeState.bootloaderInfo
  ];

  @override
  String toString() {
    return _rawValue;
  }
}
