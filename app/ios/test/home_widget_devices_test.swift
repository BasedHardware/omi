import Foundation

@main
struct HomeWidgetDevicesTest {
    static func main() {
        let defaults = SharedWidgetStore.defaults!
        defer { defaults.removePersistentDomain(forName: appGroupIdentifier) }
        defaults.set("Old pendant", forKey: BatteryWidgetKeys.deviceName)
        defaults.set(true, forKey: BatteryWidgetKeys.isConnected)

        precondition(SharedWidgetStore.devices().map(\.name) == ["Old pendant"])

        defaults.set(#"{"devices":[]}"#, forKey: HomeWidgetKeys.devices)
        precondition(SharedWidgetStore.devices().isEmpty)
        print("home widget devices: assertions passed")
    }
}
