# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

# Call mic capacity and direct-call (no CallKit) interruption handling.
class CallAudioBufferAndInterruptionTest < Minitest::Test
  IOS = File.expand_path('..', __dir__)
  CALLS = File.join(IOS, 'Runner/PhoneCalls')

  def run_command(*command)
    output, status = Open3.capture2e(*command)
    assert status.success?, "command failed:\n#{output}"
    output
  end

  def test_capture_buffer_holds_quanta_above_the_nominal_size
    Dir.mktmpdir('omi-call-capture') do |directory|
      cache = File.join(directory, 'module-cache')
      run_command('swiftc', '-swift-version', '5', '-parse-as-library', '-emit-library', '-emit-module',
                  '-module-name', 'TwilioVoice', '-module-cache-path', cache,
                  File.join(__dir__, 'fixtures/twilio_voice_audio_device.swift'),
                  '-emit-module-path', File.join(directory, 'TwilioVoice.swiftmodule'),
                  '-o', File.join(directory, 'libTwilioVoice.dylib'))
      harness = File.join(directory, 'main.swift')
      File.write(harness, <<~SWIFT)
        import AudioToolbox
        import TwilioVoice

        let device = OmiRecordingAudioDevice()
        precondition(device.framesPerBuffer == 1024, "the Twilio AudioFormat size must not change")
        func chunks(frames: Int) -> [[Int]] {
            var result: [[Int]] = []
            OmiRecordingAudioDevice.forEachTwilioChunk(
                totalBytes: frames * device.bytesPerFrame,
                maxChunkBytes: Int(device.framesPerBuffer) * device.bytesPerFrame
            ) { result.append([$0, $1]) }
            return result
        }
        precondition(chunks(frames: 2048) == [[0, 2048], [2048, 2048]])
        precondition(chunks(frames: 2500) == [[0, 2048], [2048, 2048], [4096, 904]])
        precondition(chunks(frames: 960) == [[0, 1920]])

        // Checked on every host; the unit handle is never dereferenced.
        let capacity = OmiRecordingAudioDevice.CapturingContext(
            deviceContext: UnsafeMutableRawPointer(bitPattern: 1)!, audioUnit: AudioUnit(bitPattern: 1)!,
            maxFrames: OmiRecordingAudioDevice.maxCaptureFrames, bytesPerFrame: device.bytesPerFrame)
        precondition(capacity.bufferSizeBytes == 4096 * 2)

        // Hosts without a usable VoiceProcessingIO unit cannot check the live unit.
        if device.initializeCapturer() {
            let context = UnsafeMutableRawPointer.allocate(byteCount: 1, alignment: 1)
            precondition(device.startCapturing(context))
            precondition(device.getCapturingContext()!.bufferSizeBytes == 4096 * 2)
            _ = device.stopCapturing()
            device.teardown()
            context.deallocate()
            print("checked")
        } else {
            print("no audio unit, checked without one")
        }
      SWIFT
      binary = File.join(directory, 'capture-test')
      run_command('swiftc', '-swift-version', '5', '-module-cache-path', cache,
                  '-I', directory, '-L', directory, '-lTwilioVoice', '-Xlinker', '-rpath', '-Xlinker', directory,
                  File.join(CALLS, 'OmiRecordingAudioDevice.swift'), File.join(CALLS, 'OmiAudioLock.swift'),
                  harness, '-o', binary)
      puts "capture capacity: #{run_command(binary).lines.last}"
    end
  end

  def test_callbacks_and_capturer_use_the_checked_sizes
    source = File.read(File.join(CALLS, 'OmiRecordingAudioDevice.swift'), encoding: 'UTF-8')
    assert_includes source, 'maxFrames: Self.maxCaptureFrames'
    %w[AudioDeviceReadRenderData AudioDeviceWriteCaptureData].each do |call|
      assert_match(/forEachTwilioChunk\([^{]*\{ offset, length in\s+#{call}\([^\n]*data\.advanced\(by: offset\),\s+sizeInBytes: length\)/,
                   source)
    end
  end

  # macOS reports its own slice size for VoiceProcessingIO, so the iOS property is checked in source.
  def test_maximum_frames_per_slice_is_set_before_the_unit_is_initialized
    source = File.read(File.join(CALLS, 'OmiRecordingAudioDevice.swift'), encoding: 'UTF-8')
    set = source.index('AudioUnitSetProperty(unit, kAudioUnitProperty_MaximumFramesPerSlice')
    refute_nil set
    assert_operator set, :<, source.index('AudioUnitInitialize(unit)')
    assert_includes source, 'var maxFramesPerSlice = Self.maxCaptureFrames'
  end

  def test_direct_call_pauses_and_resumes_around_interruptions
    # AVAudioSession does not exist on macOS: compile the shipped coordinator against a fake.
    coordinator = File.read(File.join(CALLS, 'OmiDirectCallCoordinator.swift'), encoding: 'UTF-8')
    Dir.mktmpdir('omi-direct-call') do |directory|
      source = File.join(directory, 'OmiDirectCallCoordinator.swift')
      File.write(source, coordinator.sub("import AVFoundation\n", '').gsub('NotificationCenter.default', 'FakeCenter.shared'))
      harness = File.join(directory, 'main.swift')
      File.write(harness, <<~SWIFT)
        import Foundation

        let AVAudioSessionInterruptionTypeKey = "type"
        let AVAudioSessionInterruptionOptionKey = "option"

        final class AVAudioSession {
            static let shared = AVAudioSession()
            static func sharedInstance() -> AVAudioSession { shared }
            static let interruptionNotification = Notification.Name("interruption")
            enum InterruptionType: UInt { case ended = 0, began = 1 }
            struct InterruptionOptions: OptionSet {
                let rawValue: UInt
                static let shouldResume = InterruptionOptions(rawValue: 1)
            }
            struct CategoryOptions: OptionSet {
                let rawValue: UInt
                static let allowBluetooth = CategoryOptions(rawValue: 1)
                static let allowBluetoothA2DP = CategoryOptions(rawValue: 2)
            }
            struct SetActiveOptions: OptionSet {
                let rawValue: UInt
                static let notifyOthersOnDeactivation = SetActiveOptions(rawValue: 1)
            }
            enum Category { case playAndRecord }
            enum Mode { case voiceChat }
            var activations = 0
            func setCategory(_ category: Category, mode: Mode, options: CategoryOptions) throws {}
            func setPreferredSampleRate(_ rate: Double) throws {}
            func setPreferredIOBufferDuration(_ duration: TimeInterval) throws {}
            func setActive(_ active: Bool, options: SetActiveOptions = []) throws {
                if active { activations += 1 }
            }
        }

        // Keeps the last block so a callback already queued at removal time can be replayed.
        final class FakeCenter {
            static let shared = FakeCenter()
            var observers: [ObjectIdentifier: (Notification) -> Void] = [:]
            var lastBlock: ((Notification) -> Void)?
            func addObserver(forName: Notification.Name, object: Any?, queue: OperationQueue?,
                             using block: @escaping (Notification) -> Void) -> NSObjectProtocol {
                let token = NSObject()
                observers[ObjectIdentifier(token)] = block
                lastBlock = block
                return token
            }
            func removeObserver(_ token: NSObjectProtocol) { observers[ObjectIdentifier(token)] = nil }
        }

        func drain() { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) }
        func interrupt(_ type: UInt, option: UInt = 0) {
            let notification = Notification(
                name: AVAudioSession.interruptionNotification, object: AVAudioSession.shared,
                userInfo: [AVAudioSessionInterruptionTypeKey: type, AVAudioSessionInterruptionOptionKey: option])
            FakeCenter.shared.observers.values.forEach { $0(notification) }
            drain()
        }

        var events: [String] = []
        var coordinator: OmiDirectCallCoordinator? = OmiDirectCallCoordinator()
        coordinator!.onAudioSessionActivated = { events.append("on") }
        coordinator!.onAudioSessionDeactivated = { events.append("off") }
        var callUUID = UUID()
        func start() {
            callUUID = UUID()
            coordinator!.startCall(uuid: callUUID, phoneNumber: "+1", contactName: nil) { _ in }
            drain()
            events = []
        }

        start()
        start() // a second start replaces the observer instead of stacking it
        interrupt(1)
        precondition(events == ["off"])
        let before = AVAudioSession.shared.activations
        interrupt(0, option: 1)
        precondition(events == ["off", "on"] && AVAudioSession.shared.activations == before + 1)
        events = []
        interrupt(0)
        precondition(events.isEmpty, "no resume without shouldResume")

        coordinator!.endCall(uuid: UUID()) { _ in }
        coordinator!.reportCallEnded(uuid: UUID(), failed: false)
        coordinator!.reportCallEnded(uuid: UUID(), failed: true)
        drain()
        precondition(events.isEmpty, "another call's end must not deactivate")
        interrupt(1)
        precondition(events == ["off"], "another call's end must keep the observer")

        // A callback already queued on the main queue when the call ends is dropped.
        func endWithQueuedResume(_ end: () -> Void) {
            start()
            let queued = FakeCenter.shared.lastBlock!
            let activations = AVAudioSession.shared.activations
            end()
            queued(Notification(
                name: AVAudioSession.interruptionNotification, object: AVAudioSession.shared,
                userInfo: [AVAudioSessionInterruptionTypeKey: UInt(0), AVAudioSessionInterruptionOptionKey: UInt(1)]))
            drain()
            precondition(!events.contains("on") && AVAudioSession.shared.activations == activations,
                         "a stale interruption must not reactivate")
        }
        endWithQueuedResume { coordinator!.endCall(uuid: callUUID) { _ in } }
        endWithQueuedResume { coordinator!.reportCallEnded(uuid: callUUID, failed: false) }

        start()
        coordinator!.reportCallEnded(uuid: callUUID, failed: true)
        drain()
        precondition(events == ["off"], "a failed call releases the session")

        start()
        coordinator!.endCall(uuid: callUUID) { _ in }
        drain()
        events = []
        interrupt(1)
        precondition(events.isEmpty, "ended call must not observe")

        start()
        coordinator!.reportCallEnded(uuid: callUUID, failed: false)
        interrupt(0, option: 1)
        precondition(events.isEmpty, "remote hang-up must not observe")

        start()
        weak var released = coordinator
        coordinator = nil
        interrupt(1)
        precondition(released == nil && events.isEmpty)
      SWIFT
      binary = File.join(directory, 'direct-call-test')
      protocol_source = copy_without_avfoundation(File.join(CALLS, 'OmiCallCoordinatorProtocol.swift'), directory)
      run_command('swiftc', source, protocol_source, harness, '-o', binary)
      run_command(binary)
    end
  end

  private

  def copy_without_avfoundation(path, directory)
    copy = File.join(directory, File.basename(path))
    File.write(copy, File.read(path, encoding: 'UTF-8').sub("import AVFoundation\n", ''))
    copy
  end
end
