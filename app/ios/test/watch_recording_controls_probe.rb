# frozen_string_literal: true

# Manual SDK/simulator probe; not a hardware or paired-Watch acceptance test.
# Run in the CocoaPods Ruby environment, with --device <booted Watch UUID>.
require 'fileutils'
require 'json'
require 'open3'
require 'optparse'
require 'tmpdir'
require 'xcodeproj'

options = {}
OptionParser.new do |parser|
  parser.on('--device UUID') { |value| options[:device] = value }
  parser.on('--output PATH') { |value| options[:output] = File.expand_path(value) }
  parser.on('--built-watch-app PATH', 'Check the microphone purpose in an already built Watch app') do |value|
    options[:built_watch_app] = File.expand_path(value)
  end
  parser.on('--build-only', 'Build and check the fixture bundle without launching it') { options[:build_only] = true }
  parser.on('--microphone-permission MODE', %w[prompt grant revoke], 'Exercise the real permission API') do |value|
    options[:microphone_permission] = value
  end
end.parse!

def verify_microphone_purpose!(watch_app)
  plist = File.join(watch_app, 'Info.plist')
  purpose, error, status = Open3.capture3(
    'plutil', '-extract', 'NSMicrophoneUsageDescription', 'raw', '-expect', 'string', '-o', '-', plist
  )
  abort "Watch bundle must declare NSMicrophoneUsageDescription in #{plist}\n#{error}" unless status.success? && !purpose.strip.empty?
end

if options[:built_watch_app]
  verify_microphone_purpose!(options[:built_watch_app])
  puts 'Watch bundle declares microphone usage'
  exit
end

abort 'Specify --device <booted Watch simulator UUID>' unless options[:device] || options[:build_only]

root = File.expand_path('../../..', __dir__)
output = options.fetch(:output) { Dir.mktmpdir('omi-watch-controls') }
FileUtils.mkdir_p(output)
project_path = File.join(output, 'Controls.xcodeproj')
project = Xcodeproj::Project.new(project_path)
target = project.new_target(:application, 'Controls', :watchos, '11.0')
%w[
  app/ios/omiWatchApp/ContentView.swift
  app/ios/omiWatchApp/RecordingPresentation.swift
  app/ios/omiWatchApp/WatchRecorderControlling.swift
  app/ios/omiWatchApp/WatchAudioRecorderViewModel.swift
  app/ios/omiWatchApp/BatteryManager.swift
  app/ios/Runner/WatchRecordingStore.swift
  app/ios/Runner/SafeFoundationSinks.swift
  app/ios/test/fixtures/watch_recording_controls_app.swift
].each do |source|
  target.source_build_phase.add_file_reference(project.main_group.new_file(File.join(root, source)))
end
%w[app/ios/omiWatchApp/Assets.xcassets app/ios/omiWatchApp/Localizable.xcstrings].each do |resource|
  target.resources_build_phase.add_file_reference(project.main_group.new_file(File.join(root, resource)))
end
bundle = 'com.omi.watchcontrols.qa'
target.build_configurations.each do |configuration|
  configuration.build_settings.merge!(
    'PRODUCT_BUNDLE_IDENTIFIER' => bundle, 'GENERATE_INFOPLIST_FILE' => 'YES',
    'INFOPLIST_FILE' => File.join(root, 'app/ios/omiWatchApp-Info.plist'),
    'INFOPLIST_KEY_WKApplication' => 'YES', 'INFOPLIST_KEY_WKWatchOnly' => 'YES',
    'INFOPLIST_KEY_CFBundleDisplayName' => 'Omi Controls QA', 'SWIFT_VERSION' => '5.0',
    'TARGETED_DEVICE_FAMILY' => '4', 'CODE_SIGNING_ALLOWED' => 'NO'
  )
end
project.save

log = File.join(output, 'probe.log')
def run_logged!(log, *command)
  File.open(log, 'a') do |file|
    abort "Command failed; see #{log}" unless system(*command, out: file, err: file)
  end
end
run_logged!(log, 'xcodebuild', '-project', project_path, '-scheme', 'Controls', '-configuration', 'Debug',
            '-sdk', 'watchsimulator', '-derivedDataPath', File.join(output, 'build'), 'CODE_SIGNING_ALLOWED=NO', 'build')
watch_app = File.join(output, 'build/Build/Products/Debug-watchsimulator/Controls.app')
verify_microphone_purpose!(watch_app)
if options[:build_only]
  puts "Watch fixture bundle declares microphone usage: #{watch_app}"
  exit
end

run_logged!(log, 'xcrun', 'simctl', 'install', options[:device], watch_app)
container, error, status = Open3.capture3('xcrun', 'simctl', 'get_app_container', options[:device], bundle, 'data')
abort error unless status.success?
result_path = File.join(container.strip, 'Documents/watch-controls-result.json')
FileUtils.rm_f(result_path) # disposable probe result in this fixture's sandbox only
permission_mode = options[:microphone_permission]
probe_argument = '--verify-lifecycle'
if permission_mode
  privacy_action = permission_mode == 'prompt' ? 'reset' : permission_mode
  run_logged!(log, 'xcrun', 'simctl', 'privacy', options[:device], privacy_action, 'microphone', bundle)
  puts 'Choose Allow or Don’t Allow in the Watch microphone alert.' if permission_mode == 'prompt'
  probe_argument = '--verify-microphone-permission'
end
run_logged!(log, 'xcrun', 'simctl', 'launch', '--terminate-running-process', options[:device], bundle, probe_argument)
deadline = Process.clock_gettime(Process::CLOCK_MONOTONIC) + (permission_mode == 'prompt' ? 60 : 15)
until File.exist?(result_path)
  abort "Probe produced no result; see #{log}" if Process.clock_gettime(Process::CLOCK_MONOTONIC) >= deadline
  sleep 0.2
end
result = JSON.parse(File.read(result_path))
expected_permission = { 'grant' => true, 'revoke' => false }[permission_mode]
passed = result['passed'] == true &&
         if permission_mode
           result['systemPermission'] == true &&
             (expected_permission.nil? || result['granted'] == expected_permission)
         else
           result['cases'] == 7
         end
abort "Probe failed: #{result}" unless passed
File.write(File.join(output, 'result.json'), JSON.pretty_generate(result) + "\n")
puts JSON.generate(result)
