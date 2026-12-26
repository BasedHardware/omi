# frozen_string_literal: true

require 'fileutils'
require 'minitest/autorun'
require 'open3'
require 'tmpdir'

class HomeWidgetDevicesTest < Minitest::Test
  STORE = File.read(File.expand_path('../BatteryWidget/SharedDefaults.swift', __dir__), encoding: 'UTF-8')
  GROUP = 'group.com.friend-app-with-wearable.ios12'

  # Runs the shipped store on settings of its own, never on the real App Group.
  def test_the_widget_shows_only_published_wearables
    suite = "omi-widget-devices-#{Process.pid}"
    assert_equal 1, STORE.scan(GROUP).length
    Dir.mktmpdir('omi-widget-devices') do |directory|
      File.write(File.join(directory, 'SharedDefaults.swift'), STORE.sub(GROUP, suite))
      File.write(File.join(directory, 'main.swift'), <<~SWIFT)
        import Foundation
        let saved = SharedWidgetStore.defaults!
        defer { saved.removePersistentDomain(forName: appGroupIdentifier) }
        // A connected wearable keeps writing these, also while nobody is signed in.
        saved.set("Ada's Omi", forKey: BatteryWidgetKeys.deviceName)
        saved.set(true, forKey: BatteryWidgetKeys.isConnected)
        saved.set(Date(), forKey: BatteryWidgetKeys.lastUpdated)
        precondition(SharedWidgetStore.devices().isEmpty)
        saved.set(#"{"devices":[]}"#, forKey: HomeWidgetKeys.devices)
        precondition(SharedWidgetStore.devices().isEmpty)
        saved.set(#"{"devices":[{"id":"1","name":"Omi","image":"device-omi","connected":true,"battery":80,"charging":false}]}"#,
                  forKey: HomeWidgetKeys.devices)
        precondition(SharedWidgetStore.devices().map { $0.name } == ["Omi"])
      SWIFT
      binary = File.join(directory, 'widget-devices')
      output, status = Open3.capture2e('swiftc', *Dir[File.join(directory, '*.swift')], '-o', binary)
      assert status.success?, output
      output, status = Open3.capture2e(binary)
      assert status.success?, output
    end
  ensure
    FileUtils.rm_f(File.expand_path("~/Library/Preferences/#{suite}.plist"))
  end
end
