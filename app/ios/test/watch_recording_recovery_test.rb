# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

# Swift sources are UTF-8; do not let an unset shell locale (US-ASCII) decide.
Encoding.default_external = Encoding::UTF_8

class WatchRecordingRecoveryTest < Minitest::Test
  IOS = File.expand_path('..', __dir__)
  SCENARIOS = %w[roundtrip custody restart_tail stale_session storage_full unbound wrong_owner receipt_after_delete conflicting_retry corrupt_audio invalid_metadata out_of_order_rotation damaged_partial conflicting_partial oversized_partial transfer_queue transfer_owner_restart four_stuck_transfers refusal_reasons stale_folder bounded_writer].freeze

  def self.binary
    return @binary if @binary
    @directory = Dir.mktmpdir('omi-watch-recovery')
    @binary = File.join(@directory, 'recovery')
    source = File.join(IOS, 'Runner/WatchRecordingStore.swift')
    harness = File.join(IOS, 'test/fixtures/watch_recording_store_harness.swift')
    stdout, stderr, status = Open3.capture3('swiftc', '-parse-as-library', source, harness, '-o', @binary)
    raise "compile failed:\n#{stdout}\n#{stderr}" unless status.success?
    Minitest.after_run { FileUtils.remove_entry(@directory) }
    @binary
  end

  SCENARIOS.each do |scenario|
    define_method("test_#{scenario}") do
      stdout, stderr, status = Open3.capture3(self.class.binary, scenario)
      assert status.success?, "#{scenario} failed:\n#{stdout}\n#{stderr}"
      assert_equal "ok: #{scenario}\n", stdout
    end
  end

  def test_real_watch_and_phone_keep_file_custody_independent_of_live_recording_state
    watch = File.read(File.join(IOS, 'omiWatchApp/WatchAudioRecorderViewModel.swift'))
    phone = File.read(File.join(IOS, 'Runner/AppDelegate.swift'))
    receiver = phone.split('func session(_ session: WCSession, didReceive file: WCSessionFile)', 2).last.split('// Receive a message from watch', 2).first
    assert_includes watch, 'try archive?.append(bytes, sessionID: archiveSession)'
    assert_includes watch, 'session.transferFile(url'
    assert_includes watch, 'try archive?.acknowledge(fileName: name, digest: digest)'
    assert_includes receiver, 'WatchRecordingInbox.receive('
    assert_includes receiver, 'watchRecordingReceipt'
    refute_includes receiver, 'isRecordingActive'
    refute_includes receiver, 'Task {'
    project = File.read(File.join(IOS, 'Runner.xcodeproj/project.pbxproj'))
    assert_equal 3, project.scan(/WatchRecordingStore.swift in Sources \*\/,/).size, 'both phone flavors and the watch must compile the store'
  end

  def test_capture_and_recovery_use_the_same_watch_account
    watch = File.read(File.join(IOS, 'omiWatchApp/WatchAudioRecorderViewModel.swift'))
    start = watch.split('func startRecording()', 2).last.split('func stopRecording()', 2).first
    drain = watch.split('private func drainRecoveryTransfers(', 2).last.split('private func receiveRecoveryReceipt', 2).first
    assert_includes start, 'let owner = self.recoveryOwnerUID'
    assert_includes drain, 'let owner = recoveryOwnerUID'
    assert_equal 2, drain.scan(/pendingRecoverySegments = WatchRecoveryTransferQueue\.filesForOwner\(.*ownerUID: owner\)\.count/).size
  end

  def test_refused_files_are_explained_and_only_a_tap_cancels_transfers
    watch = File.read(File.join(IOS, 'omiWatchApp/WatchAudioRecorderViewModel.swift'))
    view = File.read(File.join(IOS, 'omiWatchApp/ContentView.swift'))
    phone = File.read(File.join(IOS, 'Runner/AppDelegate.swift'))
    receiver = phone.split('func session(_ session: WCSession, didReceive file: WCSessionFile)', 2).last.split('// Receive a message from watch', 2).first
    assert_equal 4, receiver.scan('refuseWatchRecording(').size, 'signed out, unreadable and failed files each answer the watch'
    assert_includes receiver, '"method": "watchRecordingRefused"'
    assert_includes watch, 'case "watchRecordingRefused":'
    assert_includes view, '.onAppear { viewModel.resumeRecoveryTransfers() }'
    assert_includes view, 'Button("watch.recovery.retry") { viewModel.retryRecoveryTransfers() }'
    assert_equal 1, watch.scan('.cancelStuck(').size
    refute_includes watch, 'removeItem', 'only the store may release a recording'
    strings = File.read(File.join(IOS, 'omiWatchApp/Localizable.xcstrings'))
    %w[signedOut otherAccount noSpace incomplete unavailable].each do |reason|
      assert_includes watch, "watch.recovery.refused.#{reason}"
      assert_includes strings, "\"watch.recovery.refused.#{reason}\""
    end
  end
end
