# frozen_string_literal: true

require 'minitest/autorun'

# Crashlytics 6c17570d and 84b41824: BGTaskScheduler raises on a second registration of an identifier
# and on any registration after launch finished. With UIScene the storyboard engine (and the plugins it
# registers) appears after didFinishLaunching, and Flutter's scene fallback can send plugins
# didFinishLaunching twice. Every launch handler is registered exactly once, from didFinishLaunching.
class BGTaskLaunchRegistrationTest < Minitest::Test
  APP_ROOT = File.expand_path('../..', __dir__)
  RUNNER = File.join(APP_ROOT, 'ios', 'Runner')
  APP_DELEGATE = File.read(File.join(RUNNER, 'AppDelegate.swift'))
  OVERFLOW = File.read(File.join(RUNNER, 'OnDeviceOverflowPlugin.swift'))
  VENDORED = File.join(APP_ROOT, 'packages', 'flutter_background_service_ios')
  BACKGROUND_SERVICE = File.read(File.join(VENDORED, 'ios', 'Classes', 'SwiftFlutterBackgroundServicePlugin.swift'))

  def did_finish_launching_body
    start = APP_DELEGATE.index('didFinishLaunchingWithOptions launchOptions')
    refute_nil start
    APP_DELEGATE[start...APP_DELEGATE.index('let launched = super.application', start)]
  end

  def test_overflow_handler_is_registered_before_launch_finishes
    assert_includes did_finish_launching_body, 'OnDeviceOverflowPlugin.registerBackgroundTask()'
    init = OVERFLOW[OVERFLOW.index('init(messenger: FlutterBinaryMessenger)')..]
    init = init[0...init.index("\n    }\n")]
    refute_includes init, 'register(forTaskWithIdentifier', 'plugin init runs after launch (awakeFromNib)'
  end

  def test_each_runner_identifier_has_one_registration_site
    sites = Dir[File.join(RUNNER, '**', '*.swift')].sum { |f| File.read(f, encoding: 'UTF-8').scan('register(forTaskWithIdentifier').size }
    assert_equal 2, sites, 'periodic sync + on-device overflow, both from didFinishLaunching'
  end

  def test_background_service_handler_is_registered_before_launch_finishes
    assert_includes did_finish_launching_body,
                    'SwiftFlutterBackgroundServicePlugin.registerTaskIdentifier(' \
                    "\n      taskIdentifier: SwiftFlutterBackgroundServicePlugin.taskIdentifier"
  end

  def test_foreground_task_handler_is_registered_before_launch_finishes
    assert_includes did_finish_launching_body, 'SwiftFlutterForegroundTaskPlugin.registerAppRefreshForBackgroundLaunch()'
  end

  def test_background_service_registration_is_once_per_process
    body = BACKGROUND_SERVICE[BACKGROUND_SERVICE.index('public static func registerTaskIdentifier')..]
    guard = body.index('registeredTaskIdentifiers.insert(taskIdentifier).inserted else { return }')
    register = body.index('BGTaskScheduler.shared.register(forTaskWithIdentifier')
    refute_nil guard
    assert_operator guard, :<, register
  end

  # Crashlytics 3f625542: OnDeviceParakeet.framework is loaded after launch. Without its own settings it
  # inherits Pods-Runner's linker flags (-ObjC plus every static pod) and Runner's bridging header, so the
  # load runs a second copy of each pod's +load and flutter_foreground_task's copy registers its launch
  # handler again, after launch.
  def test_on_device_parakeet_framework_links_no_pods
    assert_target_links_no_pods('OnDeviceParakeet', expected_configs: 12)
  end

  # Follow-up to #28402: BatteryWidget.appex has no base xcconfig of its own, so without blanking the
  # same five settings it statically links a second copy of Runner's pods (~70 MB + 12 +load methods)
  # inside a WidgetKit extension subject to iOS's 30 MB memory limit.
  def test_battery_widget_extension_links_no_pods
    assert_target_links_no_pods('BatteryWidget', expected_configs: 9)
  end

  def test_app_uses_the_vendored_background_service
    pubspec = File.read(File.join(APP_ROOT, 'pubspec.yaml'))
    overrides = pubspec[pubspec.index("\ndependency_overrides:")..]
    assert_match(%r{flutter_background_service_ios:\n\s+path: packages/flutter_background_service_ios}, overrides)
  end

  private

  def assert_target_links_no_pods(target_name, expected_configs:)
    project = File.read(File.join(APP_ROOT, 'ios', 'Runner.xcodeproj', 'project.pbxproj'))
    target = project[%r{^\t\t\w{24} /\* #{Regexp.escape(target_name)} \*/ = \{\n\t\t\tisa = PBXNativeTarget;.*?^\t\t\};}m]
    refute_nil target, "missing PBXNativeTarget #{target_name}"
    frameworks_phase_id = target[%r{(\w{24}) /\* Frameworks \*/}, 1]
    refute_nil frameworks_phase_id, "#{target_name} missing Frameworks build phase"
    frameworks_phase = project[%r{^\t\t#{frameworks_phase_id} /\* Frameworks \*/ = \{.*?^\t\t\};}m]
    refute_nil frameworks_phase
    refute_match(/Pods_/, frameworks_phase, "#{target_name} directly links a Pods framework")

    list = project[%r{buildConfigurationList = (\w+) /\* Build configuration list for PBXNativeTarget "#{Regexp.escape(target_name)}" \*/}, 1]
    refute_nil list
    ids = project[%r{^\t\t#{list} /\*.*?buildConfigurations = \((.*?)\);}m, 1].scan(%r{(\w{24}) /\*}).flatten
    assert_equal expected_configs, ids.size
    ids.each do |id|
      config = project[%r{^\t\t#{id} /\* [^*]+ \*/ = \{\n\t\t\tisa = XCBuildConfiguration;.*?^\t\t\};}m]
      refute_nil config, "missing XCBuildConfiguration #{id} for #{target_name}"
      %w[OTHER_LDFLAGS FRAMEWORK_SEARCH_PATHS LIBRARY_SEARCH_PATHS HEADER_SEARCH_PATHS SWIFT_OBJC_BRIDGING_HEADER].each do |key|
        assert_includes config, %(#{key} = "";), "#{target_name} #{config[/name = "?([^";]+)/, 1]} inherits Runner's #{key}"
      end
    end
  end
end
