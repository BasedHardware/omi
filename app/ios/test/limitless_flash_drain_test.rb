# frozen_string_literal: true

# Runs the real drain engine and page parser against a stand-in Limitless Pendant.
require 'minitest/autorun'
require 'open3'
require 'tmpdir'

class LimitlessFlashDrainTest < Minitest::Test
  LIMITLESS = File.expand_path('../Runner/Limitless', __dir__)
  # Same code, shorter waits.
  WAITS = {
    'cycleMs = 90_000' => 'cycleMs = 400',
    'firstCycleDelayMs = 5_000' => 'firstCycleDelayMs = 20',
    'stallMs: Int64 = 30_000' => 'stallMs: Int64 = 1_500',
    'stallCheckMs = 5_000' => 'stallCheckMs = 100',
    'modeSettleMs = 500' => 'modeSettleMs = 30',
    'leeway: .seconds(15)' => 'leeway: .milliseconds(1)',
    'leeway: .seconds(1)' => 'leeway: .milliseconds(1)',
    'import Flutter' => '',
    '    private init() {}' => '    init() {}'
  }.freeze

  def test_damaged_pages_are_asked_for_again_and_never_confirmed_unsaved
    engine = WAITS.reduce(File.read(File.join(LIMITLESS, 'LimitlessFlashDrainEngine.swift'))) do |source, (from, to)|
      assert_equal 1, source.scan(from).length, "expected once: #{from}"
      source.sub(from, to)
    end
    Dir.mktmpdir('omi-limitless-drain') do |directory|
      File.write(File.join(directory, 'engine.swift'), engine)
      binary = File.join(directory, 'drain-test')
      _, stderr, compile = Open3.capture3(
        'swiftc', '-parse-as-library', File.join(directory, 'engine.swift'),
        File.join(LIMITLESS, 'LimitlessProtocol.swift'), File.join(__dir__, 'limitless_flash_drain_test.swift'),
        '-o', binary
      )
      assert compile.success?, "swiftc failed:\n#{stderr}"
      stdout, stderr, run = Open3.capture3({ 'CFFIXED_USER_HOME' => directory }, binary)
      assert run.success?, "#{stdout}\n#{stderr}"
      assert_includes stdout, 'limitless flash drain: ok'
    end
  end
end
