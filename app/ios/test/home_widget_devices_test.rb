# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'securerandom'
require 'tmpdir'

class HomeWidgetDevicesTest < Minitest::Test
  IOS_ROOT = File.expand_path('..', __dir__)

  def test_devices_falls_back_to_battery_keys_only_before_the_list_is_published
    Dir.mktmpdir('omi-home-widget-devices') do |directory|
      # A throwaway suite, so the test never touches the App Group's real defaults.
      source = File.read(File.join(IOS_ROOT, 'BatteryWidget/SharedDefaults.swift'), encoding: 'UTF-8')
      shared = File.join(directory, 'SharedDefaults.swift')
      File.write(shared, source.sub(/let appGroupIdentifier = ".*"/,
                                    "let appGroupIdentifier = \"widget-devices-#{SecureRandom.uuid}\""))
      binary = File.join(directory, 'home-widget-devices-test')
      output, status = Open3.capture2e('swiftc', '-parse-as-library', shared,
                                       File.join(__dir__, 'home_widget_devices_test.swift'), '-o', binary)
      assert status.success?, output
      output, status = Open3.capture2e(binary)
      assert status.success?, output
    end
  end
end
