// Minimal TwilioVoice surface used by OmiRecordingAudioDevice, so the real
// source compiles and runs on macOS without the Twilio pod.
import Foundation

public typealias AudioDeviceContext = UnsafeMutableRawPointer

public final class AudioFormat: NSObject {
    public init(channels: Int, sampleRate: UInt32, framesPerBuffer: Int) {}
}

public protocol AudioDeviceRenderer: AnyObject {
    func renderFormat() -> AudioFormat?
    func initializeRenderer() -> Bool
    func startRendering(_ context: AudioDeviceContext) -> Bool
    func stopRendering() -> Bool
}

public protocol AudioDeviceCapturer: AnyObject {
    func captureFormat() -> AudioFormat?
    func initializeCapturer() -> Bool
    func startCapturing(_ context: AudioDeviceContext) -> Bool
    func stopCapturing() -> Bool
}

public protocol AudioDevice: AudioDeviceRenderer, AudioDeviceCapturer {}

public func AudioDeviceReadRenderData(context: AudioDeviceContext, data: UnsafeMutableRawPointer, sizeInBytes: Int) {}
public func AudioDeviceWriteCaptureData(context: AudioDeviceContext, data: UnsafeMutableRawPointer, sizeInBytes: Int) {}
