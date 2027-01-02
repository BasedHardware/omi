# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

class BatchAudioEnergyTest < Minitest::Test
  def test_native_batch_writes_settings_and_location
    ios_root = File.expand_path('..', __dir__)
    sources = %w[
      Runner/SafeFoundationSinks.swift
      Runner/Ble/OmiCaptureHealth.swift
      Runner/Ble/OmiBleCaptureSession.swift
      Runner/Batch/BaseBatchAudioWriter.swift
      Runner/Batch/OmiLockedParkUploader.swift
      Runner/Batch/BatchAudioWriter.swift
      Runner/Batch/LimitlessBatchAudioWriter.swift
      Runner/Limitless/LimitlessProtocol.swift
    ].map { |path| File.join(ios_root, path) }
    Dir.mktmpdir('omi-batch-energy') do |directory|
      # Keep private drain state accessible only to this test extension.
      engine = File.read(File.join(ios_root, 'Runner/Limitless/LimitlessFlashDrainEngine.swift'))
      harness = File.join(directory, 'BatchTests.swift')
      File.write(harness, engine.sub('import Flutter', '') + "\n" + File.read(File.join(__dir__, 'batch_audio_energy_test.swift')))
      sources << harness
      binary = File.join(directory, 'batch-energy-test')
      stdout, stderr, status = Open3.capture3('swiftc', '-parse-as-library', *sources, '-o', binary)
      assert status.success?, "swiftc failed:\n#{stdout}\n#{stderr}"
      stdout, stderr, status = Open3.capture3(binary)
      puts stdout if ENV['OMI_POLICY_BENCHMARK'] == '1'
      assert status.success?, "native batch assertions failed:\n#{stdout}\n#{stderr}"
    end
  end
end
