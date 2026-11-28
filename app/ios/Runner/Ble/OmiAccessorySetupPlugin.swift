import CoreBluetooth
import Flutter
import UIKit

#if canImport(AccessorySetupKit)
import AccessorySetupKit
#endif

/// Apple's accessory picker ("Nearby Accessories → Set Up") for the Omi pendant on iOS 18+.
///
/// Channel `com.omi/accessory_setup` (Dart: `lib/services/devices/accessory_setup.dart`):
/// - `isSupported` → Bool
/// - `pickOmi {serviceUuid, name}` → `{outcome: picked|cancelled|unavailable, bluetoothId?}`
///
/// The picker only authorizes the accessory; the app's own CoreBluetooth stack (OmiBleManager)
/// still finds and connects it by the returned identifier. An Omi this app already set up through
/// the picker is returned at once instead of showing an empty picker.
final class OmiAccessorySetupPlugin: NSObject {
  static let channelName = "com.omi/accessory_setup"

  private let channel: FlutterMethodChannel
  /// `OmiAccessoryPickerSession` on iOS 18+; kept untyped so the class loads on older systems.
  private var session: AnyObject?

  init(messenger: FlutterBinaryMessenger) {
    channel = FlutterMethodChannel(name: Self.channelName, binaryMessenger: messenger)
    super.init()
    channel.setMethodCallHandler { [weak self] call, result in
      self?.handle(call, result: result)
    }
  }

  static var isSupported: Bool {
    #if canImport(AccessorySetupKit)
    if #available(iOS 18.0, *) {
      // The picker refuses to show without the Info.plist declarations; check them so a build
      // missing them falls back to the in-app list instead of failing at runtime.
      let supports = Bundle.main.object(forInfoDictionaryKey: "NSAccessorySetupKitSupports") as? [String] ?? []
      return supports.contains("Bluetooth")
    }
    #endif
    return false
  }

  private func handle(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
    switch call.method {
    case "isSupported":
      result(Self.isSupported)
    case "pickOmi":
      guard Self.isSupported,
            let args = call.arguments as? [String: Any],
            let service = args["serviceUuid"] as? String
      else {
        result(["outcome": "unavailable"])
        return
      }
      let name = args["name"] as? String ?? "Omi"
      #if canImport(AccessorySetupKit)
      if #available(iOS 18.0, *) {
        let picker = OmiAccessoryPickerSession(serviceUuid: CBUUID(string: service), name: name) { [weak self] outcome in
          result(outcome)
          self?.session = nil
        }
        session = picker
        picker.start()
        return
      }
      #endif
      result(["outcome": "unavailable"])
    default:
      result(FlutterMethodNotImplemented)
    }
  }
}

#if canImport(AccessorySetupKit)
@available(iOS 18.0, *)
private final class OmiAccessoryPickerSession {
  private let session = ASAccessorySession()
  private let serviceUuid: CBUUID
  private let name: String
  private var completion: (([String: Any]) -> Void)?
  private var pickedId: String?

  init(serviceUuid: CBUUID, name: String, completion: @escaping ([String: Any]) -> Void) {
    self.serviceUuid = serviceUuid
    self.name = name
    self.completion = completion
  }

  func start() {
    session.activate(on: DispatchQueue.main) { [weak self] event in
      self?.handle(event)
    }
  }

  private func finish(_ outcome: [String: Any]) {
    guard let completion else { return }
    self.completion = nil
    completion(outcome)
    session.invalidate()
  }

  private func handle(_ event: ASAccessoryEvent) {
    switch event.eventType {
    case .activated:
      // Already set up for this app (a second run of onboarding, a reinstall restored by iCloud):
      // the picker would hide it, so hand it back directly.
      if let existing = session.accessories.first(where: { $0.bluetoothIdentifier != nil }),
         let id = existing.bluetoothIdentifier {
        finish(["outcome": "picked", "bluetoothId": id.uuidString])
        return
      }
      showPicker()
    case .accessoryAdded, .accessoryChanged:
      if let id = event.accessory?.bluetoothIdentifier {
        pickedId = id.uuidString
      }
    case .pickerDidDismiss:
      if let pickedId {
        finish(["outcome": "picked", "bluetoothId": pickedId])
      } else {
        finish(["outcome": "cancelled"])
      }
    case .invalidated:
      finish(["outcome": pickedId == nil ? "unavailable" : "picked", "bluetoothId": pickedId as Any])
    default:
      break
    }
  }

  private func showPicker() {
    let descriptor = ASDiscoveryDescriptor()
    descriptor.bluetoothServiceUUID = serviceUuid
    let item = ASPickerDisplayItem(name: name, productImage: Self.productImage(), descriptor: descriptor)
    session.showPicker(for: [item]) { [weak self] error in
      if let error {
        NSLog("[OmiAccessorySetup] showPicker failed: \(error.localizedDescription)")
        self?.finish(["outcome": "unavailable"])
      }
    }
  }

  /// The same pendant render the app's pairing screens use (Flutter asset), or a plain glyph.
  private static func productImage() -> UIImage {
    let key = FlutterDartProject.lookupKey(forAsset: "assets/images/omi-without-rope.webp")
    if let path = Bundle.main.path(forResource: key, ofType: nil), let image = UIImage(contentsOfFile: path) {
      return image
    }
    return UIImage(systemName: "circle.circle.fill") ?? UIImage()
  }
}
#endif
