import Foundation
import TwilioVoice

// The VoiceProcessingIO unit's callbacks retain the device; only teardown (or a
// failed setup's own cleanup) may release it. A leaked retain keeps the unit armed
// for the process lifetime, so every branch must end with the device deallocated.
@main
struct OmiRecordingAudioDeviceTest {
    static func main() {
        weak var released: OmiRecordingAudioDevice?
        var created = false
        var recreated = false
        autoreleasepool {
            let device = OmiRecordingAudioDevice()
            released = device
            created = device.initializeCapturer()
            precondition(device.isInitialized() == created, "a failed setup must not keep its unit")
            if created {
                device.teardown()
                precondition(!device.isInitialized(), "teardown must dispose the unit")
                precondition(!device.isStarted(), "teardown must stop the unit")
                // The next call's capturer re-creates the disposed unit.
                let context = UnsafeMutableRawPointer.allocate(byteCount: 1, alignment: 1)
                recreated = device.startCapturing(context)
                precondition(device.isInitialized() == recreated, "startCapturing must re-create the unit")
                _ = device.stopCapturing()
                device.teardown()
                context.deallocate()
            }
            device.teardown() // idempotent
        }
        precondition(released == nil, "device leaked: the callbacks' retain outlived teardown")
        print("audio device released (setup=\(created), recreated=\(recreated))")
    }
}
